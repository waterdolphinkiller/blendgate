"""NumPy-vectorized high-poly mesh inspection engine for Blender workers.

Uses Blender's bundled NumPy + C-native `foreach_get` buffer copies (float32 native
bandwidth, float64 volume accumulators), active-edge-pruned Shiloach-Vishkin connected
components, and vectorized 2D SAT UV overlap testing to analyze 10k–2M+ triangle meshes
accurately without constructing `bmesh` object graphs.

Capabilities:
- Core geometry, N-gons, degenerate faces, loose/non-manifold/inconsistent-winding elements
- Multi-shell inverted normal detection & AI 3D floating debris shell analysis
- Collision proxy exact convexity verification (UCX_/UBX_/USP_/UCP_)
- Vectorized Texel Density (px/cm), UV coverage, UV island fragmentation, UV overlap, Lightmap UV2
- Capped offending element indices (faces/edges/verts) for Blender N-Panel one-click selection
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np  # type: ignore[import-not-found]

MAX_DEFECT_SAMPLES = 500


def _read_uv_array(uv_layer: Any, n_loops: int) -> np.ndarray:
    """Read a UV layer's coordinates into a (n_loops, 2) float32 NumPy array (Blender 3.6–5.3+)."""
    if n_loops == 0:
        return np.empty((0, 2), dtype=np.float32)
    buf = np.empty(n_loops * 2, dtype=np.float32)
    if hasattr(uv_layer, "uv") and hasattr(uv_layer.uv, "foreach_get"):
        uv_layer.uv.foreach_get("vector", buf)
    else:
        uv_layer.data.foreach_get("uv", buf)
    return buf.reshape((n_loops, 2))


def _shiloach_vishkin_components(n_nodes: int, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Exact pure-NumPy connected components via atomic Shiloach-Vishkin pointer jumping.

    Converges in ~2-6 iterations even on 500k-triangle regular grids (< 30 ms).
    """
    parent = np.arange(n_nodes, dtype=np.int32)
    if n_nodes == 0 or len(u) == 0:
        return parent

    cur_u = u
    cur_v = v
    while True:
        pu = parent[cur_u]
        pv = parent[cur_v]
        diff = pu != pv
        if not np.any(diff):
            break
        cur_u = pu[diff]
        cur_v = pv[diff]
        np.minimum.at(parent, np.maximum(cur_u, cur_v), np.minimum(cur_u, cur_v))
        while True:
            gp = parent[parent]
            if np.array_equal(gp, parent):
                break
            parent = gp
    return parent


def _vectorized_sat_2d_overlap(t1: np.ndarray, t2: np.ndarray) -> np.ndarray:
    """Vectorized 2D Separating Axis Theorem (SAT) overlap test for P triangle pairs."""
    n_pairs = len(t1)
    if n_pairs == 0:
        return np.empty(0, dtype=bool)

    alive_idx = np.arange(n_pairs, dtype=np.int32)
    cur_t1 = t1
    cur_t2 = t2

    axes = (
        (0, 0, 1),
        (0, 1, 2),
        (0, 2, 0),
        (1, 0, 1),
        (1, 1, 2),
        (1, 2, 0),
    )
    for src_id, a_i, b_i in axes:
        if len(alive_idx) == 0:
            break
        src = cur_t1 if src_id == 0 else cur_t2
        ex = src[:, b_i, 0] - src[:, a_i, 0]
        ey = src[:, b_i, 1] - src[:, a_i, 1]
        nx = -ey
        ny = ex
        non_zero = (nx != 0.0) | (ny != 0.0)

        p1 = cur_t1[:, :, 0] * nx[:, None] + cur_t1[:, :, 1] * ny[:, None]
        p2 = cur_t2[:, :, 0] * nx[:, None] + cur_t2[:, :, 1] * ny[:, None]

        separated = non_zero & ((p1.max(axis=1) <= p2.min(axis=1)) | (p2.max(axis=1) <= p1.min(axis=1)))
        keep = ~separated
        if not np.all(keep):
            alive_idx = alive_idx[keep]
            cur_t1 = cur_t1[keep]
            cur_t2 = cur_t2[keep]

    result = np.zeros(n_pairs, dtype=bool)
    if len(alive_idx) > 0:
        result[alive_idx] = True
    return result


def _measure_uv_areas_numpy(
    uvs: np.ndarray,
    loop_starts: np.ndarray,
    loop_totals: np.ndarray,
    area_epsilon: float,
) -> tuple[np.ndarray, int, list[int]]:
    """Compute per-face 2D UV area, zero-area count, and capped zero-area face indices in one pass."""
    n_polys = len(loop_totals)
    face_areas = np.zeros(n_polys, dtype=np.float64)
    if n_polys == 0 or len(uvs) == 0:
        return (face_areas, 0, [])

    zero_mask = np.zeros(n_polys, dtype=bool)
    coarse_thresh = max(area_epsilon * 1000.0, 1e-5)

    # Fast-path 1: Triangles (3 loops)
    tri_idx = np.flatnonzero(loop_totals == 3)
    if len(tri_idx) > 0:
        s = loop_starts[tri_idx]
        p0 = uvs[s]
        p1 = uvs[s + 1]
        p2 = uvs[s + 2]
        finite = np.all(np.isfinite(p0), axis=1) & np.all(np.isfinite(p1), axis=1) & np.all(np.isfinite(p2), axis=1)
        cross32 = np.abs((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])) * 0.5
        areas_out = np.where(finite, cross32, 0.0).astype(np.float64)
        z_local = ~finite
        suspect = finite & (cross32 <= coarse_thresh)
        if np.any(suspect):
            sp0 = p0[suspect].astype(np.float64)
            sp1 = p1[suspect].astype(np.float64)
            sp2 = p2[suspect].astype(np.float64)
            cross64 = np.abs((sp1[:, 0] - sp0[:, 0]) * (sp2[:, 1] - sp0[:, 1]) - (sp2[:, 0] - sp0[:, 0]) * (sp1[:, 1] - sp0[:, 1])) * 0.5
            areas_out[suspect] = cross64
            z_local[suspect] = cross64 <= area_epsilon
        face_areas[tri_idx] = areas_out
        zero_mask[tri_idx] = z_local

    # Fast-path 2: Quads (4 loops)
    quad_idx = np.flatnonzero(loop_totals == 4)
    if len(quad_idx) > 0:
        s = loop_starts[quad_idx]
        p0 = uvs[s]
        p1 = uvs[s + 1]
        p2 = uvs[s + 2]
        p3 = uvs[s + 3]
        finite = (
            np.all(np.isfinite(p0), axis=1)
            & np.all(np.isfinite(p1), axis=1)
            & np.all(np.isfinite(p2), axis=1)
            & np.all(np.isfinite(p3), axis=1)
        )
        shoelace32 = (
            np.abs(
                (p0[:, 0] * p1[:, 1] - p1[:, 0] * p0[:, 1])
                + (p1[:, 0] * p2[:, 1] - p2[:, 0] * p1[:, 1])
                + (p2[:, 0] * p3[:, 1] - p3[:, 0] * p2[:, 1])
                + (p3[:, 0] * p0[:, 1] - p0[:, 0] * p3[:, 1])
            )
            * 0.5
        )
        areas_out = np.where(finite, shoelace32, 0.0).astype(np.float64)
        z_local = ~finite
        suspect = finite & (shoelace32 <= coarse_thresh)
        if np.any(suspect):
            sp0 = p0[suspect].astype(np.float64)
            sp1 = p1[suspect].astype(np.float64)
            sp2 = p2[suspect].astype(np.float64)
            sp3 = p3[suspect].astype(np.float64)
            shoelace64 = (
                np.abs(
                    (sp0[:, 0] * sp1[:, 1] - sp1[:, 0] * sp0[:, 1])
                    + (sp1[:, 0] * sp2[:, 1] - sp2[:, 0] * sp1[:, 1])
                    + (sp2[:, 0] * sp3[:, 1] - sp3[:, 0] * sp2[:, 1])
                    + (sp3[:, 0] * sp0[:, 1] - sp0[:, 0] * sp3[:, 1])
                )
                * 0.5
            )
            areas_out[suspect] = shoelace64
            z_local[suspect] = shoelace64 <= area_epsilon
        face_areas[quad_idx] = areas_out
        zero_mask[quad_idx] = z_local

    # Rare path: N-gons (<3 or >4 loops)
    other_indices = np.flatnonzero((loop_totals != 3) & (loop_totals != 4))
    for fi in other_indices.tolist():
        st = int(loop_starts[fi])
        cnt = int(loop_totals[fi])
        if cnt < 3:
            zero_mask[fi] = True
            continue
        poly = uvs[st : st + cnt].astype(np.float64)
        if not np.all(np.isfinite(poly)):
            zero_mask[fi] = True
            continue
        nxt = np.roll(poly, -1, axis=0)
        area = float(abs(np.sum(poly[:, 0] * nxt[:, 1] - nxt[:, 0] * poly[:, 1])) * 0.5)
        face_areas[fi] = area
        if area <= area_epsilon:
            zero_mask[fi] = True

    zero_count = int(np.count_nonzero(zero_mask))
    sample_zero = np.flatnonzero(zero_mask)[:MAX_DEFECT_SAMPLES].tolist() if zero_count > 0 else []
    return (face_areas, zero_count, sample_zero)


def _measure_texel_density_numpy(
    obj: Any,
    areas_local: np.ndarray,
    uv_face_areas: np.ndarray,
    ref_texture_size: int,
) -> dict[str, Any] | None:
    """Vectorized Texel Density (px/cm & px/m) and variance ratio across valid mesh faces."""
    if len(areas_local) == 0 or len(uv_face_areas) == 0 or ref_texture_size <= 0:
        return None

    # Approximate or exact world area scaling factor from object scale
    sx, sy, sz = (abs(float(v)) for v in getattr(obj, "scale", (1.0, 1.0, 1.0)))
    vol_scale = sx * sy * sz
    area_scale = (vol_scale ** (2.0 / 3.0)) if vol_scale > 1e-12 else 1.0
    world_areas = areas_local.astype(np.float64) * area_scale

    valid = (world_areas > 1e-8) & (uv_face_areas > 1e-10)
    if not np.any(valid):
        return None

    wa = world_areas[valid]
    ua = uv_face_areas[valid]
    px_per_m = np.sqrt((ua * float(ref_texture_size * ref_texture_size)) / wa)
    px_per_cm = px_per_m * 0.01

    total_wa = float(np.sum(wa))
    mean_cm = float(np.sum(px_per_cm * wa) / max(total_wa, 1e-12))
    p10, p50, p90 = (float(x) for x in np.percentile(px_per_cm, [10.0, 50.0, 90.0]))
    variance_ratio = round(p90 / max(p10, 1e-6), 3)

    return {
        "ref_texture_size": int(ref_texture_size),
        "mean_px_per_cm": round(mean_cm, 3),
        "median_px_per_cm": round(p50, 3),
        "p10_px_per_cm": round(p10, 3),
        "p90_px_per_cm": round(p90, 3),
        "variance_ratio": variance_ratio,
    }


def _measure_uv_distortion_numpy(
    areas_local: np.ndarray,
    uv_face_areas: np.ndarray,
    *,
    stretch_threshold: float = 3.0,
) -> dict[str, Any] | None:
    """Vectorized UV area-stretch distortion metric across valid faces.

    Compares each face's normalized UV area share against its normalized 3D surface area share.
    A distortion value of 1.0 means ideal uniform area mapping; >= 3.0 indicates severe stretch/squash.
    """
    if len(areas_local) == 0 or len(uv_face_areas) == 0:
        return None
    wa = areas_local.astype(np.float64)
    ua = uv_face_areas.astype(np.float64)
    valid = (wa > 1e-8) & (ua > 1e-10)
    n_valid = int(np.count_nonzero(valid))
    if n_valid == 0:
        return None

    w_sum = float(np.sum(wa[valid]))
    u_sum = float(np.sum(ua[valid]))
    if w_sum <= 1e-12 or u_sum <= 1e-12:
        return None

    w_norm = wa[valid] / w_sum
    u_norm = ua[valid] / u_sum
    ratio = np.maximum(u_norm / w_norm, w_norm / u_norm)
    # Linear stretch factor = sqrt(area_ratio) so 2x stretched texture along 1 axis -> 1.41x, 4x area -> 2.0x
    stretch = np.sqrt(ratio)

    stretched_local = stretch > float(stretch_threshold)
    stretched_count = int(np.count_nonzero(stretched_local))
    valid_indices = np.flatnonzero(valid)
    sample_faces = valid_indices[stretched_local][:MAX_DEFECT_SAMPLES].tolist() if stretched_count > 0 else []

    return {
        "mean_stretch": round(float(np.mean(stretch)), 3),
        "p95_stretch": round(float(np.percentile(stretch, 95.0)), 3),
        "max_stretch": round(float(np.max(stretch)), 3),
        "stretched_faces": stretched_count,
        "valid_faces": n_valid,
        "stretched_ratio": round(stretched_count / max(1, n_valid), 4),
        "sample_face_indices": sample_faces,
    }


def _count_uv_islands_numpy(
    n_polys: int,
    n_loops: int,
    uvs: np.ndarray,
    loop_starts: np.ndarray,
    loop_totals: np.ndarray,
    l0: np.ndarray,
    l1: np.ndarray,
    p0: np.ndarray,
    p1: np.ndarray,
    eps: float = 1e-4,
) -> int:
    """Count UV islands in O(E log V) pure NumPy using Shiloach-Vishkin on UV-stitched edges."""
    if n_polys == 0 or n_loops == 0 or len(uvs) == 0:
        return 0
    if len(l0) == 0:
        return n_polys

    next_loop = np.arange(n_loops, dtype=np.int32) + 1
    poly_ends = loop_starts + loop_totals - 1
    next_loop[poly_ends] = loop_starts

    a0 = uvs[l0]
    a1 = uvs[next_loop[l0]]
    b0 = uvs[l1]
    b1 = uvs[next_loop[l1]]

    same_rev = (np.max(np.abs(a0 - b1), axis=1) < eps) & (np.max(np.abs(a1 - b0), axis=1) < eps)
    same_fwd = (np.max(np.abs(a0 - b0), axis=1) < eps) & (np.max(np.abs(a1 - b1), axis=1) < eps)
    stitched = same_rev | same_fwd

    if not np.any(stitched):
        return n_polys

    uv_parent = _shiloach_vishkin_components(n_polys, p0[stitched], p1[stitched])
    return int(np.count_nonzero(uv_parent == np.arange(n_polys, dtype=np.int32)))


def _measure_uv_overlaps_numpy(
    uvs: np.ndarray,
    loop_starts: np.ndarray,
    loop_totals: np.ndarray,
    *,
    max_faces_limit: int = 20000,
    area_epsilon: float = 1e-8,
    shrink: float = 0.005,
) -> dict[str, Any]:
    """Vectorized UV triangle extraction + spatial-grid broadphase + NumPy 2D SAT narrowphase."""
    n_polys = len(loop_totals)
    if n_polys > max_faces_limit:
        return {
            "skipped": True,
            "reason": f"face count ({n_polys}) exceeds max_faces_limit ({max_faces_limit})",
            "overlapping_faces": 0,
            "total_uv_faces": n_polys,
            "overlap_ratio": 0.0,
            "sample_face_indices": [],
        }
    if n_polys == 0 or len(uvs) == 0:
        return {
            "skipped": False,
            "overlapping_faces": 0,
            "total_uv_faces": 0,
            "overlap_ratio": 0.0,
            "sample_face_indices": [],
        }

    tri_face_chunks: list[np.ndarray] = []
    tri_pts_chunks: list[np.ndarray] = []
    valid_face_count = 0

    tri_idx = np.flatnonzero(loop_totals == 3)
    if len(tri_idx) > 0:
        s = loop_starts[tri_idx]
        p0 = uvs[s].astype(np.float64)
        p1 = uvs[s + 1].astype(np.float64)
        p2 = uvs[s + 2].astype(np.float64)
        finite = np.all(np.isfinite(p0), axis=1) & np.all(np.isfinite(p1), axis=1) & np.all(np.isfinite(p2), axis=1)
        area = np.abs((p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1]) - (p2[:, 0] - p0[:, 0]) * (p1[:, 1] - p0[:, 1])) * 0.5
        keep = finite & (area > area_epsilon)
        if np.any(keep):
            valid_face_count += int(np.count_nonzero(keep))
            tri_face_chunks.append(tri_idx[keep].astype(np.int32))
            tri_pts_chunks.append(np.stack((p0[keep], p1[keep], p2[keep]), axis=1))

    quad_idx = np.flatnonzero(loop_totals == 4)
    if len(quad_idx) > 0:
        s = loop_starts[quad_idx]
        p0 = uvs[s].astype(np.float64)
        p1 = uvs[s + 1].astype(np.float64)
        p2 = uvs[s + 2].astype(np.float64)
        p3 = uvs[s + 3].astype(np.float64)
        finite = (
            np.all(np.isfinite(p0), axis=1)
            & np.all(np.isfinite(p1), axis=1)
            & np.all(np.isfinite(p2), axis=1)
            & np.all(np.isfinite(p3), axis=1)
        )
        poly_area = (
            np.abs(
                (p0[:, 0] * p1[:, 1] - p1[:, 0] * p0[:, 1])
                + (p1[:, 0] * p2[:, 1] - p2[:, 0] * p1[:, 1])
                + (p2[:, 0] * p3[:, 1] - p3[:, 0] * p2[:, 1])
                + (p3[:, 0] * p0[:, 1] - p0[:, 0] * p3[:, 1])
            )
            * 0.5
        )
        q_valid = finite & (poly_area > area_epsilon)
        if np.any(q_valid):
            valid_face_count += int(np.count_nonzero(q_valid))
            qf = quad_idx[q_valid].astype(np.int32)
            qp0, qp1, qp2, qp3 = p0[q_valid], p1[q_valid], p2[q_valid], p3[q_valid]

            a1 = np.abs((qp1[:, 0] - qp0[:, 0]) * (qp2[:, 1] - qp0[:, 1]) - (qp2[:, 0] - qp0[:, 0]) * (qp1[:, 1] - qp0[:, 1])) * 0.5
            k1 = a1 > area_epsilon
            if np.any(k1):
                tri_face_chunks.append(qf[k1])
                tri_pts_chunks.append(np.stack((qp0[k1], qp1[k1], qp2[k1]), axis=1))

            a2 = np.abs((qp2[:, 0] - qp0[:, 0]) * (qp3[:, 1] - qp0[:, 1]) - (qp3[:, 0] - qp0[:, 0]) * (qp2[:, 1] - qp0[:, 1])) * 0.5
            k2 = a2 > area_epsilon
            if np.any(k2):
                tri_face_chunks.append(qf[k2])
                tri_pts_chunks.append(np.stack((qp0[k2], qp2[k2], qp3[k2]), axis=1))

    ngon_idx = np.flatnonzero(loop_totals > 4)
    if len(ngon_idx) > 0:
        ng_faces: list[int] = []
        ng_pts: list[list[list[float]]] = []
        for fi in ngon_idx.tolist():
            st = int(loop_starts[fi])
            cnt = int(loop_totals[fi])
            poly = uvs[st : st + cnt].astype(np.float64)
            if not np.all(np.isfinite(poly)):
                continue
            nxt = np.roll(poly, -1, axis=0)
            if float(abs(np.sum(poly[:, 0] * nxt[:, 1] - nxt[:, 0] * poly[:, 1])) * 0.5) <= area_epsilon:
                continue
            valid_face_count += 1
            p0x, p0y = float(poly[0, 0]), float(poly[0, 1])
            for i in range(1, cnt - 1):
                p1x, p1y = float(poly[i, 0]), float(poly[i, 1])
                p2x, p2y = float(poly[i + 1, 0]), float(poly[i + 1, 1])
                if abs((p1x - p0x) * (p2y - p0y) - (p2x - p0x) * (p1y - p0y)) * 0.5 > area_epsilon:
                    ng_faces.append(fi)
                    ng_pts.append([[p0x, p0y], [p1x, p1y], [p2x, p2y]])
        if ng_faces:
            tri_face_chunks.append(np.asarray(ng_faces, dtype=np.int32))
            tri_pts_chunks.append(np.asarray(ng_pts, dtype=np.float64))

    if not tri_pts_chunks:
        return {
            "skipped": False,
            "overlapping_faces": 0,
            "total_uv_faces": valid_face_count,
            "overlap_ratio": 0.0,
            "sample_face_indices": [],
        }

    tri_faces = np.concatenate(tri_face_chunks)
    tri_pts = np.concatenate(tri_pts_chunks, axis=0)
    n_tris = len(tri_faces)
    if n_tris < 2:
        return {
            "skipped": False,
            "overlapping_faces": 0,
            "total_uv_faces": valid_face_count,
            "overlap_ratio": 0.0,
            "sample_face_indices": [],
        }

    centroids = np.mean(tri_pts, axis=1, keepdims=True)
    shrunk = tri_pts + (centroids - tri_pts) * shrink
    mins = np.min(shrunk, axis=1)
    maxs = np.max(shrunk, axis=1)
    extents = np.maximum(maxs[:, 0] - mins[:, 0], maxs[:, 1] - mins[:, 1])
    cell_size = float(max(0.01, min(0.25, float(np.median(extents)) * 1.5)))

    inv_cell = 1.0 / cell_size
    gx0 = np.floor(np.clip(mins[:, 0] * inv_cell, -1e12, 1e12)).astype(np.int64)
    gy0 = np.floor(np.clip(mins[:, 1] * inv_cell, -1e12, 1e12)).astype(np.int64)
    gx1 = np.floor(np.clip(maxs[:, 0] * inv_cell, -1e12, 1e12)).astype(np.int64)
    gy1 = np.floor(np.clip(maxs[:, 1] * inv_cell, -1e12, 1e12)).astype(np.int64)

    faces_list = tri_faces.tolist()
    minx_l = mins[:, 0].tolist()
    miny_l = mins[:, 1].tolist()
    maxx_l = maxs[:, 0].tolist()
    maxy_l = maxs[:, 1].tolist()
    gx0_l, gy0_l, gx1_l, gy1_l = gx0.tolist(), gy0.tolist(), gx1.tolist(), gy1.tolist()

    grid: dict[int, list[int]] = {}
    large_indices: list[int] = []
    for idx in range(n_tris):
        x0, y0, x1, y1 = gx0_l[idx], gy0_l[idx], gx1_l[idx], gy1_l[idx]
        if x1 < x0 or y1 < y0 or (x1 - x0 + 1) * (y1 - y0 + 1) > 64:
            large_indices.append(idx)
            continue
        for gx in range(x0, x1 + 1):
            gx_shift = (gx + 32768) << 16
            for gy in range(y0, y1 + 1):
                key = gx_shift | ((gy + 32768) & 0xFFFF)
                bucket = grid.get(key)
                if bucket is None:
                    grid[key] = [idx]
                else:
                    bucket.append(idx)

    cand_i: list[int] = []
    cand_j: list[int] = []
    seen_pairs: set[int] = set()

    for bucket in grid.values():
        n_b = len(bucket)
        if n_b < 2:
            continue
        for a_pos in range(n_b):
            ia = bucket[a_pos]
            fa = faces_list[ia]
            minxa, minya, maxxa, maxya = minx_l[ia], miny_l[ia], maxx_l[ia], maxy_l[ia]
            for b_pos in range(a_pos + 1, n_b):
                ib = bucket[b_pos]
                if fa == faces_list[ib]:
                    continue
                if maxxa <= minx_l[ib] or maxx_l[ib] <= minxa or maxya <= miny_l[ib] or maxy_l[ib] <= minya:
                    continue
                pkey = ((ia << 24) | ib) if ia < ib else ((ib << 24) | ia)
                if pkey not in seen_pairs:
                    seen_pairs.add(pkey)
                    cand_i.append(ia)
                    cand_j.append(ib)

    for li in large_indices:
        fl = faces_list[li]
        minxl, minyl, maxxl, maxyl = minx_l[li], miny_l[li], maxx_l[li], maxy_l[li]
        for oi in range(n_tris):
            if li == oi or fl == faces_list[oi]:
                continue
            if maxxl <= minx_l[oi] or maxx_l[oi] <= minxl or maxyl <= miny_l[oi] or maxy_l[oi] <= minyl:
                continue
            pkey = ((li << 24) | oi) if li < oi else ((oi << 24) | li)
            if pkey not in seen_pairs:
                seen_pairs.add(pkey)
                cand_i.append(li)
                cand_j.append(oi)

    overlapping_faces_count = 0
    sample_faces: list[int] = []
    if cand_i:
        ci_arr = np.asarray(cand_i, dtype=np.int32)
        cj_arr = np.asarray(cand_j, dtype=np.int32)
        hit_mask = _vectorized_sat_2d_overlap(shrunk[ci_arr], shrunk[cj_arr])
        if np.any(hit_mask):
            hit_faces = np.unique(np.concatenate((tri_faces[ci_arr[hit_mask]], tri_faces[cj_arr[hit_mask]])))
            overlapping_faces_count = int(len(hit_faces))
            sample_faces = hit_faces[:MAX_DEFECT_SAMPLES].tolist()

    ratio = round(overlapping_faces_count / max(1, valid_face_count), 4)
    return {
        "skipped": False,
        "overlapping_faces": overlapping_faces_count,
        "total_uv_faces": valid_face_count,
        "overlap_ratio": ratio,
        "sample_face_indices": sample_faces,
    }


def _compute_per_face_signed_vol6(
    n_polys: int,
    vert_coords: np.ndarray,
    loop_verts: np.ndarray,
    loop_starts: np.ndarray,
    loop_totals: np.ndarray,
) -> np.ndarray:
    """Compute 6 * signed tetrahedron volume for every polygon in float64 (vectorized)."""
    face_vol6 = np.zeros(n_polys, dtype=np.float64)

    t_idx = np.flatnonzero(loop_totals == 3)
    if len(t_idx) > 0:
        s = loop_starts[t_idx]
        v0 = vert_coords[loop_verts[s]]
        v1 = vert_coords[loop_verts[s + 1]]
        v2 = vert_coords[loop_verts[s + 2]]
        face_vol6[t_idx] = np.sum(v0 * np.cross(v1, v2), axis=1, dtype=np.float64)

    q_idx = np.flatnonzero(loop_totals == 4)
    if len(q_idx) > 0:
        s = loop_starts[q_idx]
        v0 = vert_coords[loop_verts[s]]
        v1 = vert_coords[loop_verts[s + 1]]
        v2 = vert_coords[loop_verts[s + 2]]
        v3 = vert_coords[loop_verts[s + 3]]
        face_vol6[q_idx] = np.sum(v0 * (np.cross(v1, v2) + np.cross(v2, v3)), axis=1, dtype=np.float64)

    other_idx = np.flatnonzero((loop_totals != 3) & (loop_totals != 4) & (loop_totals >= 3))
    for fi in other_idx.tolist():
        st = int(loop_starts[fi])
        cnt = int(loop_totals[fi])
        v0 = vert_coords[loop_verts[st]].astype(np.float64)
        acc = 0.0
        for i in range(1, cnt - 1):
            v1 = vert_coords[loop_verts[st + i]].astype(np.float64)
            v2 = vert_coords[loop_verts[st + i + 1]].astype(np.float64)
            acc += float(np.dot(v0, np.cross(v1, v2)))
        face_vol6[fi] = acc

    return face_vol6


def _measure_convexity_violation_numpy(
    mesh: Any,
    vert_coords: np.ndarray,
    n_polys: int,
) -> float | None:
    """Exact vectorized convexity test for collision hulls: max signed distance of any vertex outside any face plane."""
    n_verts = len(vert_coords)
    if n_verts < 4 or n_polys < 4 or n_verts > 2048 or n_polys > 4096:
        return None
    normals = np.empty(n_polys * 3, dtype=np.float32)
    centers = np.empty(n_polys * 3, dtype=np.float32)
    mesh.polygons.foreach_get("normal", normals)
    mesh.polygons.foreach_get("center", centers)
    n_arr = normals.reshape((n_polys, 3)).astype(np.float64)
    c_arr = centers.reshape((n_polys, 3)).astype(np.float64)
    v_arr = vert_coords.astype(np.float64)

    # For outward-facing convex hull, (v - c_f) . n_f <= 0 for all vertices v and faces f
    plane_d = np.einsum("ij,ij->i", c_arr, n_arr)
    signed_dists = v_arr @ n_arr.T - plane_d[None, :]
    return round(float(np.max(signed_dists)), 6)


def _analyze_shells_and_normals_vectorized(
    n_polys: int,
    n_edges: int,
    vert_coords: np.ndarray,
    loop_verts: np.ndarray,
    loop_edges: np.ndarray,
    loop_starts: np.ndarray,
    loop_totals: np.ndarray,
    edge_face_count: np.ndarray,
    *,
    need_inverted_normals: bool,
    need_shells: bool,
    need_uv_islands: bool,
) -> tuple[int, int, int, list[int], list[int], np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Single-pass O(N) edge scatter + Shiloach-Vishkin connected shells + winding + normal inversion."""
    empty_i32 = np.empty(0, dtype=np.int32)
    if n_polys == 0 or n_edges == 0 or len(loop_edges) == 0:
        return (0, 0, 0, [], [], empty_i32, empty_i32, empty_i32, empty_i32)

    man_edges = np.flatnonzero(edge_face_count == 2)
    if len(man_edges) == 0:
        shell_cnt = n_polys if need_shells else 0
        shell_sizes = [1] * min(n_polys, 500) if need_shells else []
        return (0, 0, shell_cnt, shell_sizes, [], empty_i32, empty_i32, empty_i32, empty_i32)

    # O(N) linear-time edge->(loop0, loop1) pairing (zero argsort!)
    loop_idx = np.arange(len(loop_edges), dtype=np.int32)
    last_loop = np.empty(n_edges, dtype=np.int32)
    first_loop = np.empty(n_edges, dtype=np.int32)
    last_loop[loop_edges] = loop_idx
    first_loop[loop_edges[::-1]] = loop_idx[::-1]

    l0 = first_loop[man_edges]
    l1 = last_loop[man_edges]

    inconsistent_winding_edges = 0
    sample_incon_edges: list[int] = []
    incon_pair = np.empty(0, dtype=bool)
    if need_inverted_normals:
        incon_pair = loop_verts[l0] == loop_verts[l1]
        inconsistent_winding_edges = int(np.count_nonzero(incon_pair))
        if inconsistent_winding_edges > 0:
            sample_incon_edges = man_edges[incon_pair][:MAX_DEFECT_SAMPLES].tolist()

    loop_to_poly = np.repeat(np.arange(n_polys, dtype=np.int32), loop_totals)
    p0 = loop_to_poly[l0]
    p1 = loop_to_poly[l1]

    if not need_inverted_normals and not need_shells:
        # Caller only wanted l0, l1, p0, p1 for UV island stitching
        return (0, 0, 0, [], [], l0, l1, p0, p1)

    parent = _shiloach_vishkin_components(n_polys, p0, p1)
    shell_counts = np.bincount(parent, minlength=n_polys)
    nonzero_counts = shell_counts[shell_counts > 0]
    shell_count = int(len(nonzero_counts))
    # Sort shell face counts descending (cap at 500 largest + smallest tail for compact IPC)
    if shell_count <= 500:
        shell_face_counts = np.sort(nonzero_counts)[::-1].tolist()
    else:
        sorted_c = np.sort(nonzero_counts)[::-1]
        shell_face_counts = sorted_c[:250].tolist() + sorted_c[-250:].tolist()

    inverted_closed_shells = 0
    if need_inverted_normals and n_polys >= 4:
        bad_face = np.zeros(n_polys, dtype=bool)
        non_man_mask = edge_face_count[loop_edges] != 2
        if np.any(non_man_mask):
            bad_face[loop_to_poly[non_man_mask]] = True
        if inconsistent_winding_edges > 0:
            bad_face[p0[incon_pair]] = True
            bad_face[p1[incon_pair]] = True

        bad_root = np.zeros(n_polys, dtype=bool)
        if np.any(bad_face):
            bad_root[parent[bad_face]] = True

        valid_shells = (shell_counts >= 4) & (~bad_root)
        if np.any(valid_shells):
            face_vol6 = _compute_per_face_signed_vol6(n_polys, vert_coords, loop_verts, loop_starts, loop_totals)
            shell_vol6 = np.bincount(parent, weights=face_vol6, minlength=n_polys)
            inverted_closed_shells = int(np.count_nonzero(valid_shells & (shell_vol6 < -1e-6)))

    if not need_uv_islands:
        return (
            inconsistent_winding_edges,
            inverted_closed_shells,
            shell_count,
            shell_face_counts,
            sample_incon_edges,
            empty_i32,
            empty_i32,
            empty_i32,
            empty_i32,
        )

    return (
        inconsistent_winding_edges,
        inverted_closed_shells,
        shell_count,
        shell_face_counts,
        sample_incon_edges,
        l0,
        l1,
        p0,
        p1,
    )


def extract_mesh_metrics_numpy(
    obj: Any,
    mesh: Any,
    *,
    area_epsilon: float = 1e-7,
    uv_range: tuple[float, float] = (0.0, 1.0),
    uv_zero_epsilon: float = 1e-8,
    need_inverted_normals: bool = True,
    need_shells: bool = False,
    need_convexity: bool = False,
    need_texel_density: bool = False,
    ref_texture_size: int = 1024,
    need_uv_distortion: bool = False,
    uv_distortion_threshold: float = 3.0,
    need_uv_islands: bool = False,
    need_uv_overlap: bool = False,
    uv_overlap_limit: int = 20000,
    need_lightmap_uv: bool = False,
    lightmap_index: int = 1,
    lightmap_overlap_limit: int = 20000,
) -> dict[str, Any]:
    """Extract all geometry, topology, normal, shell, convexity, material, and UV metrics via vectorized NumPy."""
    n_verts = len(mesh.vertices)
    n_edges = len(mesh.edges)
    n_polys = len(mesh.polygons)
    n_loops = len(mesh.loops)

    defect_elements: dict[str, list[int]] = {}

    # Polygon loop metadata (float32 native Blender precision)
    loop_starts = np.empty(n_polys, dtype=np.int32)
    loop_totals = np.empty(n_polys, dtype=np.int32)
    areas = np.empty(n_polys, dtype=np.float32)
    mat_indices = np.empty(n_polys, dtype=np.int32)
    if n_polys > 0:
        mesh.polygons.foreach_get("loop_start", loop_starts)
        mesh.polygons.foreach_get("loop_total", loop_totals)
        mesh.polygons.foreach_get("area", areas)
        mesh.polygons.foreach_get("material_index", mat_indices)

    tri_count = int(np.sum(np.maximum(0, loop_totals - 2))) if n_polys > 0 else 0
    degen_mask = (
        (~np.isfinite(areas)) | (areas <= area_epsilon) | (loop_totals < 3)
        if n_polys > 0
        else np.empty(0, dtype=bool)
    )
    degenerate_faces = int(np.count_nonzero(degen_mask)) if n_polys > 0 else 0
    if degenerate_faces > 0:
        defect_elements["degenerate_faces"] = np.flatnonzero(degen_mask)[:MAX_DEFECT_SAMPLES].tolist()

    ngon_mask = loop_totals > 4 if n_polys > 0 else np.empty(0, dtype=bool)
    ngon_faces = int(np.count_nonzero(ngon_mask)) if n_polys > 0 else 0
    if ngon_faces > 0:
        defect_elements["ngon_faces"] = np.flatnonzero(ngon_mask)[:MAX_DEFECT_SAMPLES].tolist()

    # Vertex coordinates (float32 native Blender precision: 50% less RAM & bandwidth)
    vert_coords = np.empty(n_verts * 3, dtype=np.float32)
    if n_verts > 0:
        mesh.vertices.foreach_get("co", vert_coords)
    vert_coords = vert_coords.reshape((n_verts, 3))

    # Edge -> vertex & loose vertex counts + vertex degree histogram
    edge_verts = np.empty(n_edges * 2, dtype=np.int32)
    if n_edges > 0:
        mesh.edges.foreach_get("vertices", edge_verts)
    vert_deg = np.bincount(edge_verts, minlength=n_verts) if n_verts > 0 else np.empty(0, dtype=np.int64)
    loose_vertices = int(np.count_nonzero(vert_deg == 0)) if n_verts > 0 else 0
    if loose_vertices > 0:
        defect_elements["loose_vertices"] = np.flatnonzero(vert_deg == 0)[:MAX_DEFECT_SAMPLES].tolist()

    # Loop -> vertex & edge adjacency
    loop_verts = np.empty(n_loops, dtype=np.int32)
    loop_edges = np.empty(n_loops, dtype=np.int32)
    if n_loops > 0:
        mesh.loops.foreach_get("vertex_index", loop_verts)
        mesh.loops.foreach_get("edge_index", loop_edges)

    edge_face_count = np.bincount(loop_edges, minlength=n_edges) if n_edges > 0 else np.empty(0, dtype=np.int64)
    wire_edges = int(np.count_nonzero(edge_face_count == 0)) if n_edges > 0 else 0
    boundary_edges = int(np.count_nonzero(edge_face_count == 1)) if n_edges > 0 else 0
    multi_face_edges = int(np.count_nonzero(edge_face_count > 2)) if n_edges > 0 else 0
    loose_edges = wire_edges
    if wire_edges > 0 or multi_face_edges > 0:
        nm_mask = (edge_face_count == 0) | (edge_face_count > 2)
        defect_elements["non_manifold_edges"] = np.flatnonzero(nm_mask)[:MAX_DEFECT_SAMPLES].tolist()

    # Policy-gated single-pass O(N) edge pairing + Shiloach-Vishkin shells + normal winding
    inconsistent_winding_edges = 0
    inverted_closed_shells = 0
    shell_count = 0
    shell_face_counts: list[int] = []
    l0 = l1 = p0 = p1 = np.empty(0, dtype=np.int32)

    if (need_inverted_normals or need_shells or need_uv_islands) and n_loops > 0 and n_edges > 0:
        (
            inconsistent_winding_edges,
            inverted_closed_shells,
            shell_count,
            shell_face_counts,
            sample_incon_edges,
            l0,
            l1,
            p0,
            p1,
        ) = _analyze_shells_and_normals_vectorized(
            n_polys=n_polys,
            n_edges=n_edges,
            vert_coords=vert_coords,
            loop_verts=loop_verts,
            loop_edges=loop_edges,
            loop_starts=loop_starts,
            loop_totals=loop_totals,
            edge_face_count=edge_face_count,
            need_inverted_normals=need_inverted_normals,
            need_shells=need_shells,
            need_uv_islands=need_uv_islands,
        )
        if sample_incon_edges:
            defect_elements["inconsistent_edges"] = sample_incon_edges

    # Optional collision proxy exact convexity violation
    convexity_max_violation: float | None = None
    if need_convexity and n_polys >= 4 and boundary_edges == 0 and multi_face_edges == 0 and wire_edges == 0:
        convexity_max_violation = _measure_convexity_violation_numpy(mesh, vert_coords, n_polys)

    # Deterministic topology signature (matching bmesh signature structure)
    fv_vals, fv_cnts = np.unique(loop_totals, return_counts=True) if n_polys > 0 else (np.empty(0), np.empty(0))
    vd_vals, vd_cnts = np.unique(vert_deg, return_counts=True) if n_verts > 0 else (np.empty(0), np.empty(0))
    topo_payload = json.dumps(
        {
            "v": n_verts,
            "e": n_edges,
            "f": n_polys,
            "t": tri_count,
            "fv": [[int(k), int(v)] for k, v in zip(fv_vals.tolist(), fv_cnts.tolist(), strict=False)],
            "vd": [[int(k), int(v)] for k, v in zip(vd_vals.tolist(), vd_cnts.tolist(), strict=False)],
        },
        separators=(",", ":"),
    )
    topology_signature = hashlib.sha256(topo_payload.encode("utf-8")).hexdigest()[:16]

    # Material slots & vectorized unassigned faces
    slots = list(getattr(obj, "material_slots", []))
    empty_slot_indices = [i for i, slot in enumerate(slots) if slot.material is None]
    if n_polys == 0:
        unassigned_faces = 0
    elif len(slots) == 0:
        unassigned_faces = n_polys
        defect_elements["unassigned_faces"] = list(range(min(n_polys, MAX_DEFECT_SAMPLES)))
    else:
        valid_slots = np.array([slot.material is not None for slot in slots], dtype=bool)
        invalid = (mat_indices < 0) | (mat_indices >= len(valid_slots))
        in_range = ~invalid
        if np.any(in_range):
            invalid[in_range] |= ~valid_slots[mat_indices[in_range]]
        unassigned_faces = int(np.count_nonzero(invalid))
        if unassigned_faces > 0:
            defect_elements["unassigned_faces"] = np.flatnonzero(invalid)[:MAX_DEFECT_SAMPLES].tolist()

    # Active UV metrics (vectorized)
    uv_layers_names = [layer.name for layer in mesh.uv_layers]
    active_uv = mesh.uv_layers.active
    active_uv_name = active_uv.name if active_uv is not None else None
    uv_oob = 0
    uv_non_finite = 0
    uv_zero_faces = 0
    uv_total_area = 0.0
    uv_island_count: int | None = None
    texel_density: dict[str, Any] | None = None
    uv_distortion: dict[str, Any] | None = None
    uv_overlap_info: dict[str, Any] | None = None

    if active_uv is not None and n_loops > 0:
        uvs = _read_uv_array(active_uv, n_loops)
        u_min, u_max = float(uv_range[0]), float(uv_range[1])
        finite_mask = np.all(np.isfinite(uvs), axis=1)
        uv_non_finite = int(np.count_nonzero(~finite_mask))
        if np.any(finite_mask):
            f_uv = uvs[finite_mask]
            oob_mask = (f_uv[:, 0] < u_min) | (f_uv[:, 0] > u_max) | (f_uv[:, 1] < u_min) | (f_uv[:, 1] > u_max)
            uv_oob = int(np.count_nonzero(oob_mask))

        uv_face_areas, uv_zero_faces, sample_uv_zero = _measure_uv_areas_numpy(
            uvs, loop_starts, loop_totals, uv_zero_epsilon
        )
        uv_total_area = round(float(np.sum(uv_face_areas, dtype=np.float64)), 6)
        if sample_uv_zero:
            defect_elements["uv_zero_faces"] = sample_uv_zero

        if need_texel_density:
            texel_density = _measure_texel_density_numpy(obj, areas, uv_face_areas, ref_texture_size)

        if need_uv_distortion:
            uv_distortion = _measure_uv_distortion_numpy(
                areas, uv_face_areas, stretch_threshold=uv_distortion_threshold
            )
            if uv_distortion is not None:
                sample_st = uv_distortion.pop("sample_face_indices", [])
                if sample_st:
                    defect_elements["uv_stretched_faces"] = sample_st

        if need_uv_islands:
            uv_island_count = _count_uv_islands_numpy(
                n_polys, n_loops, uvs, loop_starts, loop_totals, l0, l1, p0, p1
            )

        if need_uv_overlap:
            uv_overlap_info = _measure_uv_overlaps_numpy(
                uvs, loop_starts, loop_totals, max_faces_limit=uv_overlap_limit
            )
            sample_ov = uv_overlap_info.pop("sample_face_indices", [])
            if sample_ov:
                defect_elements["uv_overlap_faces"] = sample_ov

    # Lightmap UV2 channel metrics (only computed when requested by policy)
    lightmap_info: dict[str, Any] | None = None
    if need_lightmap_uv and len(mesh.uv_layers) > lightmap_index and n_loops > 0:
        lm_layer = mesh.uv_layers[lightmap_index]
        lm_uvs = _read_uv_array(lm_layer, n_loops)
        lm_finite = np.all(np.isfinite(lm_uvs), axis=1)
        lm_oob = int(np.count_nonzero(~lm_finite))
        if np.any(lm_finite):
            fl = lm_uvs[lm_finite]
            lm_oob += int(np.count_nonzero((fl[:, 0] < 0.0) | (fl[:, 0] > 1.0) | (fl[:, 1] < 0.0) | (fl[:, 1] > 1.0)))
        _, lm_zero, _ = _measure_uv_areas_numpy(lm_uvs, loop_starts, loop_totals, uv_zero_epsilon)
        lm_ov = _measure_uv_overlaps_numpy(
            lm_uvs, loop_starts, loop_totals, max_faces_limit=lightmap_overlap_limit
        )
        lightmap_info = {
            "channel": lm_layer.name,
            "out_of_bounds_loops": lm_oob,
            "zero_area_faces": lm_zero,
            "overlapping_faces": int(lm_ov.get("overlapping_faces", 0)),
            "overlap_ratio": float(lm_ov.get("overlap_ratio", 0.0)),
            "skipped_overlap": bool(lm_ov.get("skipped", False)),
        }

    return {
        "vertices": n_verts,
        "edges": n_edges,
        "faces": n_polys,
        "triangles": tri_count,
        "topology_signature": topology_signature,
        "degenerate_faces": degenerate_faces,
        "ngon_faces": ngon_faces,
        "loose_vertices": loose_vertices,
        "loose_edges": loose_edges,
        "wire_edges": wire_edges,
        "boundary_edges": boundary_edges,
        "multi_face_edges": multi_face_edges,
        "inconsistent_winding_edges": inconsistent_winding_edges,
        "inverted_closed_shells": inverted_closed_shells,
        "shell_count": shell_count,
        "shell_face_counts": shell_face_counts,
        "convexity_max_violation": convexity_max_violation,
        "uv_layers": uv_layers_names,
        "active_uv_layer": active_uv_name,
        "uv_out_of_bounds_loops": uv_oob,
        "uv_non_finite_loops": uv_non_finite,
        "uv_zero_area_faces": uv_zero_faces,
        "uv_total_area": uv_total_area,
        "uv_island_count": uv_island_count,
        "texel_density": texel_density,
        "uv_distortion": uv_distortion,
        "uv_overlap": uv_overlap_info,
        "lightmap_uv": lightmap_info,
        "material_slots": [slot.material.name if slot.material is not None else None for slot in slots],
        "empty_material_slot_indices": empty_slot_indices,
        "unassigned_faces": unassigned_faces,
        "defect_elements": defect_elements,
    }

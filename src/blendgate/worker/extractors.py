"""Extensible Blender Object-Type Extractor Registry (MESH, ARMATURE, etc. -> ObjectIR)."""

from __future__ import annotations

import math
import re
import sys
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

_WORKER_DIR = Path(__file__).resolve().parent
if str(_WORKER_DIR) not in sys.path:
    sys.path.insert(0, str(_WORKER_DIR))

from fast_mesh import MAX_DEFECT_SAMPLES, extract_mesh_metrics_numpy  # noqa: E402
from mathutils import Vector  # type: ignore[import-not-found]  # noqa: E402
from rules_core import collect_object_textures  # noqa: E402

ExtractorFn = Callable[[Any, Any, Any, dict[str, Any]], dict[str, Any]]
_OBJECT_EXTRACTORS: dict[str, ExtractorFn] = {}

_COLLIDER_PREFIX_RE = re.compile(r"^(UCX|UBX|USP|UCP)_", re.IGNORECASE)
_ALBEDO_SUFFIX_RE = re.compile(r"(_BC|_BaseColor|_Albedo|_Diff|_Diffuse|_Color|_D)$", re.IGNORECASE)


def register_extractor(obj_type: str) -> Callable[[ExtractorFn], ExtractorFn]:
    """Register an extractor function mapping a Blender object type to a canonical ObjectIR dict."""

    def _dec(fn: ExtractorFn) -> ExtractorFn:
        _OBJECT_EXTRACTORS[obj_type.upper()] = fn
        return fn

    return _dec


def get_extractor(obj_type: str) -> ExtractorFn | None:
    return _OBJECT_EXTRACTORS.get(obj_type.upper())


def _object_collections(obj: Any) -> list[str]:
    return [col.name for col in getattr(obj, "users_collection", [])]


def _hierarchy_path(obj: Any) -> str:
    parts = [obj.name]
    parent = getattr(obj, "parent", None)
    depth = 0
    while parent is not None and depth < 32:
        parts.append(parent.name)
        parent = getattr(parent, "parent", None)
        depth += 1
    parts.reverse()
    return "/".join(parts)


def _safe_float(val: Any, ndigits: int = 6) -> float:
    f = float(val)
    return round(f, ndigits) if math.isfinite(f) else 0.0


def _world_bbox(obj: Any) -> tuple[list[float], list[float]]:
    bbox_corners = getattr(obj, "bound_box", None)
    if not bbox_corners:
        loc = [_safe_float(v, 6) for v in obj.matrix_world.translation]
        return loc, loc
    pts = [obj.matrix_world @ Vector(corner) for corner in bbox_corners]
    xs = [float(p.x) for p in pts if math.isfinite(float(p.x))]
    ys = [float(p.y) for p in pts if math.isfinite(float(p.y))]
    zs = [float(p.z) for p in pts if math.isfinite(float(p.z))]
    if not xs or not ys or not zs:
        return ([0.0, 0.0, 0.0], [0.0, 0.0, 0.0])
    return (
        [round(min(xs), 6), round(min(ys), 6), round(min(zs), 6)],
        [round(max(xs), 6), round(max(ys), 6), round(max(zs), 6)],
    )


def _base_object_ir(obj: Any) -> dict[str, Any]:
    cols = _object_collections(obj)
    col_prefix = "/".join(cols) if cols else "Scene"
    object_path = f"{col_prefix}/{obj.name}"
    bbox_min, bbox_max = _world_bbox(obj)
    bg_uid_raw = obj.get("bg_uid") if hasattr(obj, "get") else None

    neg_det = False
    mat_world = getattr(obj, "matrix_world", None)
    if mat_world is not None and hasattr(mat_world, "to_3x3"):
        try:
            neg_det = float(mat_world.to_3x3().determinant()) < 0.0
        except Exception:  # noqa: BLE001
            neg_det = False

    lib_ref = getattr(obj, "library", None) or getattr(getattr(obj, "data", None), "library", None)
    modifiers_meta = [
        {
            "name": str(m.name),
            "type": str(m.type),
            "show_viewport": bool(getattr(m, "show_viewport", True)),
            "show_render": bool(getattr(m, "show_render", True)),
        }
        for m in getattr(obj, "modifiers", [])
    ]

    rot_mode = getattr(obj, "rotation_mode", "XYZ")
    if rot_mode == "QUATERNION" and hasattr(obj, "rotation_quaternion"):
        euler_rad = obj.rotation_quaternion.to_euler("XYZ")
    elif rot_mode == "AXIS_ANGLE" and hasattr(obj, "matrix_local"):
        euler_rad = obj.matrix_local.to_euler("XYZ")
    else:
        euler_rad = getattr(obj, "rotation_euler", (0.0, 0.0, 0.0))
    rotation_deg = [round(math.degrees(float(v)), 4) for v in euler_rad]

    return {
        "name": obj.name,
        "bg_uid": str(bg_uid_raw) if bg_uid_raw is not None else None,
        "object_path": object_path,
        "hierarchy_path": _hierarchy_path(obj),
        "type": obj.type,
        "collections": cols,
        "is_linked": lib_ref is not None,
        "library_filepath": str(getattr(lib_ref, "filepath", "")) if lib_ref is not None else None,
        "modifiers": modifiers_meta,
        "dimensions": [round(float(v), 6) for v in obj.dimensions],
        "bbox_min": bbox_min,
        "bbox_max": bbox_max,
        "location": [round(float(v), 6) for v in obj.location],
        "rotation": rotation_deg,
        "pivot_world": [round(float(v), 6) for v in obj.matrix_world.translation],
        "scale": [round(float(v), 6) for v in obj.scale],
        "negative_world_determinant": neg_det,
        "extras": {},
    }


def _find_bound_armature(obj: Any) -> Any | None:
    for mod in getattr(obj, "modifiers", []):
        if getattr(mod, "type", "") == "ARMATURE" and getattr(mod, "object", None) is not None:
            return mod.object
    parent = getattr(obj, "parent", None)
    if parent is not None and getattr(parent, "type", "") == "ARMATURE":
        return parent
    return None


def _extract_skin_weights(obj: Any, mesh: Any, *, weight_eps: float = 1e-4) -> tuple[bool, dict[str, Any] | None]:
    """Extract skeletal skinning weight quality metrics (influences/vert, unweighted, unnormalized)."""
    bound_arm = _find_bound_armature(obj)
    vgroups = list(getattr(obj, "vertex_groups", []) or [])
    if bound_arm is None and not vgroups:
        return (False, None)
    if bound_arm is None:
        return (False, None)

    bone_names: set[str] | None = None
    if bound_arm is not None and getattr(bound_arm, "data", None) is not None:
        bones = list(getattr(bound_arm.data, "bones", []) or [])
        if bones:
            bone_names = {b.name for b in bones}

    valid_vg_indices: set[int] = set()
    for vg in vgroups:
        if bone_names is None or vg.name in bone_names:
            valid_vg_indices.add(int(vg.index))

    max_inf = 0
    over_4 = 0
    over_8 = 0
    unweighted = 0
    unnormalized = 0
    sample_unweighted: list[int] = []
    sample_over_4: list[int] = []
    sample_over_8: list[int] = []
    sample_unnorm: list[int] = []

    for v in mesh.vertices:
        active_w = 0.0
        inf_cnt = 0
        for g in v.groups:
            if valid_vg_indices and g.group not in valid_vg_indices:
                continue
            w = float(g.weight)
            if w > weight_eps:
                inf_cnt += 1
                active_w += w
        if inf_cnt > max_inf:
            max_inf = inf_cnt
        if inf_cnt == 0:
            unweighted += 1
            if len(sample_unweighted) < MAX_DEFECT_SAMPLES:
                sample_unweighted.append(int(v.index))
        else:
            if inf_cnt > 4:
                over_4 += 1
                if len(sample_over_4) < MAX_DEFECT_SAMPLES:
                    sample_over_4.append(int(v.index))
            if inf_cnt > 8:
                over_8 += 1
                if len(sample_over_8) < MAX_DEFECT_SAMPLES:
                    sample_over_8.append(int(v.index))
            if abs(active_w - 1.0) > 0.02:
                unnormalized += 1
                if len(sample_unnorm) < MAX_DEFECT_SAMPLES:
                    sample_unnorm.append(int(v.index))

    return (
        True,
        {
            "armature_name": str(bound_arm.name),
            "vertex_group_count": len(vgroups),
            "max_influences": max_inf,
            "over_4_verts": over_4,
            "over_8_verts": over_8,
            "unweighted_verts": unweighted,
            "unnormalized_verts": unnormalized,
            "sample_unweighted_verts": sample_unweighted,
            "sample_over_4_verts": sample_over_4,
            "sample_over_8_verts": sample_over_8,
            "sample_unnormalized_verts": sample_unnorm,
        },
    )


def _is_albedo_texture(tex: dict[str, Any]) -> bool:
    fp = str(tex.get("filepath") or "").replace("\\", "/")
    if fp.startswith("//"):
        fp = fp[2:]
    stems = []
    if fp:
        stems.append(PurePosixPath(fp).stem)
    if tex.get("name"):
        stems.append(PurePosixPath(str(tex["name"])).stem)
    if any(_ALBEDO_SUFFIX_RE.search(s) for s in stems):
        return True
    return str(tex.get("colorspace", "")).lower() == "srgb"


def _analyze_albedo_lighting_pollution(textures: list[dict[str, Any]], bpy_module: Any) -> None:
    """Populate `albedo_stats` on BaseColor/Albedo images using fast strided NumPy pixel analysis."""
    import numpy as np  # type: ignore[import-not-found]

    for tex in textures:
        if not _is_albedo_texture(tex):
            continue
        img = bpy_module.data.images.get(tex.get("name", ""))
        if img is None:
            continue
        try:
            w, h = int(img.size[0]), int(img.size[1])
            if w <= 0 or h <= 0:
                continue
            n_pixels = w * h
            ch = int(getattr(img, "channels", 4) or 4)
            buf = np.empty(n_pixels * ch, dtype=np.float32)
            img.pixels.foreach_get(buf)
            pix = buf.reshape((n_pixels, ch))
            # Stride-sample down to <= 65,536 pixels for sub-5ms analysis on 4K/8K maps
            if n_pixels > 65536:
                step = max(1, n_pixels // 65536)
                pix = pix[::step]
            if ch >= 4:
                opaque = pix[:, 3] >= 0.05
                if np.any(opaque):
                    pix = pix[opaque]
            if len(pix) < 16:
                continue
            rgb = np.clip(pix[:, :3], 0.0, 1.0)
            luma = 0.2126 * rgb[:, 0] + 0.7152 * rgb[:, 1] + 0.0722 * rgb[:, 2]
            dark_ratio = float(np.mean(luma < 0.03))
            bright_ratio = float(np.mean(luma > 0.96))
            p02, p50, p98 = (float(x) for x in np.percentile(luma, [2.0, 50.0, 98.0]))
            tex["albedo_stats"] = {
                "dark_pixel_ratio": round(dark_ratio, 4),
                "bright_pixel_ratio": round(bright_ratio, 4),
                "luma_p02": round(p02, 4),
                "luma_median": round(p50, 4),
                "luma_p98": round(p98, 4),
                "dynamic_range": round(p98 - p02, 4),
                "luma_std": round(float(np.std(luma)), 4),
            }
        except Exception:  # noqa: BLE001
            continue


@register_extractor("MESH")
def extract_mesh_object(obj: Any, depsgraph: Any, bpy_module: Any, policy: dict[str, Any]) -> dict[str, Any]:
    """NumPy-accelerated Mesh extractor + depsgraph modifiers + skin weights + albedo stats."""
    ir = _base_object_ir(obj)
    rules_cfg = policy.get("rules", {}) or {}
    mesh = obj.data

    textures = collect_object_textures(obj, bpy_module=bpy_module)

    area_eps = float(rules_cfg.get("geometry.degenerate_faces", {}).get("area_epsilon", 1e-7))
    uv_rng = rules_cfg.get("uv.out_of_bounds", {}).get("allowed_range", [0.0, 1.0])
    uv_zero_eps = float(rules_cfg.get("uv.zero_area_faces", {}).get("area_epsilon", 1e-8))
    uv_ov_cfg = rules_cfg.get("uv.overlap", {})
    lm_cfg = rules_cfg.get("uv.lightmap_channel", {})
    inv_norm_cfg = rules_cfg.get("geometry.inverted_normals", {})
    frag_cfg = rules_cfg.get("geometry.floating_fragments", {})
    td_cfg = rules_cfg.get("uv.texel_density", {})
    uv_dist_cfg = rules_cfg.get("uv.distortion", {})
    uv_isl_cfg = rules_cfg.get("uv.island_fragmentation", {})
    col_cfg = rules_cfg.get("collision.convex_hull", {})
    albedo_cfg = rules_cfg.get("texture.albedo_lighting_pollution", {})

    # Determine reference texture size for Texel Density (largest bound texture, or policy default)
    max_tex_dim = max((max(int(t.get("width", 0)), int(t.get("height", 0))) for t in textures), default=0)
    ref_tex_size = max_tex_dim if max_tex_dim > 0 else int(td_cfg.get("reference_texture_size", 1024))

    need_convexity = bool(col_cfg.get("enabled", False)) and bool(_COLLIDER_PREFIX_RE.match(obj.name))

    metrics = extract_mesh_metrics_numpy(
        obj,
        mesh,
        area_epsilon=area_eps,
        uv_range=(float(uv_rng[0]), float(uv_rng[1])),
        uv_zero_epsilon=uv_zero_eps,
        need_inverted_normals=bool(inv_norm_cfg.get("enabled", False)),
        need_shells=bool(frag_cfg.get("enabled", False)),
        need_convexity=need_convexity,
        need_texel_density=bool(td_cfg.get("enabled", False)),
        ref_texture_size=ref_tex_size,
        need_uv_distortion=bool(uv_dist_cfg.get("enabled", False)),
        uv_distortion_threshold=float(uv_dist_cfg.get("max_stretch_ratio", 3.0)),
        need_uv_islands=bool(uv_isl_cfg.get("enabled", False)),
        need_uv_overlap=bool(uv_ov_cfg.get("enabled", False)),
        uv_overlap_limit=int(uv_ov_cfg.get("max_faces_limit", 20000)),
        need_lightmap_uv=bool(lm_cfg.get("enabled", False)),
        lightmap_index=int(lm_cfg.get("channel_index", 1)),
        lightmap_overlap_limit=int(lm_cfg.get("max_faces_limit", 20000)),
    )
    ir.update(metrics)

    # Skeletal skin weight metrics (only runs on meshes bound to an Armature)
    need_rig = any(
        bool(rules_cfg.get(k, {}).get("enabled", False))
        for k in ("rig.max_bone_influences", "rig.unweighted_vertices", "rig.unnormalized_weights")
    )
    if need_rig or _find_bound_armature(obj) is not None:
        has_arm, skin_info = _extract_skin_weights(obj, mesh)
        ir["has_armature_binding"] = has_arm
        ir["skin_weights"] = skin_info
        if skin_info:
            defects = ir.setdefault("defect_elements", {})
            for k in ("unweighted_verts", "over_4_verts", "over_8_verts", "unnormalized_verts"):
                s_vals = skin_info.get(f"sample_{k}")
                if s_vals:
                    defects[k] = s_vals

    # Evaluated modifier triangle / vertex count via depsgraph (only if object has modifiers)
    eval_tris = metrics["triangles"]
    eval_verts = metrics["vertices"]
    if ir["modifiers"] and depsgraph is not None:
        eval_obj = obj.evaluated_get(depsgraph)
        eval_mesh = None
        try:
            eval_mesh = eval_obj.to_mesh()
            if eval_mesh is not None:
                n_ep = len(eval_mesh.polygons)
                if n_ep > 0:
                    import numpy as np  # type: ignore[import-not-found]

                    lt = np.empty(n_ep, dtype=np.int32)
                    eval_mesh.polygons.foreach_get("loop_total", lt)
                    eval_tris = int(np.sum(np.maximum(0, lt - 2)))
                else:
                    eval_tris = 0
                eval_verts = len(eval_mesh.vertices)
        except Exception:  # noqa: BLE001
            pass
        finally:
            if eval_mesh is not None:
                eval_obj.to_mesh_clear()

    if bool(albedo_cfg.get("enabled", False)) and textures:
        _analyze_albedo_lighting_pollution(textures, bpy_module)

    ir["shape_keys"] = _extract_shape_keys(mesh)
    ir["evaluated_triangles"] = eval_tris
    ir["evaluated_vertices"] = eval_verts
    ir["textures"] = textures
    return ir


def _extract_shape_keys(mesh: Any) -> list[dict[str, Any]]:
    """Extract non-Basis Blender Shape Keys (Blendshapes / Morph Targets) with vectorized delta magnitudes."""
    sk_owner = getattr(mesh, "shape_keys", None)
    if sk_owner is None:
        return []
    key_blocks = list(getattr(sk_owner, "key_blocks", []) or [])
    if len(key_blocks) <= 1:
        return []

    n_verts = len(mesh.vertices)
    if n_verts <= 0:
        return [{"name": str(kb.name), "max_delta": 0.0, "is_empty": True} for kb in key_blocks[1:]]

    import numpy as np  # type: ignore[import-not-found]

    basis_co = np.empty(n_verts * 3, dtype=np.float32)
    key_blocks[0].data.foreach_get("co", basis_co)

    out: list[dict[str, Any]] = []
    kb_buf = np.empty(n_verts * 3, dtype=np.float32)
    for kb in key_blocks[1:]:
        try:
            kb.data.foreach_get("co", kb_buf)
            diffs = np.abs(kb_buf - basis_co)
            finite_diffs = diffs[np.isfinite(diffs)]
            max_delta = float(np.max(finite_diffs)) if finite_diffs.size > 0 else 0.0
            has_nan = bool(finite_diffs.size < diffs.size)
        except Exception:  # noqa: BLE001
            max_delta = 0.0
            has_nan = False
        out.append(
            {
                "name": str(kb.name),
                "max_delta": round(max_delta, 6) if math.isfinite(max_delta) else 0.0,
                "is_empty": (not has_nan) and max_delta <= 1e-6,
                "has_non_finite": has_nan,
            }
        )
    return out


@register_extractor("ARMATURE")
def extract_armature_object(obj: Any, _depsgraph: Any, _bpy_module: Any, _policy: dict[str, Any]) -> dict[str, Any]:
    """Armature extractor capturing bone hierarchy, zero-length bones, and rig metrics."""
    ir = _base_object_ir(obj)
    arm = obj.data
    bones = list(getattr(arm, "bones", []) or [])

    zero_length_bones: list[str] = []
    max_depth = 0
    for b in bones:
        if float(getattr(b, "length", 0.0)) < 1e-4:
            zero_length_bones.append(b.name)
        depth = 0
        p = b.parent
        while p is not None and depth < 64:
            depth += 1
            p = p.parent
        if depth > max_depth:
            max_depth = depth

    ir["extras"]["armature"] = {
        "bone_count": len(bones),
        "bone_names": [b.name for b in bones],
        "root_bones": [b.name for b in bones if b.parent is None],
        "zero_length_bones": zero_length_bones,
        "max_hierarchy_depth": max_depth,
    }
    return ir

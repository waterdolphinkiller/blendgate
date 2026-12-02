"""Zero-Blender Pure-Python 3D Gaussian Splatting (3DGS) Adapter for `.ply` and `.spz` files.

Validates raw and compressed 3D Gaussian Splatting scenes (from Postshot, Nerfstudio, gsplat,
Polycam, Luma, and Niantic Scaniverse `.spz`) without requiring Blender or third-party packages:
- NaN / Inf numerical corruption detection (prevents GPU WebGPU/DX12/Vulkan compute-shader crashes)
- Splat count & Spherical Harmonics (SH) degree budgets
- Exploding oversized "floater" Gaussians & extreme-aspect needle splat detection
- Unpruned near-transparent opacity bloat ratio (protects GPU radix-sort bandwidth)
- Accurate GPU VRAM estimation and world bounding-box verification
"""

from __future__ import annotations

import gzip
import hashlib
import math
import struct
import time
from pathlib import Path
from typing import Any

from blendgate.adapters.base import AssetAdapter
from blendgate.core.runner import compute_file_sha256
from blendgate.engine import SceneIR, evaluate_scene_ir

SPZ_MAGIC = 0x5053474E  # "NGSP" little-endian

_PLY_TYPES: dict[str, tuple[str, int]] = {
    "char": ("b", 1),
    "int8": ("b", 1),
    "uchar": ("B", 1),
    "uint8": ("B", 1),
    "short": ("h", 2),
    "int16": ("h", 2),
    "ushort": ("H", 2),
    "uint16": ("H", 2),
    "int": ("i", 4),
    "int32": ("i", 4),
    "uint": ("I", 4),
    "uint32": ("I", 4),
    "float": ("f", 4),
    "float32": ("f", 4),
    "double": ("d", 8),
    "float64": ("d", 8),
}

MAX_SPLAT_SAMPLES = 100_000


def _sigmoid(x: float) -> float:
    if x >= 20.0:
        return 1.0
    if x <= -20.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def _infer_sh_degree(f_rest_count: int) -> int:
    if f_rest_count >= 45:
        return 3
    if f_rest_count >= 24:
        return 2
    if f_rest_count >= 9:
        return 1
    return 0


def _estimate_splat_vram_mb(splat_count: int, sh_degree: int, *, is_spz: bool = False) -> float:
    """Estimate GPU runtime VRAM footprint (MB) for unpacked float32/fp16 3DGS buffers."""
    sh_rest_floats = {0: 0, 1: 9, 2: 24, 3: 45}.get(sh_degree, 0)
    # Standard GPU runtime buffer: pos(12) + rot(16) + scale(12) + opacity(4) + sh_dc(12) + sh_rest(4*k)
    bytes_per_splat = 56 + (sh_rest_floats * (2 if is_spz else 4))
    return round((splat_count * bytes_per_splat) / (1024.0 * 1024.0), 3)


def _parse_ply_3dgs(path: Path) -> dict[str, Any]:
    """Parse ASCII or binary little/big-endian 3DGS `.ply` header and stream/sample splat metrics."""
    with path.open("rb") as f:
        header_lines: list[str] = []
        while True:
            raw_line = f.readline()
            if not raw_line:
                raise ValueError("Truncated PLY file: missing 'end_header'.")
            line = raw_line.decode("ascii", errors="replace").strip()
            header_lines.append(line)
            if line == "end_header":
                break
            if len(header_lines) > 2048:
                raise ValueError("Invalid PLY header (> 2048 header lines).")
        data_offset = f.tell()

        if not header_lines or header_lines[0] != "ply":
            raise ValueError("Invalid PLY magic header (expected 'ply').")

        fmt = ""
        vertex_count = 0
        vertex_seen = False
        in_vertex = False
        props: list[tuple[str, str]] = []  # (type_name, prop_name)
        pre_vertex_elements: list[tuple[int, list[str]]] = []  # (count, [type_name, ...])
        cur_pre_el: tuple[int, list[str]] | None = None

        for line in header_lines[1:]:
            parts = line.split()
            if not parts or parts[0] == "comment":
                continue
            if parts[0] == "format" and len(parts) >= 2:
                fmt = parts[1].lower()
            elif parts[0] == "element" and len(parts) >= 3:
                el_count = int(parts[2])
                if el_count < 0:
                    raise ValueError(f"Invalid PLY element count: {el_count}")
                if parts[1] == "vertex":
                    vertex_count = el_count
                    vertex_seen = True
                    in_vertex = True
                    cur_pre_el = None
                else:
                    in_vertex = False
                    if not vertex_seen:
                        cur_pre_el = (el_count, [])
                        pre_vertex_elements.append(cur_pre_el)
                    else:
                        cur_pre_el = None
            elif parts[0] == "property":
                if len(parts) < 2:
                    raise ValueError("Malformed PLY property declaration.")
                if in_vertex:
                    if parts[1] == "list":
                        raise ValueError("List properties inside PLY vertex element are not valid 3DGS splats.")
                    if len(parts) >= 3:
                        props.append((parts[1].lower(), parts[2]))
                elif cur_pre_el is not None:
                    if parts[1] == "list":
                        raise ValueError("List properties in elements preceding PLY vertex are unsupported.")
                    if len(parts) >= 3:
                        cur_pre_el[1].append(parts[1].lower())

        if fmt not in {"ascii", "binary_little_endian", "binary_big_endian"}:
            raise ValueError(f"Unsupported PLY format: {fmt!r}")
        if vertex_count < 0:
            raise ValueError(f"Invalid PLY vertex count: {vertex_count}")

        # Skip any elements declared before `vertex` so we start reading at the real vertex payload
        if pre_vertex_elements:
            if fmt == "ascii":
                for el_cnt, _ in pre_vertex_elements:
                    for _ in range(el_cnt):
                        if not f.readline():
                            raise ValueError("Truncated PLY file while skipping leading elements.")
                data_offset = f.tell()
            else:
                skip_bytes = 0
                for el_cnt, el_types in pre_vertex_elements:
                    el_stride = 0
                    for tname in el_types:
                        if tname not in _PLY_TYPES:
                            raise ValueError(f"Unsupported PLY property type: {tname!r}")
                        el_stride += _PLY_TYPES[tname][1]
                    skip_bytes += el_cnt * el_stride
                data_offset += skip_bytes
                f.seek(data_offset)

        prop_index = {name: idx for idx, (_, name) in enumerate(props)}
        ix = prop_index.get("x")
        iy = prop_index.get("y")
        iz = prop_index.get("z")
        iop = prop_index.get("opacity")
        is0 = prop_index.get("scale_0")
        is1 = prop_index.get("scale_1")
        is2 = prop_index.get("scale_2")
        rot_indices = [prop_index[k] for k in ("rot_0", "rot_1", "rot_2", "rot_3") if k in prop_index]
        sh_indices = [idx for idx, (_, nm) in enumerate(props) if nm.startswith(("f_dc_", "f_rest_"))]
        f_rest_count = sum(1 for _, nm in props if nm.startswith("f_rest_"))
        sh_degree = _infer_sh_degree(f_rest_count)
        has_gaussian = (is0 is not None and is1 is not None and is2 is not None and iop is not None)

        bmin = [math.inf, math.inf, math.inf]
        bmax = [-math.inf, -math.inf, -math.inf]
        nan_inf = 0
        low_opacity = 0
        oversized = 0
        needles = 0
        sampled = 0
        max_world_scale = 0.0

        step = max(1, vertex_count // MAX_SPLAT_SAMPLES) if vertex_count > MAX_SPLAT_SAMPLES else 1
        check_idx = [i for i in (ix, iy, iz, iop, is0, is1, is2, *rot_indices, *sh_indices) if i is not None]

        def _acc_row(vals: tuple[float, ...]) -> None:
            nonlocal nan_inf, low_opacity, oversized, needles, sampled, max_world_scale
            sampled += 1
            for ci in check_idx:
                if not math.isfinite(vals[ci]):
                    nan_inf += 1
                    return
            if ix is not None and iy is not None and iz is not None:
                x, y, z = float(vals[ix]), float(vals[iy]), float(vals[iz])
                if x < bmin[0]:
                    bmin[0] = x
                if x > bmax[0]:
                    bmax[0] = x
                if y < bmin[1]:
                    bmin[1] = y
                if y > bmax[1]:
                    bmax[1] = y
                if z < bmin[2]:
                    bmin[2] = z
                if z > bmax[2]:
                    bmax[2] = z
            if iop is not None:
                alpha = _sigmoid(float(vals[iop]))
                if alpha < 0.02:
                    low_opacity += 1
            if is0 is not None and is1 is not None and is2 is not None:
                s0, s1, s2 = float(vals[is0]), float(vals[is1]), float(vals[is2])
                s_max_log = max(s0, s1, s2)
                s_min_log = min(s0, s1, s2)
                # Guard math.exp overflow on extreme corrupted scales
                w_scale = math.exp(min(s_max_log, 40.0))
                if w_scale > max_world_scale:
                    max_world_scale = w_scale
                if w_scale > 2.0:
                    oversized += 1
                if (s_max_log - s_min_log) > math.log(50.0):
                    needles += 1

        if fmt == "ascii":
            rows_read = 0
            for idx in range(vertex_count):
                raw = f.readline()
                if not raw:
                    break
                rows_read += 1
                if idx % step != 0:
                    continue
                toks = raw.decode("ascii", errors="replace").split()
                if len(toks) < len(props):
                    nan_inf += 1
                    sampled += 1
                    continue
                _acc_row(tuple(float(t) for t in toks[: len(props)]))
            if rows_read < vertex_count:
                raise ValueError(
                    f"Truncated PLY ASCII payload: header declares {vertex_count} vertices, found {rows_read}."
                )
        else:
            endian = "<" if fmt == "binary_little_endian" else ">"
            fmt_chars: list[str] = [endian]
            stride = 0
            for tname, _ in props:
                if tname not in _PLY_TYPES:
                    raise ValueError(f"Unsupported PLY property type: {tname!r}")
                ch, sz = _PLY_TYPES[tname]
                fmt_chars.append(ch)
                stride += sz
            if vertex_count > 0 and stride <= 0:
                raise ValueError("Malformed binary PLY: vertex element declares zero byte properties.")
            file_size = path.stat().st_size
            required_bytes = data_offset + vertex_count * stride
            if file_size < required_bytes:
                raise ValueError(
                    f"Truncated PLY binary payload: expected at least {required_bytes} bytes for "
                    f"{vertex_count} vertices (stride={stride}), got {file_size}."
                )
            if vertex_count > 0:
                row_struct = struct.Struct("".join(fmt_chars))
                unpack_from = row_struct.unpack_from

                if step == 1:
                    chunk_rows = 8192
                    remaining = vertex_count
                    while remaining > 0:
                        take = min(chunk_rows, remaining)
                        buf = f.read(take * stride)
                        actual = len(buf) // stride
                        if actual <= 0:
                            break
                        for i in range(actual):
                            _acc_row(unpack_from(buf, i * stride))
                        remaining -= actual
                        if actual < take:
                            break
                else:
                    for idx in range(0, vertex_count, step):
                        f.seek(data_offset + idx * stride)
                        buf = f.read(stride)
                        if len(buf) < stride:
                            break
                        _acc_row(unpack_from(buf, 0))

    if not all(math.isfinite(v) for v in bmin + bmax):
        bmin = [0.0, 0.0, 0.0]
        bmax = [0.0, 0.0, 0.0]

    dims = [round(bmax[i] - bmin[i], 6) if math.isfinite(bmax[i] - bmin[i]) else 0.0 for i in range(3)]
    scale_factor = (vertex_count / max(1, sampled)) if sampled > 0 else 1.0
    return {
        "format_subtype": "ply",
        "splat_count": vertex_count,
        "sampled_splats": sampled,
        "sh_degree": sh_degree,
        "has_gaussian_properties": has_gaussian,
        "nan_inf_splats": int(round(nan_inf * scale_factor)) if nan_inf > 0 else 0,
        "low_opacity_ratio": round(low_opacity / max(1, sampled), 4),
        "oversized_splat_ratio": round(oversized / max(1, sampled), 4),
        "oversized_splats_est": int(round(oversized * scale_factor)) if oversized > 0 else 0,
        "needle_splat_ratio": round(needles / max(1, sampled), 4),
        "max_world_scale": round(min(max_world_scale, 1e6), 4),
        "estimated_vram_mb": _estimate_splat_vram_mb(vertex_count, sh_degree, is_spz=False),
        "bbox_min": [round(v, 6) for v in bmin],
        "bbox_max": [round(v, 6) for v in bmax],
        "dimensions": dims,
    }


def _decode_signed_24(b0: int, b1: int, b2: int) -> int:
    val = b0 | (b1 << 8) | (b2 << 16)
    if val & 0x800000:
        val -= 0x1000000
    return val


MAX_SPZ_POINTS = 20_000_000
MAX_SPZ_DECOMPRESSED_BYTES = 512 * 1024 * 1024


def _parse_spz_3dgs(path: Path) -> dict[str, Any]:
    """Parse Niantic Scaniverse gzipped `.spz` 3DGS container (v1/v2/v3) with gzip-bomb protection."""
    with gzip.open(path, "rb") as gz:
        hdr = gz.read(16)
        if len(hdr) < 16:
            raise ValueError("Truncated SPZ header (< 16 bytes after gzip decompression).")

        magic, version, num_points, sh_degree, frac_bits, flags, _reserved = struct.unpack("<IIIBBBB", hdr)
        if magic != SPZ_MAGIC:
            raise ValueError(f"Invalid SPZ magic 0x{magic:08x} (expected 0x{SPZ_MAGIC:08x} 'NGSP').")
        if version not in {1, 2, 3}:
            raise ValueError(f"Unsupported SPZ format version: {version}")
        if sh_degree > 3:
            raise ValueError(f"Unsupported SPZ spherical harmonics degree: {sh_degree}")
        if num_points > MAX_SPZ_POINTS:
            raise ValueError(f"SPZ point count {num_points:,} exceeds safety cap ({MAX_SPZ_POINTS:,}).")

        pos_stride = 6 if version == 1 else 9  # v1: 3x float16; v2/v3: 3x 24-bit fixed-point
        rot_stride = 4 if version == 3 else 3
        sh_rest_bytes = {0: 0, 1: 9, 2: 24, 3: 45}[sh_degree]
        bytes_per_point = pos_stride + 1 + 3 + 3 + rot_stride + sh_rest_bytes
        expected_body = num_points * bytes_per_point
        if 16 + expected_body > MAX_SPZ_DECOMPRESSED_BYTES:
            raise ValueError(
                f"SPZ declared payload ({16 + expected_body:,} bytes) exceeds decompressed safety cap."
            )
        # Bound read tightly around declared payload to block gzip decompression bombs
        max_read_body = min(MAX_SPZ_DECOMPRESSED_BYTES - 16, expected_body + 65536)
        rest = gz.read(max_read_body + 1)
        if len(rest) > max_read_body:
            raise ValueError(
                f"SPZ gzip stream exceeds expected size ({expected_body:,} bytes) — rejected as decompression bomb."
            )
        raw = hdr + rest

    pos_start = 16
    pos_end = pos_start + num_points * pos_stride
    alpha_start = pos_end
    alpha_end = alpha_start + num_points
    color_start = alpha_end
    color_end = color_start + num_points * 3
    scale_start = color_end
    scale_end = scale_start + num_points * 3
    rot_end = scale_end + num_points * rot_stride
    total_expected = rot_end + num_points * sh_rest_bytes

    if len(raw) < total_expected:
        raise ValueError(f"Truncated SPZ payload: expected at least {total_expected} bytes, got {len(raw)}.")

    bmin = [math.inf, math.inf, math.inf]
    bmax = [-math.inf, -math.inf, -math.inf]
    nan_inf = 0
    low_opacity = 0
    oversized = 0
    needles = 0
    sampled = 0
    max_world_scale = 0.0

    step = max(1, num_points // MAX_SPLAT_SAMPLES) if num_points > MAX_SPLAT_SAMPLES else 1
    inv_frac = 1.0 / float(1 << frac_bits) if frac_bits > 0 else 1.0
    f16_struct = struct.Struct("<eee")

    for i in range(0, num_points, step):
        sampled += 1
        poff = pos_start + i * pos_stride
        if version == 1:
            x, y, z = f16_struct.unpack_from(raw, poff)
        else:
            x = _decode_signed_24(raw[poff], raw[poff + 1], raw[poff + 2]) * inv_frac
            y = _decode_signed_24(raw[poff + 3], raw[poff + 4], raw[poff + 5]) * inv_frac
            z = _decode_signed_24(raw[poff + 6], raw[poff + 7], raw[poff + 8]) * inv_frac

        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            nan_inf += 1
            continue

        if x < bmin[0]:
            bmin[0] = x
        if x > bmax[0]:
            bmax[0] = x
        if y < bmin[1]:
            bmin[1] = y
        if y > bmax[1]:
            bmax[1] = y
        if z < bmin[2]:
            bmin[2] = z
        if z > bmax[2]:
            bmax[2] = z

        alpha = raw[alpha_start + i] / 255.0
        if alpha < 0.02:
            low_opacity += 1

        soff = scale_start + i * 3
        s0 = (raw[soff] / 16.0) - 10.0
        s1 = (raw[soff + 1] / 16.0) - 10.0
        s2 = (raw[soff + 2] / 16.0) - 10.0
        s_max_log = max(s0, s1, s2)
        s_min_log = min(s0, s1, s2)
        w_scale = math.exp(min(s_max_log, 40.0))
        if w_scale > max_world_scale:
            max_world_scale = w_scale
        if w_scale > 2.0:
            oversized += 1
        if (s_max_log - s_min_log) > math.log(50.0):
            needles += 1

    if not all(math.isfinite(v) for v in bmin + bmax):
        bmin = [0.0, 0.0, 0.0]
        bmax = [0.0, 0.0, 0.0]

    scale_factor = (num_points / max(1, sampled)) if sampled > 0 else 1.0
    return {
        "format_subtype": f"spz_v{version}",
        "spz_version": version,
        "spz_flags": flags,
        "splat_count": num_points,
        "sampled_splats": sampled,
        "sh_degree": int(sh_degree),
        "has_gaussian_properties": True,
        "nan_inf_splats": int(round(nan_inf * scale_factor)) if nan_inf > 0 else 0,
        "low_opacity_ratio": round(low_opacity / max(1, sampled), 4),
        "oversized_splat_ratio": round(oversized / max(1, sampled), 4),
        "oversized_splats_est": int(round(oversized * scale_factor)) if oversized > 0 else 0,
        "needle_splat_ratio": round(needles / max(1, sampled), 4),
        "max_world_scale": round(min(max_world_scale, 1e6), 4),
        "estimated_vram_mb": _estimate_splat_vram_mb(num_points, int(sh_degree), is_spz=True),
        "bbox_min": [round(v, 6) for v in bmin],
        "bbox_max": [round(v, 6) for v in bmax],
        "dimensions": [round(bmax[i] - bmin[i], 6) if math.isfinite(bmax[i] - bmin[i]) else 0.0 for i in range(3)],
    }


class GaussianSplatAdapter(AssetAdapter):
    """Pure-Python zero-Blender 3D Gaussian Splatting (`.ply`, `.spz`) quality gate adapter."""

    name = "3dgs"
    extensions = (".ply", ".spz")
    requires_blender = False

    def inspect(
        self,
        asset_path: Path,
        policy: dict[str, Any],
        *,
        blender_bin: Path | None = None,
        timeout_sec: int = 120,
        render_thumbs: bool = False,
        always_thumbs: bool = False,
        thumb_out_dir: Path | None = None,
        embed_thumbs_base64: bool = True,
        worker_pool: Any | None = None,
        extract_only: bool = False,
    ) -> dict[str, Any]:
        resolved = asset_path.resolve()
        start_ts = time.perf_counter()
        source_sha256 = compute_file_sha256(resolved)
        source_bytes = resolved.stat().st_size
        ext = resolved.suffix.lower().lstrip(".")

        try:
            metrics = _parse_spz_3dgs(resolved) if ext == "spz" else _parse_ply_3dgs(resolved)
        except Exception as exc:  # noqa: BLE001
            return {
                "schema_version": 1,
                "adapter": "3dgs",
                "blender_version": "n/a (native 3dgs adapter)",
                "asset_path": str(resolved),
                "asset_format": ext,
                "policy_id": policy.get("profile", {}).get("id", "unknown"),
                "status": "error",
                "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
                "source_sha256": source_sha256,
                "source_bytes": source_bytes,
                "source_unchanged": True,
                "error": f"Failed to parse 3DGS {ext.upper()} file: {exc}",
                "summary": {
                    "inspected_objects": 0,
                    "uninspected_objects": 0,
                    "total_findings": 0,
                    "errors": 0,
                    "warnings": 0,
                    "infos": 0,
                    "not_checked": 0,
                },
                "thumbnails": [],
                "inventory": [],
                "findings": [],
            }

        obj_name = resolved.stem
        splat_count = int(metrics["splat_count"])
        topo_sig = hashlib.sha256(f"3dgs:{ext}:{splat_count}:{metrics['sh_degree']}".encode()).hexdigest()[:16]

        splat_obj_ir: dict[str, Any] = {
            "name": obj_name,
            "bg_uid": None,
            "object_path": f"Scene/{obj_name}",
            "hierarchy_path": obj_name,
            "type": "GAUSSIAN_SPLAT",
            "collections": [],
            "is_linked": False,
            "library_filepath": None,
            "location": [0.0, 0.0, 0.0],
            "rotation": [0.0, 0.0, 0.0],
            "pivot_world": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "negative_world_determinant": False,
            "dimensions": metrics["dimensions"],
            "bbox_min": metrics["bbox_min"],
            "bbox_max": metrics["bbox_max"],
            "vertices": splat_count,
            "evaluated_vertices": splat_count,
            "edges": 0,
            "faces": 0,
            "triangles": 0,
            "evaluated_triangles": 0,
            "topology_signature": topo_sig,
            "material_slots": [],
            "textures": [],
            "modifiers": [],
            "extras": {"splat": metrics},
        }

        scene_ir_dict: dict[str, Any] = {
            "asset_path": str(resolved),
            "asset_name": resolved.name,
            "asset_format": ext,
            "adapter": "3dgs",
            "blender_version": "n/a (native 3dgs adapter)",
            "source_bytes": source_bytes,
            "unit_system": "METRIC",
            "scale_length": 1.0,
            "total_objects_in_file": 1,
            "uninspected_objects": [],
            "missing_linked_libraries": [],
            "objects": [splat_obj_ir],
            "extras": {"splat_vram_mb": metrics["estimated_vram_mb"]},
        }
        scene_ir = SceneIR.from_dict(scene_ir_dict)
        inv_entry = scene_ir.objects[0].to_inventory_dict()
        inv_entry["splat_metrics"] = metrics
        inventory = [inv_entry]

        findings = [] if extract_only else evaluate_scene_ir(scene_ir, policy)
        duration_ms = round((time.perf_counter() - start_ts) * 1000, 2)

        return {
            "schema_version": 1,
            "adapter": "3dgs",
            "blender_version": "n/a (native 3dgs adapter)",
            "asset_path": str(resolved),
            "asset_format": ext,
            "policy_id": policy.get("profile", {}).get("id", "unknown"),
            "status": "pass",
            "duration_ms": duration_ms,
            "source_sha256": source_sha256,
            "source_bytes": source_bytes,
            "source_unchanged": True,
            "scene_meta": {
                "unit_system": "METRIC",
                "scale_length": 1.0,
                "total_objects_in_file": 1,
            },
            "engine_meta": {
                "native_3dgs_parser": True,
                "unified_ir": True,
            },
            "summary": {
                "inspected_objects": 1,
                "uninspected_objects": 0,
                "total_findings": len(findings),
                "errors": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "error"),
                "warnings": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "warning"),
                "infos": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "info"),
                "not_checked": sum(1 for f in findings if f["status"] == "not_checked"),
            },
            "thumbnails": [],
            "scene_ir": scene_ir_dict,
            "inventory": inventory,
            "findings": findings,
        }

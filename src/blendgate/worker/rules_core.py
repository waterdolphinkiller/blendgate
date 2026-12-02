"""BlendGate core validation rules (Blender worker side — zero third-party dependencies).

Implements 24 production BlendGate rules:
  1.  naming.object_regex
  2.  naming.duplicate_names_in_scope
  3.  geometry.empty_mesh
  4.  geometry.triangle_budget (base + evaluated modifier stack)
  5.  geometry.degenerate_faces
  6.  geometry.loose_elements
  7.  geometry.non_manifold_edges
  8.  geometry.inverted_normals
  9.  modifiers.unapplied_modifiers
  10. transform.unapplied_scale
  11. transform.negative_scale
  12. scene.unit_system
  13. scene.missing_linked_libraries
  14. uv.active_layer
  15. uv.out_of_bounds
  16. uv.zero_area_faces
  17. uv.overlap
  18. uv.lightmap_channel
  19. material.empty_slots
  20. material.unassigned_faces
  21. texture.missing_files (external + UDIM tiled + packed)
  22. texture.max_dimension
  23. texture.color_space_role
  24. export.expected_lods
"""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path, PurePosixPath
from typing import Any

_BLENDER_SUFFIX_RE = re.compile(r"\.\d{3,}$")


def _is_excluded(obj_name: str, rule_cfg: dict[str, Any]) -> bool:
    patterns = rule_cfg.get("exclude_name_patterns", []) or []
    return any(re.search(pat, obj_name) for pat in patterns)


def _make_finding(
    *,
    rule_id: str,
    severity: str,
    asset: str,
    object_path: str,
    summary: str,
    observed: Any,
    expected: Any,
    unit: str = "",
    hint: str = "",
    status: str = "fail",
    required: bool = False,
    fix_available: bool = False,
    fix_risk: str = "R3",
    fix_action: str = "",
    extra_evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    evidence: list[dict[str, Any]] = [
        {"type": "measurement", "key": rule_id, "value": observed}
    ]
    if extra_evidence:
        evidence.extend(extra_evidence)

    finding: dict[str, Any] = {
        "rule_id": rule_id,
        "rule_version": 1,
        "severity": severity,
        "status": status,
        "asset": asset,
        "object_path": object_path,
        "summary": summary,
        "observed": observed,
        "expected": expected,
        "required": required,
        "evidence": evidence,
    }
    if unit:
        finding["unit"] = unit
    if hint or fix_available:
        fix_obj: dict[str, Any] = {
            "available": fix_available,
            "risk_level": fix_risk,
            "hint": hint,
        }
        if fix_action:
            fix_obj["action"] = fix_action
        finding["fix"] = fix_obj
    return finding


# ---------------------------------------------------------------------------
# Pure-Python image header dimension probe (for headless Blender when img.size == [0, 0])
# ---------------------------------------------------------------------------


def probe_image_bytes_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read pixel width & height from raw PNG/BMP/WebP/JPEG bytes (ideal for packed images)."""
    if len(data) < 16:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return (int(w), int(h))
    if data[:2] == b"BM" and len(data) >= 26:
        w, h = struct.unpack("<ii", data[18:26])
        return (abs(int(w)), abs(int(h)))
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return (w, h)
        if chunk == b"VP8L" and len(data) >= 25:
            bits = struct.unpack("<I", data[21:25])[0]
            return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        if chunk == b"VP8 " and len(data) >= 30:
            w, h = struct.unpack("<HH", data[26:30])
            return (w & 0x3FFF, h & 0x3FFF)
    if data[:2] == b"\xff\xd8":
        idx = 2
        n = len(data)
        while idx < n:
            while idx < n and data[idx] == 0xFF:
                idx += 1
            if idx >= n:
                break
            marker = data[idx]
            idx += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > n:
                break
            seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
            if marker in (
                0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
            ):
                if idx + 7 <= n:
                    h, w = struct.unpack(">HH", data[idx + 3 : idx + 7])
                    return (int(w), int(h))
                break
            idx += seg_len
    return None


def probe_image_dimensions(path: Path) -> tuple[int, int] | None:
    """Read pixel width & height directly from PNG/JPEG/BMP/TGA/WebP file headers."""
    try:
        with path.open("rb") as f:
            head = f.read(32)
            if len(head) < 16:
                return None

            # PNG
            if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
                w, h = struct.unpack(">II", head[16:24])
                return (int(w), int(h))

            # BMP
            if head[:2] == b"BM" and len(head) >= 26:
                w, h = struct.unpack("<ii", head[18:26])
                return (abs(int(w)), abs(int(h)))

            # WebP
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                chunk = head[12:16]
                if chunk == b"VP8X" and len(head) >= 30:
                    w = 1 + int.from_bytes(head[24:27], "little")
                    h = 1 + int.from_bytes(head[27:30], "little")
                    return (w, h)
                if chunk == b"VP8L" and len(head) >= 25:
                    bits = struct.unpack("<I", head[21:25])[0]
                    w = (bits & 0x3FFF) + 1
                    h = ((bits >> 14) & 0x3FFF) + 1
                    return (w, h)
                if chunk == b"VP8 " and len(head) >= 30:
                    w, h = struct.unpack("<HH", head[26:30])
                    return (w & 0x3FFF, h & 0x3FFF)

            # JPEG
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    byte = f.read(1)
                    if not byte:
                        break
                    while byte == b"\xff":
                        byte = f.read(1)
                    if not byte:
                        break
                    marker = byte[0]
                    if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                        continue
                    seg_len_bytes = f.read(2)
                    if len(seg_len_bytes) < 2:
                        break
                    seg_len = struct.unpack(">H", seg_len_bytes)[0]
                    if marker in (
                        0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                        0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
                    ):
                        sof = f.read(5)
                        if len(sof) == 5:
                            h, w = struct.unpack(">HH", sof[1:5])
                            return (int(w), int(h))
                        break
                    f.seek(max(0, seg_len - 2), 1)

            # TGA (checked last because TGA has no magic bytes)
            if path.suffix.lower() == ".tga" and len(head) >= 18:
                w, h = struct.unpack("<HH", head[12:16])
                if w > 0 and h > 0:
                    return (int(w), int(h))
    except OSError:
        return None
    return None


def _collect_material_images(mat: Any, visited_trees: set[int] | None = None) -> list[Any]:
    """Recursively collect all unique Image datablocks referenced by a Material node tree."""
    if mat is None or not getattr(mat, "use_nodes", True) or getattr(mat, "node_tree", None) is None:
        return []
    if visited_trees is None:
        visited_trees = set()

    images: list[Any] = []
    seen_img_ids: set[int] = set()

    def _walk(node_tree: Any) -> None:
        if node_tree is None:
            return
        tid = id(node_tree)
        if tid in visited_trees:
            return
        visited_trees.add(tid)
        for node in getattr(node_tree, "nodes", []):
            if getattr(node, "type", "") == "TEX_IMAGE":
                img = getattr(node, "image", None)
                if img is not None and id(img) not in seen_img_ids:
                    seen_img_ids.add(id(img))
                    images.append(img)
            elif getattr(node, "type", "") == "GROUP":
                sub_tree = getattr(node, "node_tree", None)
                if sub_tree is not None:
                    _walk(sub_tree)

    _walk(mat.node_tree)
    return images


def collect_object_textures(obj: Any, bpy_module: Any | None = None) -> list[dict[str, Any]]:
    """Collect structured metadata for all image textures referenced by an object's materials."""
    textures: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    for slot in getattr(obj, "material_slots", []):
        mat = getattr(slot, "material", None)
        if mat is None:
            continue
        for img in _collect_material_images(mat):
            img_name = getattr(img, "name", "")
            if img_name in seen_names:
                continue
            seen_names.add(img_name)

            source_kind = getattr(img, "source", "FILE")
            if source_kind not in {"FILE", "SEQUENCE", "TILED"}:
                continue

            raw_fp = str(getattr(img, "filepath", "") or "")
            packed_file = getattr(img, "packed_file", None)
            packed = packed_file is not None
            is_udim = source_kind == "TILED" or "<UDIM>" in raw_fp

            resolved_path: Path | None = None
            exists = False
            udim_tiles: list[int] = []
            missing_tiles: list[int] = []
            udim_existing_paths: list[Path] = []

            if raw_fp:
                if bpy_module is not None and hasattr(bpy_module, "path"):
                    abs_str = bpy_module.path.abspath(raw_fp, library=getattr(img, "library", None))
                else:
                    abs_str = raw_fp

                if is_udim:
                    tiles_prop = list(getattr(img, "tiles", []) or [])
                    udim_tiles = [int(t.number) for t in tiles_prop] if tiles_prop else [1001]
                    for tile_num in udim_tiles:
                        if "<UDIM>" in abs_str:
                            tile_str = abs_str.replace("<UDIM>", str(tile_num))
                        else:
                            # Replace 4-digit tile number (e.g. .1001.) with current tile number
                            tile_str = re.sub(r"(?<!\d)1\d{3}(?!\d)", str(tile_num), abs_str, count=1)
                        try:
                            tp = Path(tile_str)
                            if tp.is_file():
                                udim_existing_paths.append(tp)
                            else:
                                missing_tiles.append(tile_num)
                        except OSError:
                            missing_tiles.append(tile_num)
                    exists = len(udim_existing_paths) > 0 and len(missing_tiles) == 0
                    resolved_path = udim_existing_paths[0] if udim_existing_paths else Path(abs_str)
                else:
                    try:
                        resolved_path = Path(abs_str)
                        exists = resolved_path.is_file()
                    except OSError:
                        exists = False

            size = getattr(img, "size", (0, 0))
            width = int(size[0]) if len(size) >= 2 else 0
            height = int(size[1]) if len(size) >= 2 else 0

            if is_udim and udim_existing_paths:
                for tp in udim_existing_paths:
                    probed = probe_image_dimensions(tp)
                    if probed is not None:
                        width = max(width, probed[0])
                        height = max(height, probed[1])
            elif (width == 0 or height == 0) and packed and packed_file is not None:
                try:
                    raw_packed = bytes(packed_file.data)
                    probed = probe_image_bytes_dimensions(raw_packed)
                    if probed is not None:
                        width, height = probed
                except Exception:  # noqa: BLE001
                    pass
                if width == 0 or height == 0:
                    try:
                        _ = img.pixels[0] if len(img.pixels) > 0 else None
                        size = getattr(img, "size", (0, 0))
                        width = int(size[0]) if len(size) >= 2 else 0
                        height = int(size[1]) if len(size) >= 2 else 0
                    except Exception:  # noqa: BLE001
                        pass
            elif (width == 0 or height == 0) and exists and resolved_path is not None:
                probed = probe_image_dimensions(resolved_path)
                if probed is not None:
                    width, height = probed

            cs_settings = getattr(img, "colorspace_settings", None)
            colorspace = str(getattr(cs_settings, "name", "")) if cs_settings is not None else ""

            textures.append(
                {
                    "name": img_name,
                    "filepath": raw_fp,
                    "resolved_path": str(resolved_path) if resolved_path else "",
                    "width": width,
                    "height": height,
                    "colorspace": colorspace,
                    "packed": packed,
                    "is_udim": is_udim,
                    "udim_tiles": udim_tiles,
                    "missing_tiles": missing_tiles,
                    "exists": True if packed else exists,
                }
            )
    return textures


# ---------------------------------------------------------------------------
# 1. Naming Rules
# ---------------------------------------------------------------------------


def check_object_regex(
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    pattern = cfg.get("pattern")
    if not pattern:
        return []
    if not re.search(pattern, obj_name):
        msg = cfg.get("message") or f"Object name '{obj_name}' does not match required pattern '{pattern}'."
        return [
            _make_finding(
                rule_id="naming.object_regex",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary=msg,
                observed=obj_name,
                expected={"pattern": pattern},
                hint=f"Rename '{obj_name}' to conform to pattern {pattern}.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_duplicate_names_in_scope(
    objects_info: list[dict[str, str]],
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Detect exact duplicates, case-insensitive collisions, and Blender `.001` suffix duplicates."""
    if not cfg.get("enabled", True):
        return []

    case_insensitive = bool(cfg.get("case_insensitive", True))
    detect_numeric_suffix = bool(cfg.get("detect_blender_numeric_suffix", True))

    groups: dict[str, list[dict[str, str]]] = {}
    for item in objects_info:
        name = item["name"]
        if _is_excluded(name, cfg):
            continue
        key = _BLENDER_SUFFIX_RE.sub("", name) if detect_numeric_suffix else name
        if case_insensitive:
            key = key.lower()
        groups.setdefault(key, []).append(item)

    findings: list[dict[str, Any]] = []
    for norm_key, members in sorted(groups.items()):
        if len(members) > 1:
            names = [m["name"] for m in members]
            for m in members:
                findings.append(
                    _make_finding(
                        rule_id="naming.duplicate_names_in_scope",
                        severity=cfg.get("severity", "error"),
                        asset=asset_name,
                        object_path=m["object_path"],
                        summary=f"Duplicate or colliding object name detected in scope ({', '.join(names)}).",
                        observed=names,
                        expected={"unique_normalized_name": norm_key},
                        hint="Rename colliding objects to unique names without Blender '.001' suffixes.",
                        required=bool(cfg.get("required", False)),
                    )
                )
    return findings


# ---------------------------------------------------------------------------
# 2. Geometry & Topology Rules
# ---------------------------------------------------------------------------


def check_empty_mesh(
    bm: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    vert_count = len(bm.verts)
    face_count = len(bm.faces)
    if vert_count == 0 or face_count == 0:
        return [
            _make_finding(
                rule_id="geometry.empty_mesh",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary="Mesh has zero vertices or zero faces.",
                observed={"vertices": vert_count, "faces": face_count},
                expected={"min_vertices": 3, "min_faces": 1},
                hint="Remove empty mesh objects or add valid geometry before export.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_triangle_budget(
    bm: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
    *,
    evaluated_triangles: int | None = None,
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    max_tris = int(cfg.get("max_triangles", 15000))
    base_tris = sum(len(f.verts) - 2 for f in bm.faces if len(f.verts) >= 3)
    check_eval = bool(cfg.get("check_evaluated", True))
    effective_tris = max(base_tris, evaluated_triangles) if (check_eval and evaluated_triangles is not None) else base_tris

    if effective_tris > max_tris:
        if evaluated_triangles is not None and evaluated_triangles > base_tris and check_eval:
            summary = (
                f"Evaluated triangulated count ({evaluated_triangles:,}, base={base_tris:,}) "
                f"exceeds configured budget ({max_tris:,}) due to active modifiers."
            )
            observed: Any = {"evaluated_triangles": evaluated_triangles, "base_triangles": base_tris}
        else:
            summary = f"Triangulated polygon count ({base_tris:,}) exceeds configured budget ({max_tris:,})."
            observed = base_tris
        return [
            _make_finding(
                rule_id="geometry.triangle_budget",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary=summary,
                observed=observed,
                expected={"max": max_tris},
                unit="triangles",
                hint="Optimize topology, reduce Subdivision/Bevel modifier levels, or add LODs.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_degenerate_faces(
    bm: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    epsilon = float(cfg.get("area_epsilon", 1e-7))
    degen_indices = [f.index for f in bm.faces if len(f.verts) < 3 or f.calc_area() <= epsilon]
    if degen_indices:
        return [
            _make_finding(
                rule_id="geometry.degenerate_faces",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Detected {len(degen_indices)} degenerate or zero-area face(s).",
                observed=len(degen_indices),
                expected={"max": 0, "area_epsilon": epsilon},
                unit="faces",
                hint="Merge collapsed vertices by distance or dissolve zero-area faces.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_loose_elements(
    bm: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    check_verts = bool(cfg.get("check_vertices", True))
    check_edges = bool(cfg.get("check_edges", True))

    loose_verts = sum(1 for v in bm.verts if len(v.link_edges) == 0) if check_verts else 0
    loose_edges = sum(1 for e in bm.edges if len(e.link_faces) == 0) if check_edges else 0

    flagged: dict[str, int] = {}
    if loose_verts > 0:
        flagged["loose_vertices"] = loose_verts
    if loose_edges > 0:
        flagged["loose_edges"] = loose_edges

    if flagged:
        return [
            _make_finding(
                rule_id="geometry.loose_elements",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Detected loose mesh elements ({flagged}).",
                observed=flagged,
                expected={"loose_vertices": 0, "loose_edges": 0},
                unit="elements",
                hint="Run Mesh > Clean Up > Delete Loose to remove stray vertices and wire edges.",
                required=bool(cfg.get("required", False)),
                fix_available=True,
                fix_risk="R2",
                fix_action="clean_loose_elements",
            )
        ]
    return []


def check_non_manifold_edges(
    bm: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []

    include_boundary = bool(cfg.get("include_boundary_edges", False))
    include_wire = bool(cfg.get("include_wire_edges", True))
    include_multi = bool(cfg.get("include_multi_face_edges", True))

    wire_count = 0
    boundary_count = 0
    multi_face_count = 0

    for edge in bm.edges:
        linked = len(edge.link_faces)
        if linked == 0:
            wire_count += 1
        elif linked == 1:
            boundary_count += 1
        elif linked > 2:
            multi_face_count += 1

    flagged: dict[str, int] = {}
    if include_wire and wire_count > 0:
        flagged["wire_edges"] = wire_count
    if include_multi and multi_face_count > 0:
        flagged["multi_face_edges"] = multi_face_count
    if include_boundary and boundary_count > 0:
        flagged["boundary_edges"] = boundary_count

    if flagged:
        return [
            _make_finding(
                rule_id="geometry.non_manifold_edges",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path=object_path,
                summary="Detected non-manifold edge conditions.",
                observed=flagged,
                expected={"wire_edges": 0, "multi_face_edges": 0},
                unit="edges",
                hint="Inspect internal faces, stray wire edges, or T-junctions.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


# ---------------------------------------------------------------------------
# 3. Transform & Scene Rules
# ---------------------------------------------------------------------------


def check_unapplied_scale(
    obj: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    expected = [float(v) for v in cfg.get("expected_scale", [1.0, 1.0, 1.0])]
    tol = float(cfg.get("tolerance", 1e-4))
    scale = [round(float(v), 6) for v in obj.scale]
    if any(abs(s - e) > tol for s, e in zip(scale, expected, strict=False)):
        all_positive = all(s > 0.0 for s in scale)
        return [
            _make_finding(
                rule_id="transform.unapplied_scale",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Object has unapplied scale {scale} (expected {expected}).",
                observed=scale,
                expected=expected,
                hint="Apply object scale (Ctrl+A > Scale) before exporting.",
                required=bool(cfg.get("required", False)),
                fix_available=all_positive,
                fix_risk="R2" if all_positive else "R3",
                fix_action="apply_scale" if all_positive else "",
            )
        ]
    return []


def check_negative_scale(
    obj: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    scale = [round(float(v), 6) for v in obj.scale]
    neg_axis = any(s < 0.0 for s in scale)
    neg_det = False
    mat_world = getattr(obj, "matrix_world", None)
    if mat_world is not None and hasattr(mat_world, "to_3x3"):
        try:
            neg_det = float(mat_world.to_3x3().determinant()) < 0.0
        except Exception:  # noqa: BLE001
            neg_det = False

    if neg_axis or neg_det:
        return [
            _make_finding(
                rule_id="transform.negative_scale",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Object has negative scale ({scale}) which inverts face normals on export.",
                observed={"scale": scale, "negative_world_determinant": neg_det},
                expected={"all_axes_positive": True},
                hint="Apply scale and recalculate outside normals (Shift+N) in Edit Mode.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_scene_unit_system(
    scene: Any,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True):
        return []
    unit_settings = getattr(scene, "unit_settings", None)
    if unit_settings is None:
        return []
    expected_sys = str(cfg.get("expected_system", "METRIC"))
    expected_scale = float(cfg.get("expected_scale_length", 1.0))
    tol = float(cfg.get("tolerance", 1e-4))

    obs_sys = str(getattr(unit_settings, "system", "NONE"))
    obs_scale = float(getattr(unit_settings, "scale_length", 1.0))

    if obs_sys != expected_sys or abs(obs_scale - expected_scale) > tol:
        return [
            _make_finding(
                rule_id="scene.unit_system",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path="Scene",
                summary=f"Scene unit system is {obs_sys} (scale_length={obs_scale}), expected {expected_sys} ({expected_scale}).",
                observed={"system": obs_sys, "scale_length": round(obs_scale, 6)},
                expected={"system": expected_sys, "scale_length": expected_scale},
                hint=f"Set Scene Properties > Units to {expected_sys} with Unit Scale {expected_scale}.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


# ---------------------------------------------------------------------------
# 4. UV Integrity Rules
# ---------------------------------------------------------------------------


def check_uv_active_layer(
    mesh: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    if len(mesh.uv_layers) == 0:
        return [
            _make_finding(
                rule_id="uv.active_layer",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary="Mesh has no UV map layer.",
                observed=0,
                expected={"min_uv_layers": 1},
                unit="layers",
                hint="Create and unwrap at least one UV map before export.",
                required=bool(cfg.get("required", False)),
            )
        ]
    if mesh.uv_layers.active is None:
        return [
            _make_finding(
                rule_id="uv.active_layer",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary="Mesh has UV layers but no active UV layer selected.",
                observed=[layer.name for layer in mesh.uv_layers],
                expected="active UV layer set",
                hint="Mark the primary UV layer as active in Mesh Data Properties.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def measure_uv_out_of_bounds(bm: Any, mesh: Any, allowed_range: list[float] | tuple[float, float] = (0.0, 1.0)) -> tuple[int, int]:
    """Return (out_of_bounds_loops, non_finite_loops) on active UV layer."""
    if len(mesh.uv_layers) == 0:
        return (0, 0)
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        return (0, 0)
    u_min, u_max = float(allowed_range[0]), float(allowed_range[1])
    oob = 0
    non_finite = 0
    for face in bm.faces:
        for loop in face.loops:
            u, v = loop[uv_layer].uv
            if not (math.isfinite(u) and math.isfinite(v)):
                non_finite += 1
            elif u < u_min or u > u_max or v < u_min or v > u_max:
                oob += 1
    return (oob, non_finite)


def check_uv_out_of_bounds(
    bm: Any,
    mesh: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    if cfg.get("allow_udims", False):
        return []
    if len(mesh.uv_layers) == 0:
        return []

    allowed_range = cfg.get("allowed_range", [0.0, 1.0])
    u_min, u_max = float(allowed_range[0]), float(allowed_range[1])
    out_of_bounds_loops, non_finite_loops = measure_uv_out_of_bounds(bm, mesh, (u_min, u_max))

    if non_finite_loops > 0 or out_of_bounds_loops > 0:
        return [
            _make_finding(
                rule_id="uv.out_of_bounds",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path=object_path,
                summary="UV coordinates fall outside permitted [0, 1] range or are non-finite.",
                observed={
                    "out_of_bounds_loops": out_of_bounds_loops,
                    "non_finite_loops": non_finite_loops,
                },
                expected={"range": [u_min, u_max]},
                unit="uv_loops",
                hint="Pack UV islands inside 0..1 space or enable allow_udims in profile.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def _uv_polygon_area_2d(coords: list[tuple[float, float]]) -> float:
    n = len(coords)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        x1, y1 = coords[i]
        x2, y2 = coords[(i + 1) % n]
        acc += x1 * y2 - x2 * y1
    return abs(acc) * 0.5


def check_uv_zero_area_faces(
    bm: Any,
    mesh: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    if len(mesh.uv_layers) == 0:
        return []
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        return []

    epsilon = float(cfg.get("area_epsilon", 1e-8))
    zero_count = 0
    for face in bm.faces:
        coords = [(float(loop[uv_layer].uv[0]), float(loop[uv_layer].uv[1])) for loop in face.loops]
        if any(not (math.isfinite(u) and math.isfinite(v)) for u, v in coords):
            zero_count += 1
            continue
        if _uv_polygon_area_2d(coords) <= epsilon:
            zero_count += 1

    if zero_count > 0:
        return [
            _make_finding(
                rule_id="uv.zero_area_faces",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Detected {zero_count} face(s) with zero or collapsed UV area.",
                observed=zero_count,
                expected={"max": 0, "area_epsilon": epsilon},
                unit="faces",
                hint="Re-unwrap collapsed UV islands so lightmaps and normal maps bake cleanly.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


# ---------------------------------------------------------------------------
# 5. Materials & Textures Rules
# ---------------------------------------------------------------------------


def check_material_empty_slots(
    obj: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    empty_indices = [i for i, slot in enumerate(getattr(obj, "material_slots", [])) if slot.material is None]
    if empty_indices:
        return [
            _make_finding(
                rule_id="material.empty_slots",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Object has {len(empty_indices)} empty material slot(s) at index {empty_indices}.",
                observed=empty_indices,
                expected={"empty_slots": 0},
                unit="slots",
                hint="Assign a valid material or remove unused empty material slots.",
                required=bool(cfg.get("required", False)),
                fix_available=True,
                fix_risk="R2",
                fix_action="remove_empty_material_slots",
            )
        ]
    return []


def check_material_unassigned_faces(
    bm: Any,
    obj: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    if len(bm.faces) == 0:
        return []

    # Collision proxies (UCX_/UBX_/USP_/UCP_) do not require materials unless explicitly included
    default_col_exclude = cfg.get("exclude_collision_proxies", True)
    if default_col_exclude and re.match(r"^(UCX|UBX|USP|UCP)_", obj_name):
        return []

    slots = list(getattr(obj, "material_slots", []))
    unassigned = 0
    for f in bm.faces:
        idx = getattr(f, "material_index", -1)
        if idx < 0 or idx >= len(slots) or slots[idx].material is None:
            unassigned += 1

    if unassigned > 0:
        return [
            _make_finding(
                rule_id="material.unassigned_faces",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary=f"{unassigned} face(s) have no valid material assigned.",
                observed=unassigned,
                expected={"max_unassigned_faces": 0},
                unit="faces",
                hint="Assign a valid material to all renderable faces.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_texture_rules(
    textures: list[dict[str, Any]],
    obj_name: str,
    object_path: str,
    asset_name: str,
    rules_cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Evaluate texture.missing_files, texture.max_dimension, and texture.color_space_role."""
    findings: list[dict[str, Any]] = []

    missing_cfg = rules_cfg.get("texture.missing_files", {})
    dim_cfg = rules_cfg.get("texture.max_dimension", {})
    cs_cfg = rules_cfg.get("texture.color_space_role", {})

    # 1. texture.missing_files
    if missing_cfg.get("enabled", True) and not _is_excluded(obj_name, missing_cfg):
        for tex in textures:
            if not tex.get("packed") and not tex.get("exists"):
                missing_tiles = tex.get("missing_tiles") or []
                if tex.get("is_udim") and missing_tiles:
                    summary = f"Missing UDIM tile file(s) {missing_tiles} for image '{tex['name']}': '{tex['filepath']}'."
                    obs: dict[str, Any] = {
                        "image": tex["name"],
                        "filepath": tex["filepath"],
                        "missing_tiles": missing_tiles,
                    }
                else:
                    summary = f"Missing external texture file for image '{tex['name']}': '{tex['filepath']}'."
                    obs = {
                        "image": tex["name"],
                        "filepath": tex["filepath"],
                        "resolved": tex.get("resolved_path", ""),
                    }
                findings.append(
                    _make_finding(
                        rule_id="texture.missing_files",
                        severity=missing_cfg.get("severity", "error"),
                        asset=asset_name,
                        object_path=object_path,
                        summary=summary,
                        observed=obs,
                        expected={"exists_or_packed": True},
                        hint="Fix broken texture path (File > External Data > Find Missing Files) or pack textures.",
                        required=bool(missing_cfg.get("required", False)),
                    )
                )

    # 2. texture.max_dimension
    if dim_cfg.get("enabled", True) and not _is_excluded(obj_name, dim_cfg):
        max_dim = int(dim_cfg.get("max_dimension", 2048))
        for tex in textures:
            w, h = int(tex.get("width", 0)), int(tex.get("height", 0))
            if max(w, h) > max_dim:
                findings.append(
                    _make_finding(
                        rule_id="texture.max_dimension",
                        severity=dim_cfg.get("severity", "warning"),
                        asset=asset_name,
                        object_path=object_path,
                        summary=f"Texture '{tex['name']}' resolution {w}x{h} exceeds max dimension {max_dim}px.",
                        observed={"image": tex["name"], "width": w, "height": h},
                        expected={"max_dimension": max_dim},
                        unit="px",
                        hint=f"Resize texture '{tex['name']}' to <= {max_dim}x{max_dim}.",
                        required=bool(dim_cfg.get("required", False)),
                    )
                )

    # 3. texture.color_space_role
    if cs_cfg.get("enabled", True) and not _is_excluded(obj_name, cs_cfg):
        role_rules = cs_cfg.get("rules", []) or []
        for tex in textures:
            # Match against filename stem first (stripping Blender '//' relative prefix so Windows doesn't treat it as UNC)
            candidates = []
            if tex.get("filepath"):
                clean_fp = str(tex["filepath"]).replace("\\", "/")
                if clean_fp.startswith("//"):
                    clean_fp = clean_fp[2:]
                stem = PurePosixPath(clean_fp).stem
                if stem:
                    candidates.append(stem)
            img_stem = PurePosixPath(str(tex["name"])).stem
            if img_stem and img_stem not in candidates:
                candidates.append(img_stem)

            observed_cs = str(tex.get("colorspace", ""))
            for r in role_rules:
                pat = r.get("suffix_pattern")
                expected_cs = str(r.get("expected_colorspace", ""))
                if not pat or not expected_cs:
                    continue
                if any(re.search(pat, cand, flags=re.IGNORECASE) for cand in candidates):
                    if observed_cs.lower() != expected_cs.lower():
                        findings.append(
                            _make_finding(
                                rule_id="texture.color_space_role",
                                severity=cs_cfg.get("severity", "warning"),
                                asset=asset_name,
                                object_path=object_path,
                                summary=(
                                    f"Texture '{tex['name']}' uses color space '{observed_cs}' "
                                    f"but matches role pattern '{pat}' expecting '{expected_cs}'."
                                ),
                                observed={"image": tex["name"], "colorspace": observed_cs},
                                expected={"colorspace": expected_cs, "suffix_pattern": pat},
                                hint=f"Change Image Texture color space for '{tex['name']}' to '{expected_cs}'.",
                                required=bool(cs_cfg.get("required", False)),
                                fix_available=True,
                                fix_risk="R2",
                                fix_action="fix_texture_colorspace",
                            )
                        )
                    break

    return findings


# ---------------------------------------------------------------------------
# 6. Export, Modifiers, Normals, Linked Libraries & Advanced UV Rules
# ---------------------------------------------------------------------------


def check_inverted_normals(
    bm: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Detect inconsistent face winding across manifold edges and inward-facing closed shells."""
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    if len(bm.faces) == 0:
        return []

    inconsistent_edges = 0
    for edge in bm.edges:
        if len(edge.link_faces) == 2 and len(edge.link_loops) == 2:
            if edge.link_loops[0].vert == edge.link_loops[1].vert:
                inconsistent_edges += 1

    # Check signed volume per closed manifold connected component (catches inside-out shells)
    visited: set[int] = set()
    inverted_shells = 0
    for face in bm.faces:
        if face.index in visited:
            continue
        stack = [face]
        comp_faces: list[Any] = []
        visited.add(face.index)
        is_closed_manifold = True
        comp_inconsistent = False

        while stack:
            cur = stack.pop()
            comp_faces.append(cur)
            for edge in cur.edges:
                lf = edge.link_faces
                if len(lf) != 2:
                    is_closed_manifold = False
                else:
                    if len(edge.link_loops) == 2 and edge.link_loops[0].vert == edge.link_loops[1].vert:
                        comp_inconsistent = True
                    for nb in lf:
                        if nb.index not in visited:
                            visited.add(nb.index)
                            stack.append(nb)

        if is_closed_manifold and not comp_inconsistent and len(comp_faces) >= 4:
            vol6 = 0.0
            for f in comp_faces:
                verts = [v.co for v in f.verts]
                if len(verts) < 3:
                    continue
                v0 = verts[0]
                for i in range(1, len(verts) - 1):
                    v1 = verts[i]
                    v2 = verts[i + 1]
                    vol6 += (
                        v0[0] * (v1[1] * v2[2] - v1[2] * v2[1])
                        + v0[1] * (v1[2] * v2[0] - v1[0] * v2[2])
                        + v0[2] * (v1[0] * v2[1] - v1[1] * v2[0])
                    )
            if vol6 < -1e-6:
                inverted_shells += 1

    if inconsistent_edges > 0 or inverted_shells > 0:
        return [
            _make_finding(
                rule_id="geometry.inverted_normals",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path=object_path,
                summary=(
                    f"Detected inverted or inconsistent face normals "
                    f"(inconsistent_edges={inconsistent_edges}, inverted_closed_shells={inverted_shells})."
                ),
                observed={
                    "inconsistent_winding_edges": inconsistent_edges,
                    "inverted_closed_shells": inverted_shells,
                },
                expected={"inconsistent_winding_edges": 0, "inverted_closed_shells": 0},
                hint="Recalculate face normals outside (Edit Mode > Shift+N).",
                required=bool(cfg.get("required", False)),
                fix_available=True,
                fix_risk="R2",
                fix_action="recalculate_normals",
            )
        ]
    return []


def check_unapplied_modifiers(
    obj: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Flag unapplied modifiers that can cause export triangle/topology mismatches."""
    if not cfg.get("enabled", True) or _is_excluded(obj_name, cfg):
        return []
    allowed_types = {str(t).upper() for t in (cfg.get("allowed_modifier_types", []) or [])}
    ignore_disabled = bool(cfg.get("ignore_disabled", False))

    flagged: list[dict[str, str]] = []
    for mod in getattr(obj, "modifiers", []):
        m_type = str(getattr(mod, "type", "UNKNOWN")).upper()
        if m_type in allowed_types:
            continue
        if ignore_disabled and not getattr(mod, "show_viewport", True) and not getattr(mod, "show_render", True):
            continue
        flagged.append({"name": str(getattr(mod, "name", "")), "type": m_type})

    if flagged:
        return [
            _make_finding(
                rule_id="modifiers.unapplied_modifiers",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Object has {len(flagged)} unapplied modifier(s): {[m['type'] for m in flagged]}.",
                observed=flagged,
                expected={"unapplied_modifiers": 0, "allowed_types": sorted(allowed_types)},
                unit="modifiers",
                hint="Apply constructive modifiers before final export or whitelist safe modifier types in policy.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_missing_linked_libraries(
    bpy_module: Any,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Detect broken or missing external linked `.blend` libraries."""
    if not cfg.get("enabled", True):
        return []
    libs = list(getattr(getattr(bpy_module, "data", None), "libraries", []) or [])
    if not libs:
        return []

    missing: list[dict[str, str]] = []
    for lib in libs:
        raw_fp = str(getattr(lib, "filepath", "") or "")
        abs_fp = bpy_module.path.abspath(raw_fp) if hasattr(bpy_module, "path") else raw_fp
        is_missing_flag = bool(getattr(lib, "is_missing", False))
        try:
            exists = Path(abs_fp).is_file() if abs_fp else False
        except OSError:
            exists = False
        if is_missing_flag or not exists:
            missing.append({"name": str(getattr(lib, "name", "")), "filepath": raw_fp, "resolved": abs_fp})

    if missing:
        return [
            _make_finding(
                rule_id="scene.missing_linked_libraries",
                severity=cfg.get("severity", "error"),
                asset=asset_name,
                object_path="Scene",
                summary=f"Detected {len(missing)} missing external linked library file(s).",
                observed=missing,
                expected={"missing_libraries": 0},
                hint="Relink missing library .blend files or make linked assets local before delivery.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def _tris_2d_overlap(
    t1: tuple[tuple[float, float], tuple[float, float], tuple[float, float]],
    t2: tuple[tuple[float, float], tuple[float, float], tuple[float, float]],
) -> bool:
    """Exact 2D Separating Axis Theorem (SAT) strict overlap test for two triangles."""
    for tri in (t1, t2):
        for i in range(3):
            p1 = tri[i]
            p2 = tri[(i + 1) % 3]
            nx = -(p2[1] - p1[1])
            ny = p2[0] - p1[0]
            if nx == 0.0 and ny == 0.0:
                continue
            p1_0 = t1[0][0] * nx + t1[0][1] * ny
            p1_1 = t1[1][0] * nx + t1[1][1] * ny
            p1_2 = t1[2][0] * nx + t1[2][1] * ny
            min1 = min(p1_0, p1_1, p1_2)
            max1 = max(p1_0, p1_1, p1_2)

            p2_0 = t2[0][0] * nx + t2[0][1] * ny
            p2_1 = t2[1][0] * nx + t2[1][1] * ny
            p2_2 = t2[2][0] * nx + t2[2][1] * ny
            min2 = min(p2_0, p2_1, p2_2)
            max2 = max(p2_0, p2_1, p2_2)

            if max1 <= min2 or max2 <= min1:
                return False
    return True


def measure_uv_overlaps(
    bm: Any,
    uv_layer: Any,
    *,
    max_faces_limit: int = 20000,
    area_epsilon: float = 1e-8,
    shrink: float = 0.005,
) -> dict[str, Any]:
    """Spatial-grid accelerated 2D UV triangle overlap detector (zero false positives on shared seams)."""
    if len(bm.faces) > max_faces_limit:
        return {
            "skipped": True,
            "reason": f"face count ({len(bm.faces)}) exceeds max_faces_limit ({max_faces_limit})",
            "overlapping_faces": 0,
            "total_uv_faces": len(bm.faces),
            "overlap_ratio": 0.0,
        }

    tris: list[tuple[int, tuple[tuple[float, float], tuple[float, float], tuple[float, float]], tuple[float, float, float, float]]] = []
    extents: list[float] = []
    valid_face_count = 0

    for face in bm.faces:
        pts = [(float(loop[uv_layer].uv[0]), float(loop[uv_layer].uv[1])) for loop in face.loops]
        if len(pts) < 3 or any(not (math.isfinite(u) and math.isfinite(v)) for u, v in pts):
            continue
        if _uv_polygon_area_2d(pts) <= area_epsilon:
            continue
        valid_face_count += 1

        p0 = pts[0]
        for i in range(1, len(pts) - 1):
            p1, p2 = pts[i], pts[i + 1]
            if _uv_polygon_area_2d([p0, p1, p2]) <= area_epsilon:
                continue
            cx = (p0[0] + p1[0] + p2[0]) / 3.0
            cy = (p0[1] + p1[1] + p2[1]) / 3.0
            a = (p0[0] + (cx - p0[0]) * shrink, p0[1] + (cy - p0[1]) * shrink)
            b = (p1[0] + (cx - p1[0]) * shrink, p1[1] + (cy - p1[1]) * shrink)
            c = (p2[0] + (cx - p2[0]) * shrink, p2[1] + (cy - p2[1]) * shrink)
            min_x = min(a[0], b[0], c[0])
            min_y = min(a[1], b[1], c[1])
            max_x = max(a[0], b[0], c[0])
            max_y = max(a[1], b[1], c[1])
            tris.append((face.index, (a, b, c), (min_x, min_y, max_x, max_y)))
            extents.append(max(max_x - min_x, max_y - min_y))

    if len(tris) < 2:
        return {
            "skipped": False,
            "overlapping_faces": 0,
            "total_uv_faces": valid_face_count,
            "overlap_ratio": 0.0,
        }

    extents.sort()
    median_ext = extents[len(extents) // 2]
    cell_size = max(0.01, min(0.25, median_ext * 1.5))

    grid: dict[tuple[int, int], list[int]] = {}
    large_indices: list[int] = []
    for idx, (_fi, _tri, (min_x, min_y, max_x, max_y)) in enumerate(tris):
        gx0 = math.floor(min_x / cell_size)
        gy0 = math.floor(min_y / cell_size)
        gx1 = math.floor(max_x / cell_size)
        gy1 = math.floor(max_y / cell_size)
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 64:
            large_indices.append(idx)
            continue
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                grid.setdefault((gx, gy), []).append(idx)

    overlapping_faces: set[int] = set()
    checked_pairs: set[tuple[int, int]] = set()

    def _test_pair(i: int, j: int) -> None:
        if i == j:
            return
        pair = (i, j) if i < j else (j, i)
        if pair in checked_pairs:
            return
        checked_pairs.add(pair)
        fi, tri_i, bb_i = tris[i]
        fj, tri_j, bb_j = tris[j]
        if fi == fj:
            return
        if bb_i[2] <= bb_j[0] or bb_j[2] <= bb_i[0] or bb_i[3] <= bb_j[1] or bb_j[3] <= bb_i[1]:
            return
        if _tris_2d_overlap(tri_i, tri_j):
            overlapping_faces.add(fi)
            overlapping_faces.add(fj)

    for bucket in grid.values():
        n_b = len(bucket)
        if n_b < 2:
            continue
        for a_pos in range(n_b):
            ia = bucket[a_pos]
            for b_pos in range(a_pos + 1, n_b):
                _test_pair(ia, bucket[b_pos])

    for li in large_indices:
        for oi in range(len(tris)):
            _test_pair(li, oi)

    ratio = round(len(overlapping_faces) / max(1, valid_face_count), 4)
    return {
        "skipped": False,
        "overlapping_faces": len(overlapping_faces),
        "total_uv_faces": valid_face_count,
        "overlap_ratio": ratio,
    }


def check_uv_overlap(
    bm: Any,
    mesh: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Detect overlapping UV faces/islands on the active UV layer."""
    if not cfg.get("enabled", False) or _is_excluded(obj_name, cfg):
        return []
    if len(mesh.uv_layers) == 0:
        return []
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        return []

    max_ratio = float(cfg.get("max_overlap_ratio", 0.02))
    max_faces_limit = int(cfg.get("max_faces_limit", 20000))
    res = measure_uv_overlaps(bm, uv_layer, max_faces_limit=max_faces_limit)

    if res.get("skipped"):
        return [
            _make_finding(
                rule_id="uv.overlap",
                severity="info",
                asset=asset_name,
                object_path=object_path,
                summary=f"UV overlap check skipped: {res['reason']}.",
                observed=res["total_uv_faces"],
                expected={"max_faces_limit": max_faces_limit},
                status="not_checked",
                required=bool(cfg.get("required", False)),
            )
        ]

    if res["overlap_ratio"] > max_ratio and res["overlapping_faces"] > 0:
        return [
            _make_finding(
                rule_id="uv.overlap",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path=object_path,
                summary=(
                    f"Detected {res['overlapping_faces']} overlapping UV face(s) "
                    f"({res['overlap_ratio'] * 100:.1f}%, limit {max_ratio * 100:.1f}%)."
                ),
                observed=res,
                expected={"max_overlap_ratio": max_ratio},
                unit="faces",
                hint="Repack UV islands without overlaps (UV > Pack Islands) or move intentionally stacked mirror UVs outside baked sets.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_uv_lightmap_channel(
    bm: Any,
    mesh: Any,
    obj_name: str,
    object_path: str,
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Validate dedicated Lightmap UV channel (typically UV index 1): presence, [0,1] bounds, non-zero area, zero overlap."""
    if not cfg.get("enabled", False) or _is_excluded(obj_name, cfg):
        return []

    ch_idx = int(cfg.get("channel_index", 1))
    if len(mesh.uv_layers) <= ch_idx:
        return [
            _make_finding(
                rule_id="uv.lightmap_channel",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Missing Lightmap UV channel at index {ch_idx} (found {len(mesh.uv_layers)} UV layer(s)).",
                observed=[layer.name for layer in mesh.uv_layers],
                expected={"min_uv_layers": ch_idx + 1, "channel_index": ch_idx},
                unit="layers",
                hint=f"Create a second non-overlapping UV map (index {ch_idx}, e.g. 'LightmapUV') packed inside [0, 1].",
                required=bool(cfg.get("required", False)),
            )
        ]

    target_name = mesh.uv_layers[ch_idx].name
    uv_layer = bm.loops.layers.uv.get(target_name)
    if uv_layer is None:
        return []

    issues: dict[str, Any] = {}
    if bool(cfg.get("require_in_bounds", True)):
        oob = 0
        for face in bm.faces:
            for loop in face.loops:
                u, v = loop[uv_layer].uv
                if not (math.isfinite(u) and math.isfinite(v)) or u < 0.0 or u > 1.0 or v < 0.0 or v > 1.0:
                    oob += 1
        if oob > 0:
            issues["out_of_bounds_loops"] = oob

    eps = float(cfg.get("area_epsilon", 1e-8))
    zero_faces = 0
    for face in bm.faces:
        coords = [(float(loop[uv_layer].uv[0]), float(loop[uv_layer].uv[1])) for loop in face.loops]
        if any(not (math.isfinite(u) and math.isfinite(v)) for u, v in coords) or _uv_polygon_area_2d(coords) <= eps:
            zero_faces += 1
    if zero_faces > 0:
        issues["zero_area_faces"] = zero_faces

    max_ov = float(cfg.get("max_overlap_ratio", 0.0))
    ov_res = measure_uv_overlaps(bm, uv_layer, max_faces_limit=int(cfg.get("max_faces_limit", 20000)))
    if not ov_res.get("skipped") and ov_res["overlap_ratio"] > max_ov and ov_res["overlapping_faces"] > 0:
        issues["overlapping_faces"] = ov_res["overlapping_faces"]
        issues["overlap_ratio"] = ov_res["overlap_ratio"]

    if issues:
        return [
            _make_finding(
                rule_id="uv.lightmap_channel",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path=object_path,
                summary=f"Lightmap UV channel '{target_name}' (index {ch_idx}) has integrity defects: {issues}.",
                observed={"channel": target_name, **issues},
                expected={"out_of_bounds_loops": 0, "zero_area_faces": 0, "max_overlap_ratio": max_ov},
                hint=f"Repack Lightmap UV '{target_name}' cleanly inside [0, 1] with padding and zero overlapping faces.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def check_expected_lods(
    object_names: list[str],
    asset_name: str,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    if not cfg.get("enabled", False):
        return []
    levels = [str(lv) for lv in cfg.get("levels", ["LOD0", "LOD1", "LOD2"])]
    missing: list[str] = []
    for lv in levels:
        pat = re.compile(rf"(?:^|[_\-\.]){re.escape(lv)}(?:$|[_\-\.])", re.IGNORECASE)
        if not any(pat.search(name) for name in object_names):
            missing.append(lv)
    if missing:
        return [
            _make_finding(
                rule_id="export.expected_lods",
                severity=cfg.get("severity", "warning"),
                asset=asset_name,
                object_path="Scene",
                summary=f"Missing required LOD level(s) in scope: {', '.join(missing)}.",
                observed={"present_objects": object_names, "missing_lods": missing},
                expected={"levels": levels},
                hint=f"Author or generate meshes for missing LOD level(s): {', '.join(missing)}.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


# ---------------------------------------------------------------------------
# Aggregated Evaluators
# ---------------------------------------------------------------------------


def evaluate_mesh_rules(
    *,
    bm: Any,
    mesh: Any,
    obj: Any = None,
    obj_name: str,
    object_path: str,
    asset_name: str,
    rules_cfg: dict[str, Any],
    textures: list[dict[str, Any]] | None = None,
    evaluated_triangles: int | None = None,
) -> list[dict[str, Any]]:
    """Run all per-object rules (naming, geometry, modifiers, transform, UV, material, texture)."""
    findings: list[dict[str, Any]] = []
    findings.extend(check_object_regex(obj_name, object_path, asset_name, rules_cfg.get("naming.object_regex", {})))
    findings.extend(check_empty_mesh(bm, obj_name, object_path, asset_name, rules_cfg.get("geometry.empty_mesh", {})))
    findings.extend(
        check_triangle_budget(
            bm,
            obj_name,
            object_path,
            asset_name,
            rules_cfg.get("geometry.triangle_budget", {}),
            evaluated_triangles=evaluated_triangles,
        )
    )
    findings.extend(check_degenerate_faces(bm, obj_name, object_path, asset_name, rules_cfg.get("geometry.degenerate_faces", {})))
    findings.extend(check_loose_elements(bm, obj_name, object_path, asset_name, rules_cfg.get("geometry.loose_elements", {})))
    findings.extend(check_non_manifold_edges(bm, obj_name, object_path, asset_name, rules_cfg.get("geometry.non_manifold_edges", {})))
    findings.extend(check_inverted_normals(bm, obj_name, object_path, asset_name, rules_cfg.get("geometry.inverted_normals", {"enabled": False})))

    if obj is not None:
        findings.extend(check_unapplied_modifiers(obj, obj_name, object_path, asset_name, rules_cfg.get("modifiers.unapplied_modifiers", {"enabled": False})))
        findings.extend(check_unapplied_scale(obj, obj_name, object_path, asset_name, rules_cfg.get("transform.unapplied_scale", {})))
        findings.extend(check_negative_scale(obj, obj_name, object_path, asset_name, rules_cfg.get("transform.negative_scale", {})))

    findings.extend(check_uv_active_layer(mesh, obj_name, object_path, asset_name, rules_cfg.get("uv.active_layer", {})))
    findings.extend(check_uv_out_of_bounds(bm, mesh, obj_name, object_path, asset_name, rules_cfg.get("uv.out_of_bounds", {})))
    findings.extend(check_uv_zero_area_faces(bm, mesh, obj_name, object_path, asset_name, rules_cfg.get("uv.zero_area_faces", {})))
    findings.extend(check_uv_overlap(bm, mesh, obj_name, object_path, asset_name, rules_cfg.get("uv.overlap", {"enabled": False})))
    findings.extend(check_uv_lightmap_channel(bm, mesh, obj_name, object_path, asset_name, rules_cfg.get("uv.lightmap_channel", {"enabled": False})))

    if obj is not None:
        findings.extend(check_material_empty_slots(obj, obj_name, object_path, asset_name, rules_cfg.get("material.empty_slots", {})))
        findings.extend(check_material_unassigned_faces(bm, obj, obj_name, object_path, asset_name, rules_cfg.get("material.unassigned_faces", {})))

    if textures is not None:
        findings.extend(check_texture_rules(textures, obj_name, object_path, asset_name, rules_cfg))

    return findings

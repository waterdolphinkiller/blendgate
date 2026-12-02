"""Unified built-in BlendGate validation rules evaluated over format-agnostic SceneIR / ObjectIR.

Evaluated ONCE across `.blend`, `.fbx`, `.glb`, `.gltf`, and future `.usd` adapters — eliminating
cross-format rule duplication while preserving 100% deterministic parity.
"""

from __future__ import annotations

import math
import re
from pathlib import PurePosixPath
from typing import Any

from blendgate.engine.ir import ObjectIR, SceneIR, make_finding
from blendgate.engine.registry import DEFAULT_RULE_REGISTRY, compile_regex, is_name_excluded

_BLENDER_SUFFIX_RE = re.compile(r"\.\d{3,}$")
_COMMON_ENGINE_EXTENSIONS = {
    "KHR_materials_pbrSpecularGlossiness",
    "KHR_materials_unlit",
    "KHR_materials_clearcoat",
    "KHR_materials_transmission",
    "KHR_materials_ior",
    "KHR_materials_specular",
    "KHR_materials_sheen",
    "KHR_materials_emissive_strength",
    "KHR_texture_transform",
    "KHR_mesh_quantization",
    "KHR_draco_mesh_compression",
    "KHR_texture_basisu",
    "EXT_meshopt_compression",
    "KHR_lights_punctual",
    "EXT_texture_webp",
}


# ---------------------------------------------------------------------------
# Scene-level built-in rules
# ---------------------------------------------------------------------------


@DEFAULT_RULE_REGISTRY.rule(
    "scene.unit_system",
    scope="scene",
    formats=("blend", "fbx", "usd"),
    default_enabled=True,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_scene_unit_system(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    expected_sys = str(cfg.get("expected_system", "METRIC"))
    expected_scale = float(cfg.get("expected_scale_length", 1.0))
    tol = float(cfg.get("tolerance", 1e-4))
    scale_finite = math.isfinite(scene.scale_length)
    if scene.unit_system != expected_sys or (not scale_finite) or abs(scene.scale_length - expected_scale) > tol:
        return [
            make_finding(
                rule_id="scene.unit_system",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path="Scene",
                summary=(
                    f"Scene unit system is {scene.unit_system} (scale_length={scene.scale_length}), "
                    f"expected {expected_sys} ({expected_scale})."
                ),
                observed={
                    "system": scene.unit_system,
                    "scale_length": round(scene.scale_length, 6) if scale_finite else None,
                },
                expected={"system": expected_sys, "scale_length": expected_scale},
                hint=f"Set Scene Properties > Units to {expected_sys} with Unit Scale {expected_scale}.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "scene.missing_linked_libraries",
    scope="scene",
    formats=("blend",),
    default_enabled=True,
    default_severity="error",
    plugin_source="builtin",
)
def rule_missing_linked_libraries(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    if not scene.missing_linked_libraries:
        return []
    return [
        make_finding(
            rule_id="scene.missing_linked_libraries",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path="Scene",
            summary=f"Detected {len(scene.missing_linked_libraries)} missing external linked library file(s).",
            observed=scene.missing_linked_libraries,
            expected={"missing_libraries": 0},
            hint="Relink missing library .blend files or make linked assets local before delivery.",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "scene.uninspected_object_type",
    scope="scene",
    formats=("blend", "fbx", "glb", "gltf", "usd"),
    default_enabled=True,
    default_severity="info",
    plugin_source="builtin",
)
def rule_uninspected_object_types(scene: SceneIR, _cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for uninsp in scene.uninspected_objects:
        if not isinstance(uninsp, dict):
            continue
        uname = str(uninsp.get("name") or "Unknown")
        utype = str(uninsp.get("type") or "UNKNOWN")
        findings.append(
            {
                "rule_id": "scene.uninspected_object_type",
                "rule_version": 1,
                "severity": "info",
                "status": "not_checked",
                "required": False,
                "asset": scene.asset_name,
                "object_path": uname,
                "summary": f"Object type '{utype}' is outside mesh inspection scope.",
                "observed": utype,
                "expected": "MESH",
                "evidence": [{"type": "object_reference", "key": "object_type", "value": utype}],
            }
        )
    return findings


@DEFAULT_RULE_REGISTRY.rule(
    "scene.empty_scope",
    scope="scene",
    formats=("blend", "fbx", "usd"),
    default_enabled=True,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_empty_scope(scene: SceneIR, cfg: dict[str, Any], policy: dict[str, Any]) -> list[dict[str, Any]]:
    if len(scene.objects) == 0 and scene.total_objects_in_file > 0:
        inc_cols = policy.get("scope", {}).get("include_objects", {}).get("collections", [])
        return [
            make_finding(
                rule_id="scene.empty_scope",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path="Scene",
                summary=(
                    f"No mesh objects matched policy scope (collections={inc_cols or 'ALL'}). "
                    f"File contains {scene.total_objects_in_file} total object(s)."
                ),
                observed={"inspected_objects": 0, "total_objects_in_file": scene.total_objects_in_file},
                expected={"min_inspected_objects": 1, "collections": inc_cols},
                hint=f"Place exportable meshes inside collection {inc_cols} or adjust scope.include_objects.collections.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "naming.duplicate_names_in_scope",
    scope="scene",
    default_enabled=True,
    default_severity="error",
    plugin_source="builtin",
)
def rule_duplicate_names(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    case_insensitive = bool(cfg.get("case_insensitive", True))
    detect_numeric = bool(cfg.get("detect_blender_numeric_suffix", True))
    groups: dict[str, list[ObjectIR]] = {}
    for obj in scene.objects:
        if is_name_excluded(obj.name, cfg):
            continue
        key = _BLENDER_SUFFIX_RE.sub("", obj.name) if detect_numeric else obj.name
        if case_insensitive:
            key = key.lower()
        groups.setdefault(key, []).append(obj)

    findings: list[dict[str, Any]] = []
    for norm_key, members in sorted(groups.items()):
        if len(members) > 1:
            names = [m.name for m in members]
            for m in members:
                findings.append(
                    make_finding(
                        rule_id="naming.duplicate_names_in_scope",
                        severity=cfg.get("severity", "error"),
                        asset=scene.asset_name,
                        object_path=m.object_path,
                        summary=f"Duplicate or colliding object name detected in scope ({', '.join(names)}).",
                        observed=names,
                        expected={"unique_normalized_name": norm_key},
                        hint="Rename colliding objects to unique names without Blender '.001' suffixes.",
                        required=bool(cfg.get("required", False)),
                    )
                )
    return findings


@DEFAULT_RULE_REGISTRY.rule(
    "export.expected_lods",
    scope="scene",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_expected_lods(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    levels = [str(lv) for lv in (cfg.get("levels") or cfg.get("required_lods") or ["LOD0", "LOD1", "LOD2"])]
    names = [o.name for o in scene.objects]
    missing = [
        lv
        for lv in levels
        if not any(re.search(rf"(?:^|[_\-\.]){re.escape(lv)}(?:$|[_\-\.])", n, re.IGNORECASE) for n in names)
    ]
    if missing:
        return [
            make_finding(
                rule_id="export.expected_lods",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path="Scene",
                summary=f"Missing required LOD level(s) in scope: {', '.join(missing)}.",
                observed={"present_objects": names, "missing_lods": missing},
                expected={"levels": levels},
                hint=f"Author or generate meshes for missing LOD level(s): {', '.join(missing)}.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "export.file_size_budget",
    scope="scene",
    formats=("blend", "fbx", "glb", "gltf", "usd", "ply", "spz"),
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_export_file_size_budget(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    if scene.source_bytes <= 0:
        return []
    max_mb = float(cfg.get("max_size_mb", 25.0))
    size_mb = round(scene.source_bytes / (1024.0 * 1024.0), 3)
    if size_mb > max_mb:
        return [
            make_finding(
                rule_id="export.file_size_budget",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path="Scene",
                summary=f"Asset file size ({size_mb:.2f} MB) exceeds delivery budget ({max_mb:.2f} MB).",
                observed={"file_size_mb": size_mb, "source_bytes": scene.source_bytes},
                expected={"max_size_mb": max_mb},
                unit="MB",
                hint="Reduce texture resolution, apply KTX2/Draco/Meshopt compression, or decimate excess geometry.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "texture.vram_budget",
    scope="scene",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_texture_vram_budget(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    max_vram_mb = float(cfg.get("max_vram_mb", 64.0))
    bpp = float(cfg.get("bytes_per_pixel", 1.0))  # ~1.0 BPP for BC7/ASTC compressed, 4.0 for uncompressed RGBA8
    mip_mult = float(cfg.get("mipmap_multiplier", 1.3333))

    seen: set[tuple[str, str, int, int]] = set()
    total_bytes = 0.0
    breakdown: list[dict[str, Any]] = []
    for obj in scene.objects:
        for tex in obj.textures:
            if tex.width <= 0 or tex.height <= 0:
                continue
            key = (tex.name, tex.filepath, tex.width, tex.height)
            if key in seen:
                continue
            seen.add(key)
            tex_bytes = float(tex.width) * float(tex.height) * bpp * mip_mult
            total_bytes += tex_bytes
            breakdown.append(
                {
                    "image": tex.name,
                    "resolution": f"{tex.width}x{tex.height}",
                    "vram_mb": round(tex_bytes / (1024.0 * 1024.0), 3),
                }
            )

    est_mb = round(total_bytes / (1024.0 * 1024.0), 3)
    if est_mb > max_vram_mb:
        return [
            make_finding(
                rule_id="texture.vram_budget",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path="Scene",
                summary=(
                    f"Estimated texture GPU VRAM ({est_mb:.2f} MB across {len(breakdown)} texture(s)) "
                    f"exceeds budget ({max_vram_mb:.2f} MB)."
                ),
                observed={
                    "estimated_vram_mb": est_mb,
                    "texture_count": len(breakdown),
                    "bytes_per_pixel": bpp,
                    "textures": breakdown[:15],
                },
                expected={"max_vram_mb": max_vram_mb},
                unit="MB",
                hint="Downscale secondary maps, pack Roughness/Metallic/AO into ORM channels, or use KTX2/BCn compression.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "gltf.missing_buffer",
    scope="scene",
    formats=("glb", "gltf"),
    default_enabled=True,
    default_severity="error",
    plugin_source="builtin",
)
def rule_gltf_missing_buffers(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for uri in scene.extras.get("missing_buffers", []) or []:
        findings.append(
            make_finding(
                rule_id="gltf.missing_buffer",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path="Scene",
                summary=f"Referenced external binary buffer not found: '{uri}'.",
                observed=uri,
                expected="existing .bin buffer file",
                hint="Include all external .bin files in the delivery package or export as self-contained .glb.",
                required=bool(cfg.get("required", False)),
            )
        )
    return findings


@DEFAULT_RULE_REGISTRY.rule(
    "gltf.extensions_compatibility",
    scope="scene",
    formats=("glb", "gltf"),
    default_enabled=True,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_gltf_extensions(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    allowed = set(cfg.get("allowed_extensions", _COMMON_ENGINE_EXTENSIONS))
    req = list(scene.extras.get("extensions_required", []) or [])
    unsupported = [e for e in req if e not in allowed]
    if unsupported:
        return [
            make_finding(
                rule_id="gltf.extensions_compatibility",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path="Scene",
                summary=f"glTF requires non-standard/unapproved extension(s): {unsupported}.",
                observed=unsupported,
                expected={"allowed_extensions": sorted(allowed)},
                hint="Disable unsupported glTF export extensions or add them to profile allowed_extensions.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


# ---------------------------------------------------------------------------
# Per-object built-in rules (shared across ALL formats!)
# ---------------------------------------------------------------------------


@DEFAULT_RULE_REGISTRY.rule("naming.object_regex", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_object_regex(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    pattern = cfg.get("pattern")
    if not pattern or compile_regex(pattern).search(obj.name):
        return []
    msg = cfg.get("message") or f"Object name '{obj.name}' does not match required pattern '{pattern}'."
    return [
        make_finding(
            rule_id="naming.object_regex",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=msg,
            observed=obj.name,
            expected={"pattern": pattern},
            hint=f"Rename '{obj.name}' to conform to pattern {pattern}.",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule("geometry.empty_mesh", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_empty_mesh(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if obj.vertices == 0 or obj.faces == 0:
        return [
            make_finding(
                rule_id="geometry.empty_mesh",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary="Mesh has zero vertices or zero faces.",
                observed={"vertices": obj.vertices, "faces": obj.faces},
                expected={"min_vertices": 3, "min_faces": 1},
                hint="Remove empty mesh objects or add valid geometry before export.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule("geometry.triangle_budget", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_triangle_budget(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    max_tris = int(cfg.get("max_triangles", 15000))
    check_eval = bool(cfg.get("check_evaluated", True))
    eval_tris = obj.evaluated_triangles or obj.triangles
    effective = max(obj.triangles, eval_tris) if check_eval else obj.triangles
    if effective > max_tris:
        if check_eval and eval_tris > obj.triangles:
            summary = (
                f"Evaluated triangulated count ({eval_tris:,}, base={obj.triangles:,}) "
                f"exceeds configured budget ({max_tris:,}) due to active modifiers."
            )
            observed: Any = {"evaluated_triangles": eval_tris, "base_triangles": obj.triangles}
        else:
            summary = f"Triangulated polygon count ({obj.triangles:,}) exceeds configured budget ({max_tris:,})."
            observed = obj.triangles
        return [
            make_finding(
                rule_id="geometry.triangle_budget",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=summary,
                observed=observed,
                expected={"max": max_tris},
                unit="triangles",
                hint="Optimize topology, reduce Subdivision/Bevel modifier levels, or add LODs.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


def _elem_evidence(obj: ObjectIR, defect_key: str, elem_type_key: str) -> list[dict[str, Any]]:
    indices = obj.defect_elements.get(defect_key)
    if not indices:
        return []
    return [{"type": "mesh_elements", "key": elem_type_key, "value": indices}]


@DEFAULT_RULE_REGISTRY.rule("geometry.degenerate_faces", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_degenerate_faces(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if obj.degenerate_faces <= 0:
        return []
    return [
        make_finding(
            rule_id="geometry.degenerate_faces",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"Detected {obj.degenerate_faces} degenerate or zero-area face(s).",
            observed=obj.degenerate_faces,
            expected={"max": 0, "area_epsilon": float(cfg.get("area_epsilon", 1e-7))},
            unit="faces",
            hint="Merge collapsed vertices by distance or dissolve zero-area faces.",
            required=bool(cfg.get("required", False)),
            extra_evidence=_elem_evidence(obj, "degenerate_faces", "face_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule("geometry.ngons", scope="object", formats=("blend", "fbx", "usd"), default_enabled=False, default_severity="warning", plugin_source="builtin")
def rule_ngons(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    max_ngons = int(cfg.get("max_ngons", 0))
    max_ratio = float(cfg.get("max_ngon_ratio", 0.0))
    ratio = (obj.ngon_faces / obj.faces) if obj.faces > 0 else 0.0
    if obj.ngon_faces > max_ngons and (max_ratio <= 0.0 or ratio > max_ratio):
        return [
            make_finding(
                rule_id="geometry.ngons",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Detected {obj.ngon_faces} N-gon face(s) (>4 vertices, {ratio * 100:.1f}% of faces).",
                observed={"ngon_faces": obj.ngon_faces, "total_faces": obj.faces, "ngon_ratio": round(ratio, 4)},
                expected={"max_ngons": max_ngons, "max_ngon_ratio": max_ratio},
                unit="faces",
                hint="Triangulate or convert N-gons to quads/triangles so engine shading and deformation stay predictable.",
                required=bool(cfg.get("required", False)),
                fix_available=True,
                fix_risk="R2",
                fix_action="triangulate_ngons",
                extra_evidence=_elem_evidence(obj, "ngon_faces", "face_indices"),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "geometry.floating_fragments",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_floating_fragments(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if obj.shell_count <= 1 or not obj.shell_face_counts:
        return []
    max_frag_faces = int(cfg.get("max_fragment_faces", 16))
    max_frag_ratio = float(cfg.get("max_fragment_ratio", 0.01))
    max_allowed = int(cfg.get("max_floating_fragments", 0))
    main_shell = obj.shell_face_counts[0]
    thresh = max(max_frag_faces, int(obj.faces * max_frag_ratio))
    # Any secondary shell strictly smaller than the primary shell and <= threshold is flagged as debris
    fragments = [c for c in obj.shell_face_counts[1:] if c <= thresh and c < main_shell]
    if len(fragments) > max_allowed:
        return [
            make_finding(
                rule_id="geometry.floating_fragments",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=(
                    f"Detected {len(fragments)} small disconnected floating fragment shell(s) "
                    f"(total_shells={obj.shell_count}, fragment_faces={sum(fragments)})."
                ),
                observed={
                    "floating_fragments": len(fragments),
                    "total_shells": obj.shell_count,
                    "main_shell_faces": main_shell,
                    "sample_fragment_face_counts": fragments[:20],
                },
                expected={"max_floating_fragments": max_allowed, "fragment_threshold_faces": thresh},
                unit="shells",
                hint="Remove disconnected floating micro-shells left by AI 3D reconstruction or boolean operations.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "collision.convex_hull",
    scope="object",
    formats=("blend", "fbx", "usd"),
    default_enabled=False,
    default_severity="error",
    plugin_source="builtin",
)
def rule_collision_convex_hull(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    col_pattern = str(cfg.get("collider_pattern", r"^(UCX|UBX|USP|UCP)_"))
    if not compile_regex(col_pattern, re.IGNORECASE).search(obj.name):
        return []

    max_verts = int(cfg.get("max_vertices", 256))
    max_tris = int(cfg.get("max_triangles", 512))
    concavity_tol = float(cfg.get("concavity_tolerance", 0.005))

    issues: dict[str, Any] = {}
    if obj.vertices > max_verts:
        issues["vertices"] = obj.vertices
    if obj.triangles > max_tris:
        issues["triangles"] = obj.triangles
    if obj.boundary_edges > 0 or obj.multi_face_edges > 0 or obj.wire_edges > 0:
        issues["non_closed_manifold"] = {
            "boundary_edges": obj.boundary_edges,
            "multi_face_edges": obj.multi_face_edges,
            "wire_edges": obj.wire_edges,
        }
    if obj.convexity_max_violation is not None and obj.convexity_max_violation > concavity_tol:
        issues["concavity_violation"] = obj.convexity_max_violation

    if issues:
        return [
            make_finding(
                rule_id="collision.convex_hull",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Collision proxy '{obj.name}' violates convex hull requirements: {list(issues.keys())}.",
                observed=issues,
                expected={
                    "max_vertices": max_verts,
                    "max_triangles": max_tris,
                    "closed_manifold": True,
                    "max_concavity_violation": concavity_tol,
                },
                hint="Rebuild collider using Mesh > Convex Hull (or split concave shapes into multiple UCX_*_01/_02 hulls).",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "geometry.loose_elements",
    scope="object",
    formats=("blend", "fbx", "usd"),
    default_enabled=True,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_loose_elements(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    flagged: dict[str, int] = {}
    if bool(cfg.get("check_vertices", True)) and obj.loose_vertices > 0:
        flagged["loose_vertices"] = obj.loose_vertices
    if bool(cfg.get("check_edges", True)) and obj.loose_edges > 0:
        flagged["loose_edges"] = obj.loose_edges
    if not flagged:
        return []
    return [
        make_finding(
            rule_id="geometry.loose_elements",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"Detected loose mesh elements ({flagged}).",
            observed=flagged,
            expected={"loose_vertices": 0, "loose_edges": 0},
            unit="elements",
            hint="Run Mesh > Clean Up > Delete Loose to remove stray vertices and wire edges.",
            required=bool(cfg.get("required", False)),
            fix_available=True,
            fix_risk="R2",
            fix_action="clean_loose_elements",
            extra_evidence=_elem_evidence(obj, "loose_vertices", "vertex_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "geometry.non_manifold_edges",
    scope="object",
    formats=("blend", "fbx", "usd"),
    default_enabled=True,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_non_manifold_edges(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    flagged: dict[str, int] = {}
    if bool(cfg.get("include_wire_edges", True)) and obj.wire_edges > 0:
        flagged["wire_edges"] = obj.wire_edges
    if bool(cfg.get("include_multi_face_edges", True)) and obj.multi_face_edges > 0:
        flagged["multi_face_edges"] = obj.multi_face_edges
    if bool(cfg.get("include_boundary_edges", False)) and obj.boundary_edges > 0:
        flagged["boundary_edges"] = obj.boundary_edges
    if not flagged:
        return []
    return [
        make_finding(
            rule_id="geometry.non_manifold_edges",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary="Detected non-manifold edge conditions.",
            observed=flagged,
            expected={"wire_edges": 0, "multi_face_edges": 0},
            unit="edges",
            hint="Inspect internal faces, stray wire edges, or T-junctions.",
            required=bool(cfg.get("required", False)),
            extra_evidence=_elem_evidence(obj, "non_manifold_edges", "edge_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "geometry.inverted_normals",
    scope="object",
    formats=("blend", "fbx", "usd"),
    default_enabled=False,
    default_severity="error",
    plugin_source="builtin",
)
def rule_inverted_normals(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if obj.inconsistent_winding_edges <= 0 and obj.inverted_closed_shells <= 0:
        return []
    return [
        make_finding(
            rule_id="geometry.inverted_normals",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=(
                f"Detected inverted or inconsistent face normals "
                f"(inconsistent_edges={obj.inconsistent_winding_edges}, "
                f"inverted_closed_shells={obj.inverted_closed_shells})."
            ),
            observed={
                "inconsistent_winding_edges": obj.inconsistent_winding_edges,
                "inverted_closed_shells": obj.inverted_closed_shells,
            },
            expected={"inconsistent_winding_edges": 0, "inverted_closed_shells": 0},
            hint="Recalculate face normals outside (Edit Mode > Shift+N).",
            required=bool(cfg.get("required", False)),
            fix_available=True,
            fix_risk="R2",
            fix_action="recalculate_normals",
            extra_evidence=_elem_evidence(obj, "inconsistent_edges", "edge_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "modifiers.unapplied_modifiers",
    scope="object",
    formats=("blend",),
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_unapplied_modifiers(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    allowed = {str(t).upper() for t in (cfg.get("allowed_modifier_types") or [])}
    ignore_disabled = bool(cfg.get("ignore_disabled", False))
    flagged = [
        {"name": m.name, "type": m.type.upper()}
        for m in obj.modifiers
        if m.type.upper() not in allowed and not (ignore_disabled and not m.show_viewport and not m.show_render)
    ]
    if not flagged:
        return []
    return [
        make_finding(
            rule_id="modifiers.unapplied_modifiers",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"Object has {len(flagged)} unapplied modifier(s): {[m['type'] for m in flagged]}.",
            observed=flagged,
            expected={"unapplied_modifiers": 0, "allowed_types": sorted(allowed)},
            unit="modifiers",
            hint="Apply constructive modifiers before final export or whitelist safe modifier types in policy.",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule("transform.unapplied_scale", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_unapplied_scale(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    expected = [float(v) for v in cfg.get("expected_scale", [1.0, 1.0, 1.0])]
    tol = float(cfg.get("tolerance", 1e-4))
    raw_scale = [float(v) for v in obj.scale]
    has_non_finite = any(not math.isfinite(s) for s in raw_scale)
    scale = [round(s, 6) if math.isfinite(s) else None for s in raw_scale]
    if has_non_finite or any(abs(s - e) > tol for s, e in zip(raw_scale, expected, strict=False)):
        all_pos = (not has_non_finite) and all(s > 0.0 for s in raw_scale)
        return [
            make_finding(
                rule_id="transform.unapplied_scale",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Object has unapplied scale {scale} (expected {expected}).",
                observed=scale,
                expected=expected,
                hint="Apply object scale (Ctrl+A > Scale) before exporting.",
                required=bool(cfg.get("required", False)),
                fix_available=all_pos,
                fix_risk="R2" if all_pos else "R3",
                fix_action="apply_scale" if all_pos else "",
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule("transform.negative_scale", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_negative_scale(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    raw_scale = [float(v) for v in obj.scale]
    scale = [round(s, 6) if math.isfinite(s) else None for s in raw_scale]
    if any(math.isfinite(s) and s < 0.0 for s in raw_scale) or obj.negative_world_determinant:
        return [
            make_finding(
                rule_id="transform.negative_scale",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Object has negative scale ({scale}) which inverts face normals on export.",
                observed={"scale": scale, "negative_world_determinant": obj.negative_world_determinant},
                expected={"all_axes_positive": True},
                hint="Apply scale and recalculate outside normals (Shift+N) in Edit Mode.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "transform.unapplied_rotation",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_unapplied_rotation(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    tol_deg = float(cfg.get("tolerance_deg", 0.05))
    raw_rot = [float(v) for v in (obj.rotation or [0.0, 0.0, 0.0])]
    has_non_finite = any(not math.isfinite(a) for a in raw_rot)
    rot = [round(a, 4) if math.isfinite(a) else None for a in raw_rot]
    norm = [(((a + 180.0) % 360.0) - 180.0) for a in raw_rot if math.isfinite(a)]
    if has_non_finite or any(abs(a) > tol_deg for a in norm):
        return [
            make_finding(
                rule_id="transform.unapplied_rotation",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Object has unapplied rotation {rot} deg (expected [0, 0, 0]).",
                observed=rot,
                expected=[0.0, 0.0, 0.0],
                unit="deg",
                hint="Apply object rotation (Ctrl+A > Rotation) so export forward/up axes stay deterministic.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule("uv.active_layer", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_uv_active_layer(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if len(obj.uv_layers) == 0:
        return [
            make_finding(
                rule_id="uv.active_layer",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary="Mesh has no UV map layer.",
                observed=0,
                expected={"min_uv_layers": 1},
                unit="layers",
                hint="Create and unwrap at least one UV map before export.",
                required=bool(cfg.get("required", False)),
            )
        ]
    if obj.active_uv_layer is None:
        return [
            make_finding(
                rule_id="uv.active_layer",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary="Mesh has UV layers but no active UV layer selected.",
                observed=obj.uv_layers,
                expected="active UV layer set",
                hint="Mark the primary UV layer as active in Mesh Data Properties.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule("uv.out_of_bounds", scope="object", default_enabled=True, default_severity="warning", plugin_source="builtin")
def rule_uv_out_of_bounds(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if cfg.get("allow_udims", False) or len(obj.uv_layers) == 0:
        return []
    if obj.uv_out_of_bounds_loops <= 0 and obj.uv_non_finite_loops <= 0:
        return []
    rng = cfg.get("allowed_range", [0.0, 1.0])
    return [
        make_finding(
            rule_id="uv.out_of_bounds",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary="UV coordinates fall outside permitted [0, 1] range or are non-finite.",
            observed={
                "out_of_bounds_loops": obj.uv_out_of_bounds_loops,
                "non_finite_loops": obj.uv_non_finite_loops,
            },
            expected={"range": [float(rng[0]), float(rng[1])]},
            unit="uv_loops",
            hint="Pack UV islands inside 0..1 space or enable allow_udims in profile.",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule("uv.zero_area_faces", scope="object", default_enabled=True, default_severity="warning", plugin_source="builtin")
def rule_uv_zero_area_faces(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if len(obj.uv_layers) == 0 or obj.uv_zero_area_faces <= 0:
        return []
    return [
        make_finding(
            rule_id="uv.zero_area_faces",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"Detected {obj.uv_zero_area_faces} face(s) with zero or collapsed UV area.",
            observed=obj.uv_zero_area_faces,
            expected={"max": 0, "area_epsilon": float(cfg.get("area_epsilon", 1e-8))},
            unit="faces",
            hint="Re-unwrap collapsed UV islands so lightmaps and normal maps bake cleanly.",
            required=bool(cfg.get("required", False)),
            extra_evidence=_elem_evidence(obj, "uv_zero_faces", "face_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule("uv.overlap", scope="object", default_enabled=False, default_severity="warning", plugin_source="builtin")
def rule_uv_overlap(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    res = obj.uv_overlap
    if not res:
        return []
    if res.get("skipped"):
        return [
            make_finding(
                rule_id="uv.overlap",
                severity="info",
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"UV overlap check skipped: {res.get('reason', '')}.",
                observed=res.get("total_uv_faces", 0),
                expected={"max_faces_limit": int(cfg.get("max_faces_limit", 20000))},
                status="not_checked",
                required=bool(cfg.get("required", False)),
            )
        ]
    max_ratio = float(cfg.get("max_overlap_ratio", 0.02))
    if float(res.get("overlap_ratio", 0.0)) > max_ratio and int(res.get("overlapping_faces", 0)) > 0:
        return [
            make_finding(
                rule_id="uv.overlap",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=(
                    f"Detected {res['overlapping_faces']} overlapping UV face(s) "
                    f"({res['overlap_ratio'] * 100:.1f}%, limit {max_ratio * 100:.1f}%)."
                ),
                observed=res,
                expected={"max_overlap_ratio": max_ratio},
                unit="faces",
                hint="Repack UV islands without overlaps (UV > Pack Islands).",
                required=bool(cfg.get("required", False)),
                extra_evidence=_elem_evidence(obj, "uv_overlap_faces", "face_indices"),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "uv.texel_density",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_uv_texel_density(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    td = obj.texel_density
    if not td:
        return []
    mean_cm = float(td.get("mean_px_per_cm", 0.0))
    var_ratio = float(td.get("variance_ratio", 1.0))

    min_td = cfg.get("min_px_per_cm")
    max_td = cfg.get("max_px_per_cm")
    max_var = cfg.get("max_variance_ratio")

    violations: list[str] = []
    if min_td is not None and mean_cm < float(min_td):
        violations.append(f"mean {mean_cm:.2f} px/cm < min {float(min_td):.2f} px/cm")
    if max_td is not None and mean_cm > float(max_td):
        violations.append(f"mean {mean_cm:.2f} px/cm > max {float(max_td):.2f} px/cm")
    if max_var is not None and var_ratio > float(max_var):
        violations.append(f"p90/p10 variance {var_ratio:.2f}x > max {float(max_var):.2f}x")

    if violations:
        return [
            make_finding(
                rule_id="uv.texel_density",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Texel density out of budget ({'; '.join(violations)}).",
                observed=td,
                expected={
                    "min_px_per_cm": min_td,
                    "max_px_per_cm": max_td,
                    "max_variance_ratio": max_var,
                },
                unit="px/cm",
                hint="Normalize UV island scale to target Texel Density (e.g. UV > Average Islands Scale + Pack).",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "uv.packing_efficiency",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_uv_packing_efficiency(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if len(obj.uv_layers) == 0 or obj.faces == 0:
        return []
    min_cov = float(cfg.get("min_coverage", 0.35))
    uv_area = float(obj.uv_total_area)
    if (not math.isfinite(uv_area)) or uv_area < min_cov:
        cov_display = f"{uv_area * 100:.1f}%" if math.isfinite(uv_area) else "NaN"
        return [
            make_finding(
                rule_id="uv.packing_efficiency",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"UV tile coverage is only {cov_display} (min {min_cov * 100:.1f}%).",
                observed={"uv_coverage": uv_area if math.isfinite(uv_area) else None},
                expected={"min_coverage": min_cov},
                unit="ratio",
                hint="Repack UV islands tightly to reclaim wasted texture memory.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "uv.distortion",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_uv_distortion(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    dist = obj.uv_distortion
    if not dist:
        return []
    max_stretch = float(cfg.get("max_stretch_ratio", 3.0))
    max_face_ratio = float(cfg.get("max_stretched_face_ratio", 0.05))
    max_p95 = cfg.get("max_p95_stretch")

    stretched_faces = int(dist.get("stretched_faces", 0))
    stretched_ratio = float(dist.get("stretched_ratio", 0.0))
    p95_stretch = float(dist.get("p95_stretch", 1.0))

    reasons: list[str] = []
    if stretched_faces > 0 and stretched_ratio > max_face_ratio:
        reasons.append(
            f"{stretched_faces} face(s) ({stretched_ratio * 100:.1f}%) exceed {max_stretch:.1f}x UV area stretch"
        )
    if max_p95 is not None and p95_stretch > float(max_p95):
        reasons.append(f"p95 stretch {p95_stretch:.2f}x > {float(max_p95):.2f}x")

    if reasons:
        return [
            make_finding(
                rule_id="uv.distortion",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Excessive UV stretch/distortion detected ({'; '.join(reasons)}).",
                observed=dist,
                expected={
                    "max_stretch_ratio": max_stretch,
                    "max_stretched_face_ratio": max_face_ratio,
                    "max_p95_stretch": max_p95,
                },
                unit="faces",
                hint="Add UV seams and re-unwrap stretched shells (check UV Display Stretch overlay in Blender).",
                required=bool(cfg.get("required", False)),
                extra_evidence=_elem_evidence(obj, "uv_stretched_faces", "face_indices"),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "uv.island_fragmentation",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_uv_island_fragmentation(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if obj.uv_island_count is None or obj.faces == 0:
        return []
    max_islands = int(cfg.get("max_islands", 64))
    min_faces_per_island = float(cfg.get("min_faces_per_island", 4.0))
    min_faces_for_ratio = int(cfg.get("min_faces_for_ratio", 32))
    faces_per_island = obj.faces / max(1, obj.uv_island_count)

    too_many = obj.uv_island_count > max_islands
    too_shattered = obj.faces >= min_faces_for_ratio and faces_per_island < min_faces_per_island
    if too_many or too_shattered:
        return [
            make_finding(
                rule_id="uv.island_fragmentation",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=(
                    f"Excessive UV island fragmentation: {obj.uv_island_count} island(s) across {obj.faces} faces "
                    f"({faces_per_island:.1f} faces/island)."
                ),
                observed={
                    "uv_island_count": obj.uv_island_count,
                    "faces": obj.faces,
                    "faces_per_island": round(faces_per_island, 2),
                },
                expected={"max_islands": max_islands, "min_faces_per_island": min_faces_per_island},
                unit="islands",
                hint="Re-unwrap with logical seams rather than fragmented per-triangle auto-unwrap (common in AI 3D exports).",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule("uv.lightmap_channel", scope="object", default_enabled=False, default_severity="warning", plugin_source="builtin")
def rule_uv_lightmap_channel(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    ch_idx = int(cfg.get("channel_index", 1))
    if len(obj.uv_layers) <= ch_idx:
        return [
            make_finding(
                rule_id="uv.lightmap_channel",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Missing Lightmap UV channel at index {ch_idx} (found {len(obj.uv_layers)} UV layer(s)).",
                observed=obj.uv_layers,
                expected={"min_uv_layers": ch_idx + 1, "channel_index": ch_idx},
                unit="layers",
                hint=f"Create a second non-overlapping UV map (index {ch_idx}, e.g. 'LightmapUV') packed inside [0, 1].",
                required=bool(cfg.get("required", False)),
            )
        ]

    lm = obj.lightmap_uv or {}
    issues: dict[str, Any] = {}
    if bool(cfg.get("require_in_bounds", True)) and int(lm.get("out_of_bounds_loops", 0)) > 0:
        issues["out_of_bounds_loops"] = int(lm["out_of_bounds_loops"])
    if int(lm.get("zero_area_faces", 0)) > 0:
        issues["zero_area_faces"] = int(lm["zero_area_faces"])
    max_ov = float(cfg.get("max_overlap_ratio", 0.0))
    if float(lm.get("overlap_ratio", 0.0)) > max_ov and int(lm.get("overlapping_faces", 0)) > 0:
        issues["overlapping_faces"] = int(lm["overlapping_faces"])
        issues["overlap_ratio"] = float(lm["overlap_ratio"])

    if issues:
        ch_name = lm.get("channel") or obj.uv_layers[ch_idx]
        return [
            make_finding(
                rule_id="uv.lightmap_channel",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Lightmap UV channel '{ch_name}' (index {ch_idx}) has integrity defects: {issues}.",
                observed={"channel": ch_name, **issues},
                expected={"out_of_bounds_loops": 0, "zero_area_faces": 0, "max_overlap_ratio": max_ov},
                hint=f"Repack Lightmap UV '{ch_name}' cleanly inside [0, 1] with padding and zero overlapping faces.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "material.empty_slots",
    scope="object",
    formats=("blend", "fbx", "usd"),
    default_enabled=True,
    default_severity="error",
    plugin_source="builtin",
)
def rule_material_empty_slots(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if not obj.empty_material_slot_indices:
        return []
    return [
        make_finding(
            rule_id="material.empty_slots",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"Object has {len(obj.empty_material_slot_indices)} empty material slot(s) at index {obj.empty_material_slot_indices}.",
            observed=obj.empty_material_slot_indices,
            expected={"empty_slots": 0},
            unit="slots",
            hint="Assign a valid material or remove unused empty material slots.",
            required=bool(cfg.get("required", False)),
            fix_available=True,
            fix_risk="R2",
            fix_action="remove_empty_material_slots",
        )
    ]


@DEFAULT_RULE_REGISTRY.rule("material.unassigned_faces", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_material_unassigned_faces(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if obj.faces == 0 or obj.unassigned_faces <= 0:
        return []
    if bool(cfg.get("exclude_collision_proxies", True)) and re.match(r"^(UCX|UBX|USP|UCP)_", obj.name):
        return []
    return [
        make_finding(
            rule_id="material.unassigned_faces",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"{obj.unassigned_faces} face(s) have no valid material assigned.",
            observed=obj.unassigned_faces,
            expected={"max_unassigned_faces": 0},
            unit="faces",
            hint="Assign a valid material to all renderable faces.",
            required=bool(cfg.get("required", False)),
            extra_evidence=_elem_evidence(obj, "unassigned_faces", "face_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "material.max_slots",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_material_max_slots(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if bool(cfg.get("exclude_collision_proxies", True)) and re.match(r"^(UCX|UBX|USP|UCP)_", obj.name):
        return []
    max_slots = int(cfg.get("max_slots", 4))
    unique_only = bool(cfg.get("count_unique_materials", False))
    if unique_only:
        slot_count = len({m for m in obj.material_slots if m is not None})
    else:
        slot_count = len(obj.material_slots)
    if slot_count > max_slots:
        return [
            make_finding(
                rule_id="material.max_slots",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Object uses {slot_count} material slot(s), exceeding draw-call budget ({max_slots}).",
                observed={"material_slot_count": slot_count, "material_slots": obj.material_slots},
                expected={"max_slots": max_slots},
                unit="slots",
                hint="Consolidate materials using texture atlases/trim sheets to reduce GPU draw calls and Nanite shading bins.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "material.naming_regex",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_material_naming_regex(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    pattern = cfg.get("pattern")
    forbid_defaults = bool(cfg.get("forbid_default_names", True))
    default_re = compile_regex(r"^Material(\.\d+)?$", re.IGNORECASE)
    compiled = compile_regex(str(pattern)) if pattern else None

    findings: list[dict[str, Any]] = []
    seen_mats: set[str] = set()
    for mat_name in obj.material_slots:
        if not mat_name or mat_name in seen_mats:
            continue
        seen_mats.add(mat_name)
        if forbid_defaults and default_re.search(mat_name):
            findings.append(
                make_finding(
                    rule_id="material.naming_regex",
                    severity=cfg.get("severity", "warning"),
                    asset=scene.asset_name,
                    object_path=obj.object_path,
                    summary=f"Material '{mat_name}' uses an unrenamed default placeholder name.",
                    observed=mat_name,
                    expected={"forbid_default_names": True, "pattern": pattern},
                    hint=f"Rename default material '{mat_name}' to a descriptive studio material name.",
                    required=bool(cfg.get("required", False)),
                )
            )
            continue
        if compiled is not None and not compiled.search(mat_name):
            findings.append(
                make_finding(
                    rule_id="material.naming_regex",
                    severity=cfg.get("severity", "warning"),
                    asset=scene.asset_name,
                    object_path=obj.object_path,
                    summary=f"Material '{mat_name}' does not match required naming pattern '{pattern}'.",
                    observed=mat_name,
                    expected={"pattern": pattern},
                    hint=f"Rename material '{mat_name}' to match pattern {pattern}.",
                    required=bool(cfg.get("required", False)),
                )
            )
    return findings


@DEFAULT_RULE_REGISTRY.rule("texture.missing_files", scope="object", default_enabled=True, default_severity="error", plugin_source="builtin")
def rule_texture_missing(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for tex in obj.textures:
        if not tex.packed and not tex.exists:
            if tex.is_udim and tex.missing_tiles:
                summary = f"Missing UDIM tile file(s) {tex.missing_tiles} for image '{tex.name}': '{tex.filepath}'."
                obs: dict[str, Any] = {"image": tex.name, "filepath": tex.filepath, "missing_tiles": tex.missing_tiles}
            else:
                summary = f"Missing external texture file for image '{tex.name}': '{tex.filepath}'."
                obs = {"image": tex.name, "filepath": tex.filepath, "resolved": tex.resolved_path}
            findings.append(
                make_finding(
                    rule_id="texture.missing_files",
                    severity=cfg.get("severity", "error"),
                    asset=scene.asset_name,
                    object_path=obj.object_path,
                    summary=summary,
                    observed=obs,
                    expected={"exists_or_packed": True},
                    hint="Fix broken texture path (File > External Data > Find Missing Files) or pack textures.",
                    required=bool(cfg.get("required", False)),
                )
            )
    return findings


@DEFAULT_RULE_REGISTRY.rule("texture.max_dimension", scope="object", default_enabled=True, default_severity="warning", plugin_source="builtin")
def rule_texture_max_dimension(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    max_dim = int(cfg.get("max_dimension", 2048))
    findings: list[dict[str, Any]] = []
    for tex in obj.textures:
        if max(tex.width, tex.height) > max_dim:
            findings.append(
                make_finding(
                    rule_id="texture.max_dimension",
                    severity=cfg.get("severity", "warning"),
                    asset=scene.asset_name,
                    object_path=obj.object_path,
                    summary=f"Texture '{tex.name}' resolution {tex.width}x{tex.height} exceeds max dimension {max_dim}px.",
                    observed={"image": tex.name, "width": tex.width, "height": tex.height},
                    expected={"max_dimension": max_dim},
                    unit="px",
                    hint=f"Resize texture '{tex.name}' to <= {max_dim}x{max_dim}.",
                    required=bool(cfg.get("required", False)),
                )
            )
    return findings


@DEFAULT_RULE_REGISTRY.rule(
    "texture.power_of_two",
    scope="object",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_texture_power_of_two(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    allow_non_square = bool(cfg.get("allow_non_square", True))
    max_aspect = float(cfg.get("max_aspect_ratio", 4.0))
    findings: list[dict[str, Any]] = []
    for tex in obj.textures:
        w, h = int(tex.width), int(tex.height)
        if w <= 0 or h <= 0:
            continue
        is_po2 = (w & (w - 1)) == 0 and (h & (h - 1)) == 0
        aspect = max(w, h) / max(1, min(w, h))
        bad_square = (not allow_non_square) and (w != h)
        bad_aspect = allow_non_square and (aspect > max_aspect)
        if (not is_po2) or bad_square or bad_aspect:
            reasons: list[str] = []
            if not is_po2:
                reasons.append("not power-of-two")
            if bad_square:
                reasons.append("non-square")
            if bad_aspect:
                reasons.append(f"aspect ratio {aspect:.1f}:1 > {max_aspect:.1f}:1")
            findings.append(
                make_finding(
                    rule_id="texture.power_of_two",
                    severity=cfg.get("severity", "warning"),
                    asset=scene.asset_name,
                    object_path=obj.object_path,
                    summary=f"Texture '{tex.name}' ({w}x{h}) violates GPU alignment ({', '.join(reasons)}).",
                    observed={"image": tex.name, "width": w, "height": h, "is_power_of_two": is_po2},
                    expected={"power_of_two": True, "allow_non_square": allow_non_square, "max_aspect_ratio": max_aspect},
                    unit="px",
                    hint=f"Resize '{tex.name}' to power-of-two dimensions (e.g. 512, 1024, 2048) for GPU mipmapping and BCn/ASTC compression.",
                    required=bool(cfg.get("required", False)),
                )
            )
    return findings


@DEFAULT_RULE_REGISTRY.rule(
    "texture.color_space_role",
    scope="object",
    formats=("blend", "fbx", "usd"),
    default_enabled=True,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_texture_colorspace(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    role_rules = cfg.get("rules", []) or []
    findings: list[dict[str, Any]] = []
    for tex in obj.textures:
        candidates: list[str] = []
        if tex.filepath:
            clean_fp = tex.filepath.replace("\\", "/")
            if clean_fp.startswith("//"):
                clean_fp = clean_fp[2:]
            stem = PurePosixPath(clean_fp).stem
            if stem:
                candidates.append(stem)
        img_stem = PurePosixPath(tex.name).stem
        if img_stem and img_stem not in candidates:
            candidates.append(img_stem)

        for r in role_rules:
            pat = r.get("suffix_pattern")
            exp_cs = str(r.get("expected_colorspace", ""))
            if not pat or not exp_cs:
                continue
            if any(compile_regex(pat, re.IGNORECASE).search(cand) for cand in candidates):
                if tex.colorspace.lower() != exp_cs.lower():
                    findings.append(
                        make_finding(
                            rule_id="texture.color_space_role",
                            severity=cfg.get("severity", "warning"),
                            asset=scene.asset_name,
                            object_path=obj.object_path,
                            summary=(
                                f"Texture '{tex.name}' uses color space '{tex.colorspace}' "
                                f"but matches role pattern '{pat}' expecting '{exp_cs}'."
                            ),
                            observed={"image": tex.name, "colorspace": tex.colorspace},
                            expected={"colorspace": exp_cs, "suffix_pattern": pat},
                            hint=f"Change Image Texture color space for '{tex.name}' to '{exp_cs}'.",
                            required=bool(cfg.get("required", False)),
                            fix_available=True,
                            fix_risk="R2",
                            fix_action="fix_texture_colorspace",
                        )
                    )
                break
    return findings


@DEFAULT_RULE_REGISTRY.rule(
    "texture.albedo_lighting_pollution",
    scope="object",
    formats=("blend", "fbx", "usd"),
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_texture_albedo_lighting_pollution(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    max_dark = float(cfg.get("max_dark_pixel_ratio", 0.15))
    max_bright = float(cfg.get("max_bright_pixel_ratio", 0.12))
    max_dr = float(cfg.get("max_dynamic_range", 0.90))
    findings: list[dict[str, Any]] = []

    for tex in obj.textures:
        st = tex.albedo_stats
        if not st:
            continue
        dark_r = float(st.get("dark_pixel_ratio", 0.0))
        bright_r = float(st.get("bright_pixel_ratio", 0.0))
        dr = float(st.get("dynamic_range", 0.0))

        reasons: list[str] = []
        if dark_r > max_dark:
            reasons.append(f"crushed dark pixels {dark_r * 100:.1f}% > {max_dark * 100:.1f}%")
        if bright_r > max_bright:
            reasons.append(f"blown bright highlights {bright_r * 100:.1f}% > {max_bright * 100:.1f}%")
        if dr > max_dr and (dark_r > 0.04 or bright_r > 0.04):
            reasons.append(f"extreme albedo luminance range {dr:.2f} > {max_dr:.2f}")

        if reasons:
            findings.append(
                make_finding(
                    rule_id="texture.albedo_lighting_pollution",
                    severity=cfg.get("severity", "warning"),
                    asset=scene.asset_name,
                    object_path=obj.object_path,
                    summary=(
                        f"Albedo texture '{tex.name}' shows suspected baked lighting/shadow pollution "
                        f"({'; '.join(reasons)})."
                    ),
                    observed={"image": tex.name, **st},
                    expected={
                        "max_dark_pixel_ratio": max_dark,
                        "max_bright_pixel_ratio": max_bright,
                        "max_dynamic_range": max_dr,
                    },
                    hint="Delight the BaseColor map (remove baked shadows/specular highlights) before engine PBR lighting.",
                    required=bool(cfg.get("required", False)),
                )
            )
    return findings


# ---------------------------------------------------------------------------
# Skeletal Mesh & Rigging QA rules
# ---------------------------------------------------------------------------


@DEFAULT_RULE_REGISTRY.rule(
    "rig.max_bone_influences",
    scope="object",
    object_types=("MESH",),
    default_enabled=False,
    default_severity="error",
    plugin_source="builtin",
)
def rule_rig_max_bone_influences(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    sw = obj.skin_weights
    if not obj.has_armature_binding or not sw:
        return []
    limit = int(cfg.get("max_influences", 4))
    max_obs = int(sw.get("max_influences", 0))
    if max_obs <= limit:
        return []

    if limit == 4:
        over_cnt = int(sw.get("over_4_verts", 0))
        defect_key = "over_4_verts"
        if over_cnt <= 0:
            return []
    elif limit == 8:
        over_cnt = int(sw.get("over_8_verts", 0))
        defect_key = "over_8_verts"
        if over_cnt <= 0:
            return []
    elif limit < 4:
        over_cnt = max(1, int(sw.get("over_4_verts", 0)))
        defect_key = "over_4_verts"
    else:
        over_cnt = max(1, int(sw.get("over_8_verts", 0)))
        defect_key = "over_8_verts"

    return [
        make_finding(
            rule_id="rig.max_bone_influences",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=(
                f"{over_cnt} vertex/vertices exceed max {limit} bone influence(s) per vertex "
                f"(observed max={max_obs})."
            ),
            observed={"over_limit_vertices": over_cnt, "max_influences": max_obs},
            expected={"max_influences": limit},
            unit="vertices",
            hint=f"Limit bone weights per vertex to {limit} (Weight Paint > Weights > Limit Total) and normalize.",
            required=bool(cfg.get("required", False)),
            fix_available=True,
            fix_risk="R2",
            fix_action="limit_bone_influences",
            extra_evidence=_elem_evidence(obj, defect_key, "vertex_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "rig.unweighted_vertices",
    scope="object",
    object_types=("MESH",),
    default_enabled=False,
    default_severity="error",
    plugin_source="builtin",
)
def rule_rig_unweighted_vertices(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    sw = obj.skin_weights
    if not obj.has_armature_binding or not sw:
        return []
    unweighted = int(sw.get("unweighted_verts", 0))
    if unweighted <= 0:
        return []
    return [
        make_finding(
            rule_id="rig.unweighted_vertices",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"Detected {unweighted} skinned-mesh vertex/vertices with zero bone weight (will snap to origin in engine).",
            observed=unweighted,
            expected={"unweighted_vertices": 0},
            unit="vertices",
            hint="Assign valid bone weights to all vertices of the skinned mesh.",
            required=bool(cfg.get("required", False)),
            extra_evidence=_elem_evidence(obj, "unweighted_verts", "vertex_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "rig.unnormalized_weights",
    scope="object",
    object_types=("MESH",),
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_rig_unnormalized_weights(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    sw = obj.skin_weights
    if not obj.has_armature_binding or not sw:
        return []
    unnorm = int(sw.get("unnormalized_verts", 0))
    if unnorm <= 0:
        return []
    return [
        make_finding(
            rule_id="rig.unnormalized_weights",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"Detected {unnorm} vertex/vertices whose bone weights do not sum to 1.0.",
            observed=unnorm,
            expected={"unnormalized_vertices": 0},
            unit="vertices",
            hint="Run Weight Paint > Weights > Normalize All before exporting skeletal mesh.",
            required=bool(cfg.get("required", False)),
            fix_available=True,
            fix_risk="R2",
            fix_action="normalize_skin_weights",
            extra_evidence=_elem_evidence(obj, "unnormalized_verts", "vertex_indices"),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "rig.armature_integrity",
    scope="object",
    formats=("blend", "fbx", "usd"),
    object_types=("ARMATURE",),
    default_enabled=False,
    default_severity="error",
    plugin_source="builtin",
)
def rule_rig_armature_integrity(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    arm = obj.extras.get("armature")
    if not isinstance(arm, dict):
        return []
    findings: list[dict[str, Any]] = []
    sev = cfg.get("severity", "error")
    req = bool(cfg.get("required", False))

    zero_bones = list(arm.get("zero_length_bones") or [])
    if zero_bones:
        findings.append(
            make_finding(
                rule_id="rig.armature_integrity",
                severity=sev,
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Armature '{obj.name}' has {len(zero_bones)} zero-length bone(s): {zero_bones[:10]}.",
                observed={"zero_length_bones": zero_bones},
                expected={"zero_length_bones": 0},
                hint="Remove or resize degenerate zero-length bones before exporting to engine.",
                required=req,
            )
        )

    max_bones = cfg.get("max_bones")
    bone_count = int(arm.get("bone_count", 0))
    if max_bones is not None and bone_count > int(max_bones):
        findings.append(
            make_finding(
                rule_id="rig.armature_integrity",
                severity=sev,
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Armature '{obj.name}' bone count ({bone_count}) exceeds budget ({int(max_bones)}).",
                observed={"bone_count": bone_count},
                expected={"max_bones": int(max_bones)},
                unit="bones",
                hint="Strip non-deform control bones or reduce skeleton complexity for target engine.",
                required=req,
            )
        )

    roots = list(arm.get("root_bones") or [])
    if bool(cfg.get("require_single_root", False)) and len(roots) != 1:
        findings.append(
            make_finding(
                rule_id="rig.armature_integrity",
                severity=sev,
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Armature '{obj.name}' has {len(roots)} root bone(s) ({roots}), expected exactly 1 root.",
                observed={"root_bones": roots},
                expected={"root_bone_count": 1},
                hint="Parent all top-level bones under a single 'root' bone for Unreal/Unity skeletal import.",
                required=req,
            )
        )

    bone_regex = cfg.get("bone_name_regex")
    if bone_regex:
        pat = compile_regex(str(bone_regex))
        bad_bones = [bn for bn in (arm.get("bone_names") or []) if not pat.search(str(bn))]
        if bad_bones:
            findings.append(
                make_finding(
                    rule_id="rig.armature_integrity",
                    severity=sev,
                    asset=scene.asset_name,
                    object_path=obj.object_path,
                    summary=f"Armature '{obj.name}' has {len(bad_bones)} bone(s) failing naming pattern '{bone_regex}': {bad_bones[:10]}.",
                    observed={"invalid_bones": bad_bones[:25]},
                    expected={"bone_name_regex": bone_regex},
                    hint="Rename bones to comply with studio/engine skeleton naming convention.",
                    required=req,
                )
            )

    return findings


# ---------------------------------------------------------------------------
# Blendshapes (Shape Keys / Morph Targets) & Animation Clip QA rules
# ---------------------------------------------------------------------------

_DESTRUCTIVE_MODIFIERS_FOR_SHAPEKEYS = {
    "SUBSURF",
    "MIRROR",
    "DECIMATE",
    "REMESH",
    "BOOLEAN",
    "BEVEL",
    "SOLIDIFY",
    "TRIANGULATE",
    "WELD",
    "SKIN",
    "ARRAY",
}


@DEFAULT_RULE_REGISTRY.rule(
    "blendshape.max_count",
    scope="object",
    object_types=("MESH",),
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_blendshape_max_count(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if not obj.shape_keys:
        return []
    max_keys = int(cfg.get("max_shape_keys", 64))
    cnt = len(obj.shape_keys)
    if cnt > max_keys:
        return [
            make_finding(
                rule_id="blendshape.max_count",
                severity=cfg.get("severity", "warning"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Mesh carries {cnt} blendshapes/shape keys, exceeding budget ({max_keys}).",
                observed={"shape_key_count": cnt, "sample_names": [sk.get("name") for sk in obj.shape_keys[:15]]},
                expected={"max_shape_keys": max_keys},
                unit="shape_keys",
                hint="Cull unused or negligible blendshapes to stay within target mobile/WebGPU/engine morph limits.",
                required=bool(cfg.get("required", False)),
            )
        ]
    return []


@DEFAULT_RULE_REGISTRY.rule(
    "blendshape.naming_regex",
    scope="object",
    object_types=("MESH",),
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_blendshape_naming_regex(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if not obj.shape_keys:
        return []
    sev = cfg.get("severity", "warning")
    req = bool(cfg.get("required", False))
    pattern = cfg.get("pattern")
    forbid_empty = bool(cfg.get("forbid_empty_targets", True))

    findings: list[dict[str, Any]] = []
    seen_lower: set[str] = set()
    dup_names: list[str] = []
    bad_names: list[str] = []
    empty_names: list[str] = []

    compiled = compile_regex(str(pattern)) if pattern else None
    for sk in obj.shape_keys:
        nm = str(sk.get("name", ""))
        low = nm.lower()
        if low in seen_lower:
            dup_names.append(nm)
        else:
            seen_lower.add(low)
        if compiled is not None and not compiled.search(nm):
            bad_names.append(nm)
        if forbid_empty and bool(sk.get("is_empty", False)):
            empty_names.append(nm)

    if bad_names:
        findings.append(
            make_finding(
                rule_id="blendshape.naming_regex",
                severity=sev,
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"{len(bad_names)} shape key(s) do not match naming pattern '{pattern}': {bad_names[:10]}.",
                observed={"invalid_shape_keys": bad_names[:25]},
                expected={"pattern": pattern},
                hint="Rename blendshapes to match studio or ARKit 52 naming conventions.",
                required=req,
            )
        )
    if dup_names:
        findings.append(
            make_finding(
                rule_id="blendshape.naming_regex",
                severity=sev,
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Duplicate case-insensitive shape key names detected: {dup_names[:10]}.",
                observed={"duplicate_shape_keys": dup_names[:25]},
                expected={"unique_shape_key_names": True},
                hint="Ensure every blendshape target has a unique case-insensitive name.",
                required=req,
            )
        )
    if empty_names:
        findings.append(
            make_finding(
                rule_id="blendshape.naming_regex",
                severity=sev,
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Detected {len(empty_names)} empty/no-op shape key(s) with zero vertex delta: {empty_names[:10]}.",
                observed={"empty_shape_keys": empty_names[:25]},
                expected={"empty_shape_keys": 0},
                hint="Remove zero-delta no-op shape keys to save vertex buffer memory.",
                required=req,
            )
        )
    return findings


@DEFAULT_RULE_REGISTRY.rule(
    "blendshape.modifier_conflict",
    scope="object",
    formats=("blend",),
    object_types=("MESH",),
    default_enabled=False,
    default_severity="error",
    plugin_source="builtin",
)
def rule_blendshape_modifier_conflict(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if not obj.shape_keys or not obj.modifiers:
        return []
    blocked = {
        str(m).upper()
        for m in (cfg.get("forbidden_modifier_types") or _DESTRUCTIVE_MODIFIERS_FOR_SHAPEKEYS)
    }
    conflicts = [
        {"name": m.name, "type": m.type.upper()}
        for m in obj.modifiers
        if m.type.upper() in blocked and (m.show_viewport or m.show_render)
    ]
    if not conflicts:
        return []
    return [
        make_finding(
            rule_id="blendshape.modifier_conflict",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=(
                f"Mesh with {len(obj.shape_keys)} shape key(s) has topology-changing modifier(s) "
                f"{[c['type'] for c in conflicts]} that drop or corrupt morph targets on FBX/glTF export."
            ),
            observed={"shape_key_count": len(obj.shape_keys), "conflicting_modifiers": conflicts},
            expected={"topology_changing_modifiers_with_shape_keys": 0},
            hint="Bake/apply constructive modifiers before authoring shape keys (keep only Armature/DataTransfer modifiers).",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "animation.clip_hygiene",
    scope="scene",
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_animation_clip_hygiene(scene: SceneIR, cfg: dict[str, Any], _policy: dict[str, Any]) -> list[dict[str, Any]]:
    if not scene.animations:
        return []
    sev = cfg.get("severity", "warning")
    req = bool(cfg.get("required", False))
    max_dur = cfg.get("max_duration_sec")
    name_pat = cfg.get("name_pattern")
    compiled = compile_regex(str(name_pat)) if name_pat else None
    check_morph_bounds = bool(cfg.get("check_morph_weight_bounds", True))

    findings: list[dict[str, Any]] = []
    for clip in scene.animations:
        cname = str(clip.get("name", "UnnamedClip"))
        kf = int(clip.get("keyframe_count", 0))
        dur = float(clip.get("duration_sec", 0.0))
        nan_k = int(clip.get("nan_keys", 0))
        oor_m = int(clip.get("out_of_range_morph_keys", 0))

        issues: list[str] = []
        if (not math.isfinite(dur)) or kf <= 0 or dur <= 0.0:
            issues.append(f"empty or invalid-duration clip (keyframes={kf}, duration={dur}s)")
        if nan_k > 0:
            issues.append(f"{nan_k} NaN/Inf keyframe value(s)")
        if check_morph_bounds and oor_m > 0:
            issues.append(f"{oor_m} morph target weight keyframe(s) outside [0.0, 1.0]")
        if max_dur is not None and math.isfinite(dur) and dur > float(max_dur):
            issues.append(f"duration {dur:.2f}s exceeds max {float(max_dur):.2f}s")
        if compiled is not None and not compiled.search(cname):
            issues.append(f"clip name '{cname}' fails pattern '{name_pat}'")

        if issues:
            findings.append(
                make_finding(
                    rule_id="animation.clip_hygiene",
                    severity="error" if nan_k > 0 else sev,
                    asset=scene.asset_name,
                    object_path=f"Animation/{cname}",
                    summary=f"Animation clip '{cname}' has hygiene defect(s): {'; '.join(issues)}.",
                    observed=clip,
                    expected={
                        "min_duration_sec": 0.001,
                        "nan_keys": 0,
                        "out_of_range_morph_keys": 0 if check_morph_bounds else None,
                        "max_duration_sec": max_dur,
                        "name_pattern": name_pat,
                    },
                    hint="Clean empty actions, remove NaN curves, and clamp morph target weights to [0.0, 1.0].",
                    required=req,
                )
            )
    return findings


# ---------------------------------------------------------------------------
# 3D Gaussian Splatting (3DGS .ply / .spz) QA rules
# ---------------------------------------------------------------------------


@DEFAULT_RULE_REGISTRY.rule(
    "splat.corrupt_values",
    scope="object",
    formats=("ply", "spz"),
    object_types=("GAUSSIAN_SPLAT",),
    default_enabled=True,
    default_severity="error",
    plugin_source="builtin",
)
def rule_splat_corrupt_values(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    sp = obj.extras.get("splat")
    if not isinstance(sp, dict):
        return []
    nan_cnt = int(sp.get("nan_inf_splats", 0))
    if nan_cnt <= 0:
        return []
    return [
        make_finding(
            rule_id="splat.corrupt_values",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"Detected ~{nan_cnt:,} Gaussian splat(s) containing NaN or Inf values (will crash GPU compute sorting).",
            observed={"nan_inf_splats": nan_cnt, "splat_count": sp.get("splat_count", 0)},
            expected={"nan_inf_splats": 0},
            unit="splats",
            hint="Filter non-finite Gaussian records before exporting to WebGPU / Unreal / Unity.",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "splat.point_budget",
    scope="object",
    formats=("ply", "spz"),
    object_types=("GAUSSIAN_SPLAT",),
    default_enabled=True,
    default_severity="error",
    plugin_source="builtin",
)
def rule_splat_point_budget(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    sp = obj.extras.get("splat")
    if not isinstance(sp, dict):
        return []
    max_splats = int(cfg.get("max_splats", 500_000))
    cnt = int(sp.get("splat_count", 0))
    if cnt <= max_splats:
        return []
    return [
        make_finding(
            rule_id="splat.point_budget",
            severity=cfg.get("severity", "error"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"3DGS splat count ({cnt:,}) exceeds real-time budget ({max_splats:,}).",
            observed={"splat_count": cnt, "estimated_vram_mb": sp.get("estimated_vram_mb", 0.0)},
            expected={"max_splats": max_splats},
            unit="splats",
            hint="Prune low-opacity/redundant Gaussians or export a decimated LOD / .spz stream.",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "splat.sh_degree_budget",
    scope="object",
    formats=("ply", "spz"),
    object_types=("GAUSSIAN_SPLAT",),
    default_enabled=False,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_splat_sh_degree_budget(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    sp = obj.extras.get("splat")
    if not isinstance(sp, dict):
        return []
    max_deg = int(cfg.get("max_sh_degree", 1))
    deg = int(sp.get("sh_degree", 0))
    if deg <= max_deg:
        return []
    return [
        make_finding(
            rule_id="splat.sh_degree_budget",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"3DGS Spherical Harmonics degree ({deg}) exceeds runtime budget ({max_deg}), inflating GPU memory.",
            observed={"sh_degree": deg, "estimated_vram_mb": sp.get("estimated_vram_mb", 0.0)},
            expected={"max_sh_degree": max_deg},
            unit="degree",
            hint="Strip higher-order SH bands (to SH0 or SH1) or quantize into .spz for WebGPU/Mobile delivery.",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "splat.scale_anomalies",
    scope="object",
    formats=("ply", "spz"),
    object_types=("GAUSSIAN_SPLAT",),
    default_enabled=True,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_splat_scale_anomalies(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    sp = obj.extras.get("splat")
    if not isinstance(sp, dict) or not sp.get("has_gaussian_properties", True):
        return []
    max_ov = float(cfg.get("max_oversized_ratio", 0.01))
    max_nd = float(cfg.get("max_needle_ratio", 0.05))
    ov_r = float(sp.get("oversized_splat_ratio", 0.0))
    nd_r = float(sp.get("needle_splat_ratio", 0.0))

    reasons: list[str] = []
    if ov_r > max_ov:
        reasons.append(f"oversized floater splats {ov_r * 100:.2f}% > {max_ov * 100:.2f}% (max_scale={sp.get('max_world_scale')}m)")
    if nd_r > max_nd:
        reasons.append(f"extreme needle splats {nd_r * 100:.2f}% > {max_nd * 100:.2f}%")
    if not reasons:
        return []
    return [
        make_finding(
            rule_id="splat.scale_anomalies",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"3DGS contains scale anomalies causing popping/sorting tears ({'; '.join(reasons)}).",
            observed={
                "oversized_splat_ratio": ov_r,
                "needle_splat_ratio": nd_r,
                "max_world_scale": sp.get("max_world_scale", 0.0),
            },
            expected={"max_oversized_ratio": max_ov, "max_needle_ratio": max_nd},
            hint="Clamp maximum Gaussian scale and prune elongated needle/floater splats in Postshot/gsplat.",
            required=bool(cfg.get("required", False)),
        )
    ]


@DEFAULT_RULE_REGISTRY.rule(
    "splat.opacity_bloat",
    scope="object",
    formats=("ply", "spz"),
    object_types=("GAUSSIAN_SPLAT",),
    default_enabled=True,
    default_severity="warning",
    plugin_source="builtin",
)
def rule_splat_opacity_bloat(obj: ObjectIR, scene: SceneIR, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    sp = obj.extras.get("splat")
    if not isinstance(sp, dict) or not sp.get("has_gaussian_properties", True):
        return []
    max_low = float(cfg.get("max_low_opacity_ratio", 0.20))
    low_r = float(sp.get("low_opacity_ratio", 0.0))
    if low_r <= max_low:
        return []
    return [
        make_finding(
            rule_id="splat.opacity_bloat",
            severity=cfg.get("severity", "warning"),
            asset=scene.asset_name,
            object_path=obj.object_path,
            summary=f"{low_r * 100:.1f}% of Gaussian splats have near-zero opacity (< 0.02), wasting GPU sorting bandwidth.",
            observed={"low_opacity_ratio": low_r, "splat_count": sp.get("splat_count", 0)},
            expected={"max_low_opacity_ratio": max_low},
            hint="Run opacity pruning (remove alpha < 0.02) before shipping 3DGS to real-time engines.",
            required=bool(cfg.get("required", False)),
        )
    ]

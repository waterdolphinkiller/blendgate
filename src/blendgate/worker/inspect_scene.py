"""BlendGate Blender Worker — NumPy-accelerated, read-only scene & FBX re-import extractor.

Executed inside Blender's bundled Python via:
    blender --background --factory-startup --python inspect_scene.py -- \
        --blend path/to/asset.blend --policy path/to/policy.json --out path/to/result.json

Also powers `warm_worker.py` persistent worker pools (20x+ batch speedup with crash isolation).

Design invariants:
- Zero third-party host dependencies (stdlib + Blender's bundled bpy/mathutils/numpy).
- Strictly read-only: disables embedded auto-run scripts (`use_scripts=False`) and never mutates source files.
- Extracts canonical `SceneIR` via extensible Object-Type Extractors (`extractors.py`).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any

# Ensure sibling worker modules and stdlib `blendgate.engine` are importable inside Blender
_WORKER_DIR = Path(__file__).resolve().parent
_SRC_DIR = _WORKER_DIR.parent.parent
for _p in (str(_WORKER_DIR), str(_SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bpy  # type: ignore[import-not-found]  # noqa: E402
import numpy as np  # type: ignore[import-not-found]  # noqa: E402
from extractors import _base_object_ir, _object_collections, _world_bbox, get_extractor  # noqa: E402
from mathutils import Vector  # type: ignore[import-not-found]  # noqa: E402

from blendgate.engine import SceneIR, evaluate_scene_ir  # noqa: E402


def _parse_args(argv: list[str]) -> argparse.Namespace:
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []

    parser = argparse.ArgumentParser(description="BlendGate read-only Blender worker")
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--blend", help="Path to target .blend file")
    src_group.add_argument("--fbx", help="Path to target .fbx file for fresh-session re-import verification")
    src_group.add_argument("--usd", help="Path to target .usd/.usda/.usdc/.usdz file for USD import verification")
    parser.add_argument("--policy", required=True, help="Path to resolved policy JSON")
    parser.add_argument("--out", required=True, help="Path to output worker-result JSON")
    parser.add_argument("--render-thumbs", action="store_true", help="Render low-overhead error evidence thumbnails")
    parser.add_argument("--always-thumbs", action="store_true", help="Render thumbnails even when scan passes")
    parser.add_argument("--thumb-dir", default="", help="Directory where thumbnail PNGs should be written")
    parser.add_argument(
        "--extract-only",
        action="store_true",
        help="Skip rule evaluation inside worker (Host evaluates unified RuleRegistry + custom plugins)",
    )
    return parser.parse_args(argv)


def _matches_any(name: str, patterns: list[str]) -> bool:
    return any(re.search(pat, name) for pat in patterns)


def _select_scope(
    policy: dict[str, Any],
    *,
    ignore_collection_filter: bool = False,
) -> tuple[list[Any], list[dict[str, str]]]:
    scope = policy.get("scope", {})
    inc = scope.get("include_objects", {})
    exc = scope.get("exclude_objects", {})

    inc_types = set(inc.get("object_types", ["MESH"]))
    inc_cols = set() if ignore_collection_filter else set(inc.get("collections", []))
    exc_cols = set(exc.get("collections", []))
    exc_patterns = list(exc.get("name_patterns", []))
    allowed_uninspected = set(scope.get("allow_uninspected_object_types", []))

    selected: list[Any] = []
    uninspected: list[dict[str, str]] = []

    for obj in sorted(bpy.data.objects, key=lambda o: o.name):
        obj_cols = set(_object_collections(obj))

        if exc_cols and (obj_cols & exc_cols):
            continue
        if exc_patterns and _matches_any(obj.name, exc_patterns):
            continue
        if inc_cols and not (obj_cols & inc_cols):
            continue

        if obj.type in inc_types:
            selected.append(obj)
        elif obj.type in allowed_uninspected:
            uninspected.append(
                {
                    "name": obj.name,
                    "type": obj.type,
                    "reason": "allow_uninspected_object_types",
                }
            )

    return selected, uninspected


def _collect_missing_libraries() -> list[dict[str, str]]:
    missing: list[dict[str, str]] = []
    for lib in list(getattr(bpy.data, "libraries", []) or []):
        raw_fp = str(getattr(lib, "filepath", "") or "")
        abs_fp = bpy.path.abspath(raw_fp)
        is_missing_flag = bool(getattr(lib, "is_missing", False))
        try:
            exists = Path(abs_fp).is_file() if abs_fp else False
        except OSError:
            exists = False
        if is_missing_flag or not exists:
            missing.append({"name": str(getattr(lib, "name", "")), "filepath": raw_fp, "resolved": abs_fp})
    return missing


def _render_evidence_thumbnails(
    selected_objs: list[Any],
    thumb_dir: Path,
    asset_stem: str,
    policy: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    policy = policy or {}
    if not selected_objs:
        return []
    thumb_dir.mkdir(parents=True, exist_ok=True)
    thumbs: list[dict[str, str]] = []

    all_min = [math.inf, math.inf, math.inf]
    all_max = [-math.inf, -math.inf, -math.inf]
    for obj in selected_objs:
        bmin, bmax = _world_bbox(obj)
        for i in range(3):
            all_min[i] = min(all_min[i], bmin[i])
            all_max[i] = max(all_max[i], bmax[i])

    if not all(math.isfinite(v) for v in all_min + all_max):
        return []

    center = Vector(((all_min[0] + all_max[0]) * 0.5, (all_min[1] + all_max[1]) * 0.5, (all_min[2] + all_max[2]) * 0.5))
    extents = Vector((all_max[0] - all_min[0], all_max[1] - all_min[1], all_max[2] - all_min[2]))
    radius = max(extents.length * 0.5, 0.5)

    scene = bpy.context.scene
    cam_data = bpy.data.cameras.new("_BG_ThumbCam")
    cam_data.lens = 50.0
    cam_data.clip_start = max(0.01, radius * 0.01)
    cam_data.clip_end = max(1000.0, radius * 20.0)
    cam_obj = bpy.data.objects.new("_BG_ThumbCam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    light_data = bpy.data.lights.new("_BG_ThumbSun", type="SUN")
    light_data.energy = 3.0
    light_obj = bpy.data.objects.new("_BG_ThumbSun", light_data)
    light_obj.rotation_euler = (math.radians(45.0), math.radians(15.0), math.radians(35.0))
    scene.collection.objects.link(light_obj)

    # NOTE: In Blender 5.x, `scene.render.bl_rna.properties["engine"].enum_items` is a
    # dynamic RNA enum whose static inspection only returns `['BLENDER_EEVEE']`, hiding
    # `CYCLES`. Leaving `BLENDER_EEVEE` active crashes headless Linux CI runners without
    # a GPU/display (SIGABRT, exit -6). Try assigning `CYCLES` (CPU) directly first.
    selected_engine: str | None = None
    for candidate in ("CYCLES", "BLENDER_WORKBENCH", "BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scene.render.engine = candidate
            selected_engine = candidate
            break
        except TypeError:
            if candidate == "CYCLES":
                try:
                    import addon_utils

                    addon_utils.enable("cycles", default_set=False, persistent=False)
                    scene.render.engine = "CYCLES"
                    selected_engine = "CYCLES"
                    break
                except Exception:  # noqa: BLE001
                    continue
            continue

    if selected_engine == "CYCLES":
        scene.cycles.device = "CPU"
        scene.cycles.samples = 8
        scene.cycles.use_denoising = False
        scene.cycles.max_bounces = 2

    scene.render.resolution_x = 384
    scene.render.resolution_y = 288
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False

    if scene.world is None:
        scene.world = bpy.data.worlds.new("_BG_ThumbWorld")
    try:
        scene.world.use_nodes = False
        scene.world.color = (0.12, 0.13, 0.16)
    except Exception:  # noqa: BLE001
        pass

    angles = [
        ("iso_front", Vector((1.0, -1.0, 0.75)).normalized()),
        ("iso_back", Vector((-1.0, 1.0, 0.75)).normalized()),
    ]
    if bool(policy.get("report", {}).get("turntable_4view", False)):
        angles.extend(
            [
                ("side_left", Vector((-1.0, 0.0, 0.25)).normalized()),
                ("top_down", Vector((0.0, -0.35, 1.0)).normalized()),
            ]
        )
    dist = radius * 3.2

    for label, direction in angles:
        cam_pos = center + direction * dist
        cam_obj.location = cam_pos
        look_vec = center - cam_pos
        cam_obj.rotation_euler = look_vec.to_track_quat("-Z", "Y").to_euler()

        out_png = thumb_dir / f"{asset_stem}_{label}.png"
        scene.render.filepath = str(out_png)
        try:
            bpy.ops.render.render(write_still=True)
            if out_png.is_file():
                thumbs.append({"label": label, "path": str(out_png)})
        except Exception:  # noqa: BLE001
            continue

    return thumbs


def _collect_action_fcurves(action: Any) -> list[Any]:
    """Collect F-Curves across BOTH Blender 5.x Slotted Actions and Blender 4.x legacy actions."""
    fcurves: list[Any] = []
    # Blender 4.4 / 5.0+ Slotted Actions API
    layers = getattr(action, "layers", None)
    if layers:
        for layer in layers:
            for strip in getattr(layer, "strips", []) or []:
                for cbag in getattr(strip, "channelbags", []) or []:
                    fcurves.extend(list(getattr(cbag, "fcurves", []) or []))
    # Legacy Blender <= 4.3 API fallback
    if not fcurves:
        legacy = getattr(action, "fcurves", None)
        if legacy:
            fcurves.extend(list(legacy))
    return fcurves


def _collect_blender_animations() -> list[dict[str, Any]]:
    """Extract canonical animation clip metrics (duration, keyframes, NaN, morph bounds) from Blender Actions."""
    actions = list(getattr(bpy.data, "actions", []) or [])
    if not actions:
        return []
    scene_render = getattr(bpy.context.scene, "render", None)
    fps = float(getattr(scene_render, "fps", 24) or 24) / float(getattr(scene_render, "fps_base", 1.0) or 1.0)
    if fps <= 0.0:
        fps = 24.0

    clips: list[dict[str, Any]] = []
    for act in actions:
        fcurves = _collect_action_fcurves(act)
        kf_count = 0
        nan_keys = 0
        oor_morph_keys = 0
        min_frame = math.inf
        max_frame = -math.inf

        for fc in fcurves:
            dp = str(getattr(fc, "data_path", "") or "")
            is_morph = "key_blocks" in dp or "shape_keys" in dp
            for kp in getattr(fc, "keyframe_points", []) or []:
                kf_count += 1
                fx, fy = float(kp.co[0]), float(kp.co[1])
                if not (math.isfinite(fx) and math.isfinite(fy)):
                    nan_keys += 1
                    continue
                if fx < min_frame:
                    min_frame = fx
                if fx > max_frame:
                    max_frame = fx
                if is_morph and (fy < -0.001 or fy > 1.001):
                    oor_morph_keys += 1

        if kf_count > 0 and math.isfinite(min_frame) and math.isfinite(max_frame):
            f_start = round(min_frame, 4)
            f_end = round(max_frame, 4)
            dur_sec = round(max(0.0, (max_frame - min_frame) / fps), 4)
        else:
            f_start = 0.0
            f_end = 0.0
            dur_sec = 0.0

        clips.append(
            {
                "name": str(act.name),
                "fcurve_count": len(fcurves),
                "keyframe_count": kf_count,
                "frame_start": f_start,
                "frame_end": f_end,
                "fps": round(fps, 3),
                "duration_sec": dur_sec,
                "nan_keys": nan_keys,
                "out_of_range_morph_keys": oor_morph_keys,
            }
        )
    return clips


def _inspect_current_scene(
    *,
    asset_path: Path,
    adapter_name: str,
    policy: dict[str, Any],
    ignore_collection_filter: bool = False,
    render_thumbs: bool = False,
    always_thumbs: bool = False,
    thumb_dir: Path | None = None,
    extract_only: bool = False,
) -> dict[str, Any]:
    start_ts = time.perf_counter()

    selected_objs, uninspected_objs = _select_scope(
        policy,
        ignore_collection_filter=ignore_collection_filter,
    )

    depsgraph = bpy.context.evaluated_depsgraph_get()
    extracted_objects: list[dict[str, Any]] = []

    for obj in selected_objs:
        extractor = get_extractor(obj.type)
        if extractor is not None:
            extracted_objects.append(extractor(obj, depsgraph, bpy, policy))
        else:
            extracted_objects.append(_base_object_ir(obj))

    unit_settings = getattr(bpy.context.scene, "unit_settings", None)
    try:
        source_bytes = int(asset_path.stat().st_size) if asset_path.is_file() else 0
    except OSError:
        source_bytes = 0
    scene_ir_dict: dict[str, Any] = {
        "asset_path": str(asset_path),
        "asset_name": asset_path.name,
        "asset_format": asset_path.suffix.lower().lstrip("."),
        "adapter": adapter_name,
        "blender_version": bpy.app.version_string,
        "source_bytes": source_bytes,
        "unit_system": str(getattr(unit_settings, "system", "UNKNOWN")),
        "scale_length": round(float(getattr(unit_settings, "scale_length", 1.0)), 6),
        "total_objects_in_file": len(bpy.data.objects),
        "uninspected_objects": uninspected_objs,
        "missing_linked_libraries": _collect_missing_libraries(),
        "animations": _collect_blender_animations(),
        "objects": extracted_objects,
        "extras": {},
    }

    scene_ir = SceneIR.from_dict(scene_ir_dict)
    inventory = [o.to_inventory_dict() for o in scene_ir.objects]

    # Evaluate built-in findings unless extract_only (still check locally if error-gated thumbs requested)
    findings: list[dict[str, Any]] = []
    if not extract_only:
        findings = evaluate_scene_ir(scene_ir, policy)
    elif render_thumbs and not always_thumbs:
        probe_findings = evaluate_scene_ir(scene_ir, policy)
    else:
        probe_findings = []

    eval_source = probe_findings if extract_only else findings
    fail_on = policy.get("gate", {}).get("fail_on", "error")
    fail_on_incomplete = bool(policy.get("gate", {}).get("fail_on_incomplete_required_checks", True))

    has_failure = any(
        f["status"] == "fail" and (f["severity"] == "error" or (fail_on == "warning" and f["severity"] == "warning"))
        for f in eval_source
    )
    has_incomplete_required = any(
        f["status"] == "not_checked" and f.get("required", False) for f in eval_source
    )

    if has_failure:
        status = "fail"
    elif has_incomplete_required and fail_on_incomplete:
        status = "incomplete"
    else:
        status = "pass"

    thumbnails: list[dict[str, str]] = []
    if render_thumbs and thumb_dir is not None and (has_failure or always_thumbs):
        thumbnails = _render_evidence_thumbnails(selected_objs, thumb_dir, asset_path.stem, policy=policy)

    duration_ms = round((time.perf_counter() - start_ts) * 1000, 2)

    return {
        "schema_version": 1,
        "adapter": adapter_name,
        "blender_version": bpy.app.version_string,
        "asset_path": str(asset_path),
        "asset_format": asset_path.suffix.lower().lstrip("."),
        "policy_id": policy.get("profile", {}).get("id", "unknown"),
        "status": status,
        "duration_ms": duration_ms,
        "scene_meta": {
            "unit_system": scene_ir.unit_system,
            "scale_length": scene_ir.scale_length,
            "total_objects_in_file": scene_ir.total_objects_in_file,
        },
        "engine_meta": {
            "vectorized_numpy": True,
            "numpy_version": str(getattr(np, "__version__", "unknown")),
        },
        "summary": {
            "inspected_objects": len(selected_objs),
            "uninspected_objects": len(uninspected_objs),
            "total_findings": len(findings),
            "errors": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "error"),
            "warnings": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "warning"),
            "infos": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "info"),
            "not_checked": sum(1 for f in findings if f["status"] == "not_checked"),
        },
        "thumbnails": thumbnails,
        "scene_ir": scene_ir_dict,
        "inventory": inventory,
        "findings": findings,
    }


def inspect_blend(
    blend_path: Path,
    policy: dict[str, Any],
    *,
    render_thumbs: bool = False,
    always_thumbs: bool = False,
    thumb_dir: Path | None = None,
    extract_only: bool = False,
) -> dict[str, Any]:
    res = bpy.ops.wm.open_mainfile(
        filepath=str(blend_path),
        load_ui=False,
        use_scripts=False,
    )
    if "FINISHED" not in res or not getattr(bpy.data, "filepath", ""):
        raise RuntimeError(f"Blender failed to open .blend file '{blend_path}' (operator result={res}).")
    return _inspect_current_scene(
        asset_path=blend_path,
        adapter_name="blend",
        policy=policy,
        ignore_collection_filter=False,
        render_thumbs=render_thumbs,
        always_thumbs=always_thumbs,
        thumb_dir=thumb_dir,
        extract_only=extract_only,
    )


def inspect_fbx(
    fbx_path: Path,
    policy: dict[str, Any],
    *,
    render_thumbs: bool = False,
    always_thumbs: bool = False,
    thumb_dir: Path | None = None,
    extract_only: bool = False,
) -> dict[str, Any]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    res = bpy.ops.import_scene.fbx(filepath=str(fbx_path))
    if "FINISHED" not in res:
        raise RuntimeError(f"Blender FBX import returned unexpected status: {res}")

    return _inspect_current_scene(
        asset_path=fbx_path,
        adapter_name="fbx",
        policy=policy,
        ignore_collection_filter=True,
        render_thumbs=render_thumbs,
        always_thumbs=always_thumbs,
        thumb_dir=thumb_dir,
        extract_only=extract_only,
    )


def inspect_usd(
    usd_path: Path,
    policy: dict[str, Any],
    *,
    render_thumbs: bool = False,
    always_thumbs: bool = False,
    thumb_dir: Path | None = None,
    extract_only: bool = False,
) -> dict[str, Any]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    res = bpy.ops.wm.usd_import(filepath=str(usd_path))
    if "FINISHED" not in res:
        raise RuntimeError(f"Blender OpenUSD import returned unexpected status: {res}")

    return _inspect_current_scene(
        asset_path=usd_path,
        adapter_name="usd",
        policy=policy,
        ignore_collection_filter=True,
        render_thumbs=render_thumbs,
        always_thumbs=always_thumbs,
        thumb_dir=thumb_dir,
        extract_only=extract_only,
    )


def main() -> int:
    args = _parse_args(sys.argv)
    policy_path = Path(args.policy).resolve()
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    thumb_dir = Path(args.thumb_dir).resolve() if args.thumb_dir else None

    target_path = Path(args.blend or args.fbx or args.usd).resolve()
    adapter_tag = "fbx" if args.fbx else ("usd" if args.usd else "blend")

    try:
        with policy_path.open("r", encoding="utf-8") as pf:
            policy = json.load(pf)
        if args.fbx:
            result = inspect_fbx(
                target_path,
                policy,
                render_thumbs=bool(args.render_thumbs),
                always_thumbs=bool(args.always_thumbs),
                thumb_dir=thumb_dir,
                extract_only=bool(args.extract_only),
            )
        elif args.usd:
            result = inspect_usd(
                target_path,
                policy,
                render_thumbs=bool(args.render_thumbs),
                always_thumbs=bool(args.always_thumbs),
                thumb_dir=thumb_dir,
                extract_only=bool(args.extract_only),
            )
        else:
            result = inspect_blend(
                target_path,
                policy,
                render_thumbs=bool(args.render_thumbs),
                always_thumbs=bool(args.always_thumbs),
                thumb_dir=thumb_dir,
                extract_only=bool(args.extract_only),
            )
    except Exception as exc:  # noqa: BLE001
        result = {
            "schema_version": 1,
            "adapter": adapter_tag,
            "blender_version": getattr(bpy.app, "version_string", "unknown"),
            "asset_path": str(target_path),
            "asset_format": target_path.suffix.lower().lstrip("."),
            "status": "error",
            "error": str(exc),
            "traceback": traceback.format_exc(),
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
        with out_path.open("w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        return 3

    with out_path.open("w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

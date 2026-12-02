"""BlendGate Blender Repair Worker — applies ONLY explicitly approved low-risk (R2) repairs.

Executed inside Blender ONLY after the user explicitly passes `--yes` and the host creates a backup:
    blender --background --factory-startup --python repair_worker.py -- \
        --blend path/to/target.blend --plan path/to/plan.json --out path/to/repair_result.json

Supported deterministic R2 actions:
- apply_scale: Apply positive object scale (`transform_apply(scale=True)`) on specified mesh objects.
- remove_empty_material_slots: Remove trailing/unused empty material slots on specified objects.
- clean_loose_elements: Delete loose vertices and wire edges via bmesh.
- fix_texture_colorspace: Update Image `colorspace_settings.name` to expected role color space.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import traceback
from pathlib import Path
from typing import Any

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]


def _parse_args(argv: list[str]) -> argparse.Namespace:
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="BlendGate R2 repair worker")
    parser.add_argument("--blend", required=True, help="Target .blend file (already backed up by host)")
    parser.add_argument("--plan", required=True, help="JSON file with approved repair actions")
    parser.add_argument("--out", required=True, help="Output JSON report of applied actions")
    return parser.parse_args(argv)


def _find_object(object_path: str) -> Any | None:
    name = object_path.split("/")[-1]
    return bpy.data.objects.get(name)


def _apply_scale(obj: Any) -> tuple[bool, str]:
    scales = [float(s) for s in obj.scale]
    if any((not math.isfinite(s)) or s <= 0.0 for s in scales):
        return False, "Skipped negative, zero, or non-finite scale (requires manual normal inspection)."
    if getattr(obj, "data", None) is not None and getattr(obj.data, "users", 1) > 1:
        return (
            False,
            f"Skipped multi-user shared mesh datablock on '{obj.name}' (users={obj.data.users}); make single-user first.",
        )
    if any(bool(x) for x in getattr(obj, "lock_scale", (False, False, False))):
        return False, f"Skipped '{obj.name}' because scale channels are locked."
    if bool(getattr(obj, "hide_viewport", False)):
        return False, f"Skipped '{obj.name}' because object is hidden in viewport."
    if list(getattr(obj, "children", ()) or ()):
        return (
            False,
            f"Skipped parent object '{obj.name}' because applying scale would propagate transform changes to child objects.",
        )
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    post_scales = [float(s) for s in obj.scale]
    if any(abs(s - 1.0) > 1e-3 for s in post_scales):
        return False, f"Blender did not apply scale on '{obj.name}' (remaining scale={[round(s, 4) for s in post_scales]})."
    return True, f"Applied scale on '{obj.name}'."


def _remove_empty_material_slots(obj: Any) -> tuple[bool, str]:
    removed = 0
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    # Iterate backwards so indices remain valid
    for idx in range(len(obj.material_slots) - 1, -1, -1):
        if obj.material_slots[idx].material is None:
            obj.active_material_index = idx
            bpy.ops.object.material_slot_remove()
            removed += 1
    if removed == 0:
        return False, f"No empty material slots found on '{obj.name}'."
    return True, f"Removed {removed} empty material slot(s) from '{obj.name}'."


def _clean_loose_elements(obj: Any) -> tuple[bool, str]:
    if obj.type != "MESH" or obj.data is None:
        return False, f"Object '{obj.name}' is not a mesh."
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        loose_edges = [e for e in bm.edges if len(e.link_faces) == 0]
        if loose_edges:
            bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
        loose_verts = [v for v in bm.verts if len(v.link_edges) == 0]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
        bm.to_mesh(mesh)
        mesh.update()
        return True, f"Deleted {len(loose_edges)} loose edge(s) and {len(loose_verts)} loose vertex/vertices on '{obj.name}'."
    finally:
        bm.free()


def _recalculate_normals(obj: Any) -> tuple[bool, str]:
    if obj.type != "MESH" or obj.data is None:
        return False, f"Object '{obj.name}' is not a mesh."
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.to_mesh(mesh)
        mesh.update()
        return True, f"Recalculated outward face normals on '{obj.name}'."
    finally:
        bm.free()


def _fix_texture_colorspace(image_name: str, expected_cs: str) -> tuple[bool, str]:
    img = bpy.data.images.get(image_name)
    if img is None:
        return False, f"Image datablock '{image_name}' not found."
    prev = img.colorspace_settings.name
    img.colorspace_settings.name = expected_cs
    return True, f"Changed image '{image_name}' colorspace '{prev}' -> '{expected_cs}'."


def _triangulate_ngons(obj: Any) -> tuple[bool, str]:
    if obj.type != "MESH" or obj.data is None:
        return False, f"Object '{obj.name}' is not a mesh."
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        ngons = [f for f in bm.faces if len(f.verts) > 4]
        if not ngons:
            return False, f"No N-gons (>4 verts) found on '{obj.name}'."
        bmesh.ops.triangulate(bm, faces=ngons)
        bm.to_mesh(mesh)
        mesh.update()
        return True, f"Triangulated {len(ngons)} N-gon face(s) on '{obj.name}'."
    finally:
        bm.free()


def _normalize_skin_weights(obj: Any) -> tuple[bool, str]:
    if obj.type != "MESH" or obj.data is None:
        return False, f"Object '{obj.name}' is not a mesh."
    vgroups = obj.vertex_groups
    if not vgroups:
        return False, f"Object '{obj.name}' has no vertex groups."
    fixed = 0
    for v in obj.data.vertices:
        pairs = [(g.group, float(g.weight)) for g in v.groups if float(g.weight) > 1e-6]
        total = sum(w for _, w in pairs)
        if total <= 1e-6 or abs(total - 1.0) <= 1e-4:
            continue
        inv = 1.0 / total
        for g_idx, w in pairs:
            vgroups[g_idx].add([v.index], w * inv, "REPLACE")
        fixed += 1
    if fixed == 0:
        return False, f"All weighted vertices on '{obj.name}' are already normalized."
    return True, f"Normalized skin weights on {fixed} vertex/vertices of '{obj.name}'."


def _limit_bone_influences(obj: Any, max_influences: int = 4) -> tuple[bool, str]:
    if obj.type != "MESH" or obj.data is None:
        return False, f"Object '{obj.name}' is not a mesh."
    vgroups = obj.vertex_groups
    if not vgroups:
        return False, f"Object '{obj.name}' has no vertex groups."
    limit = max(1, int(max_influences))
    fixed = 0
    for v in obj.data.vertices:
        pairs = [(g.group, float(g.weight)) for g in v.groups if float(g.weight) > 1e-4]
        if len(pairs) <= limit:
            continue
        pairs.sort(key=lambda item: item[1], reverse=True)
        keep = pairs[:limit]
        drop = pairs[limit:]
        for g_idx, _ in drop:
            vgroups[g_idx].remove([v.index])
        total = sum(w for _, w in keep)
        if total > 1e-6:
            inv = 1.0 / total
            for g_idx, w in keep:
                vgroups[g_idx].add([v.index], w * inv, "REPLACE")
        fixed += 1
    if fixed == 0:
        return False, f"No vertices on '{obj.name}' exceeded {limit} bone influences."
    return True, f"Limited bone influences to <= {limit} and normalized on {fixed} vertex/vertices of '{obj.name}'."


def run_repairs(blend_path: Path, plan: dict[str, Any]) -> dict[str, Any]:
    bpy.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False, use_scripts=False)

    applied: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for step in plan.get("actions", []):
        action = step.get("action", "")
        object_path = step.get("object_path", "")
        params = step.get("params", {}) or {}

        ok = False
        detail = ""
        try:
            if action == "apply_scale":
                obj = _find_object(object_path)
                if obj is None:
                    detail = f"Object not found: {object_path}"
                else:
                    ok, detail = _apply_scale(obj)
            elif action == "remove_empty_material_slots":
                obj = _find_object(object_path)
                if obj is None:
                    detail = f"Object not found: {object_path}"
                else:
                    ok, detail = _remove_empty_material_slots(obj)
            elif action == "clean_loose_elements":
                obj = _find_object(object_path)
                if obj is None:
                    detail = f"Object not found: {object_path}"
                else:
                    ok, detail = _clean_loose_elements(obj)
            elif action == "recalculate_normals":
                obj = _find_object(object_path)
                if obj is None:
                    detail = f"Object not found: {object_path}"
                else:
                    ok, detail = _recalculate_normals(obj)
            elif action == "fix_texture_colorspace":
                ok, detail = _fix_texture_colorspace(
                    str(params.get("image", "")),
                    str(params.get("expected_colorspace", "")),
                )
            elif action == "triangulate_ngons":
                obj = _find_object(object_path)
                ok, detail = (False, f"Object not found: {object_path}") if obj is None else _triangulate_ngons(obj)
            elif action == "normalize_skin_weights":
                obj = _find_object(object_path)
                ok, detail = (
                    (False, f"Object not found: {object_path}") if obj is None else _normalize_skin_weights(obj)
                )
            elif action == "limit_bone_influences":
                obj = _find_object(object_path)
                ok, detail = (
                    (False, f"Object not found: {object_path}")
                    if obj is None
                    else _limit_bone_influences(obj, int(params.get("max_influences", 4)))
                )
            else:
                detail = f"Unsupported repair action: {action}"
        except Exception as exc:  # noqa: BLE001
            ok = False
            detail = f"Repair failed: {exc}"

        entry = {"action": action, "object_path": object_path, "detail": detail}
        if ok:
            applied.append(entry)
        else:
            skipped.append(entry)

    saved = False
    if applied:
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
        saved = True

    return {
        "schema_version": 1,
        "status": "ok",
        "blend_path": str(blend_path),
        "saved": saved,
        "applied": applied,
        "skipped": skipped,
    }


def main() -> int:
    args = _parse_args(sys.argv)
    blend_path = Path(args.blend).resolve()
    plan_path = Path(args.plan).resolve()
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with plan_path.open("r", encoding="utf-8") as f:
            plan = json.load(f)
        result = run_repairs(blend_path, plan)
    except Exception as exc:  # noqa: BLE001
        result = {
            "schema_version": 1,
            "status": "error",
            "error": str(exc),
            "traceback": traceback.format_exc(),
            "applied": [],
            "skipped": [],
        }
        with out_path.open("w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        return 3

    with out_path.open("w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Deterministic real Blender fixture generator (27+ .blend, .fbx, and .glb assets).

Executed via Blender:
    blender --background --factory-startup --python tests/fixtures/generate_fixtures.py -- --out <dir>
"""

from __future__ import annotations

import argparse
import struct
import sys
import zlib
from pathlib import Path

import bmesh  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]


def _parse_args(argv: list[str]) -> argparse.Namespace:
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Generate BlendGate real .blend/.fbx/.glb test fixtures")
    parser.add_argument("--out", required=True, help="Output directory for generated fixtures")
    return parser.parse_args(argv)


def _write_solid_png(path: Path, width: int, height: int, rgb: tuple[int, int, int] = (128, 160, 200)) -> Path:
    """Write a valid minimal PNG of arbitrary dimensions using pure stdlib (fast even for 4096x4096)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Build one scanline (filter byte 0 + repeated RGB pixels) and repeat
    row = b"\x00" + bytes(rgb) * width
    # Compress row-by-row incrementally so 4096x4096 uses tiny RAM & completes in milliseconds
    compressor = zlib.compressobj(level=1)
    chunks_data = bytearray()
    for _ in range(height):
        chunks_data.extend(compressor.compress(row))
    chunks_data.extend(compressor.flush())

    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", bytes(chunks_data)) + _chunk(b"IEND", b"")
    path.write_bytes(png)
    return path


def _reset_scene(collection_name: str = "EXPORT") -> bpy.types.Collection:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    col = bpy.data.collections.new(collection_name)
    scene.collection.children.link(col)
    return col


def _make_clean_cube(
    name: str,
    col: bpy.types.Collection,
    *,
    size: float = 2.0,
    location: tuple[float, float, float] = (0.0, 0.0, 0.0),
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0),
    with_uv: bool = True,
    mat: bpy.types.Material | None = None,
    bg_uid: str | None = None,
) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    if with_uv:
        uv_layer = bm.loops.layers.uv.new("UVMap")
        for face in bm.faces:
            coords = [(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)]
            for idx, loop in enumerate(face.loops):
                loop[uv_layer].uv = coords[idx % 4]
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    obj.scale = scale
    col.objects.link(obj)
    if mat is not None:
        obj.data.materials.append(mat)
    if bg_uid is not None:
        obj["bg_uid"] = bg_uid
    return obj


def _make_pbr_material(
    name: str,
    *,
    bc_path: Path | None = None,
    bc_colorspace: str = "sRGB",
    n_path: Path | None = None,
    n_colorspace: str = "Non-Color",
    bc_raw_filepath: str | None = None,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)

    if bc_path is not None or bc_raw_filepath is not None:
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        if bc_path is not None and bc_path.is_file():
            img = bpy.data.images.load(str(bc_path), check_existing=True)
        else:
            raw_name = (bc_raw_filepath or "//textures/T_Missing_BC.png").replace("\\", "/").lstrip("/")
            img = bpy.data.images.new(Path(raw_name).name or "T_Missing_BC.png", width=64, height=64)
            img.source = "FILE"
            img.filepath = bc_raw_filepath or "//textures/T_Missing_BC.png"
        img.colorspace_settings.name = bc_colorspace
        tex_node.image = img
        if bsdf is not None:
            nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])

    if n_path is not None:
        tex_n = nt.nodes.new("ShaderNodeTexImage")
        img_n = bpy.data.images.load(str(n_path), check_existing=True)
        img_n.colorspace_settings.name = n_colorspace
        tex_n.image = img_n
        if bsdf is not None:
            nt.links.new(tex_n.outputs["Color"], bsdf.inputs["Normal"])

    return mat


def _save(out_dir: Path, filename: str) -> Path:
    dest = out_dir / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(dest))
    return dest


def generate_all(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    tex_dir = out_dir / "textures"
    tex_bc_1k = _write_solid_png(tex_dir / "T_Crate_BC.png", 1024, 1024, (180, 120, 60))
    tex_n_1k = _write_solid_png(tex_dir / "T_Crate_N.png", 1024, 1024, (128, 128, 255))
    tex_bc_4k = _write_solid_png(tex_dir / "T_Crate_4K_BC.png", 4096, 4096, (180, 120, 60))

    # 01. Valid clean Unreal static prop (with UCX collision proxy)
    col = _reset_scene()
    mat = _make_pbr_material("M_SciFiCrate", bc_path=tex_bc_1k, n_path=tex_n_1k)
    _make_clean_cube("SM_SciFiCrate", col, mat=mat, bg_uid="crate-body-001")
    _make_clean_cube("UCX_SciFiCrate", col, with_uv=False, mat=None, bg_uid="crate-col-001")
    _save(out_dir, "01_valid_crate.blend")
    # Also export clean FBX & GLB from this clean scene
    bpy.ops.export_scene.fbx(filepath=str(out_dir / "28_valid_crate.fbx"), use_selection=False)
    bpy.ops.export_scene.gltf(filepath=str(out_dir / "30_valid_crate.glb"), export_format="GLB")

    # 02. Bad naming
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("badCube_01", col, mat=mat)
    _save(out_dir, "02_bad_naming.blend")

    # 03. Duplicate names in scope (.001 suffix collision)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_Barrel", col, mat=mat)
    _make_clean_cube("SM_Barrel.001", col, location=(3.0, 0.0, 0.0), mat=mat)
    _save(out_dir, "03_duplicate_names.blend")

    # 04. Empty mesh
    col = _reset_scene()
    empty_mesh = bpy.data.meshes.new("SM_EmptyMesh_Data")
    empty_obj = bpy.data.objects.new("SM_EmptyMesh", empty_mesh)
    col.objects.link(empty_obj)
    _save(out_dir, "04_empty_mesh.blend")

    # 05. Over triangle budget (>15,000 tris)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    mesh = bpy.data.meshes.new("SM_HighPoly_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=6, radius=1.0)  # 20,480 tris
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for i, loop in enumerate(f.loops):
            loop[uv_layer].uv = [(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)][i % 3]
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("SM_HighPolyProp", mesh)
    obj.data.materials.append(mat)
    col.objects.link(obj)
    _save(out_dir, "05_over_tri_budget.blend")

    # 06. Degenerate zero-area face
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    obj = _make_clean_cube("SM_DegenerateProp", col, mat=mat)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    v1 = bm.verts.new((0.0, 0.0, 5.0))
    v2 = bm.verts.new((1.0, 0.0, 5.0))
    v3 = bm.verts.new((2.0, 0.0, 5.0))  # Collinear -> zero area
    bm.faces.new((v1, v2, v3))
    bm.to_mesh(obj.data)
    bm.free()
    _save(out_dir, "06_degenerate_faces.blend")

    # 07. Loose elements (stray vertex & loose edge)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    obj = _make_clean_cube("SM_LooseProp", col, mat=mat)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.new((5.0, 5.0, 5.0))  # Loose vertex
    ea = bm.verts.new((6.0, 0.0, 0.0))
    eb = bm.verts.new((7.0, 0.0, 0.0))
    bm.edges.new((ea, eb))  # Loose wire edge
    bm.to_mesh(obj.data)
    bm.free()
    _save(out_dir, "07_loose_elements.blend")

    # 08. Non-manifold multi-face edge (3 faces sharing one edge)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    mesh = bpy.data.meshes.new("SM_NonManifold_Mesh")
    bm = bmesh.new()
    a = bm.verts.new((0.0, 0.0, 0.0))
    b = bm.verts.new((0.0, 1.0, 0.0))
    c1 = bm.verts.new((1.0, 0.5, 0.0))
    c2 = bm.verts.new((-1.0, 0.5, 0.0))
    c3 = bm.verts.new((0.0, 0.5, 1.0))
    bm.faces.new((a, b, c1))
    bm.faces.new((a, b, c2))
    bm.faces.new((a, b, c3))
    uv = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for i, loop in enumerate(f.loops):
            loop[uv].uv = [(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)][i % 3]
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("SM_NonManifold", mesh)
    obj.data.materials.append(mat)
    col.objects.link(obj)
    _save(out_dir, "08_non_manifold_edges.blend")

    # 09. Unapplied positive scale (R2 repairable)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_ScaledProp", col, scale=(2.5, 1.0, 0.5), mat=mat)
    _save(out_dir, "09_unapplied_scale.blend")
    bpy.ops.export_scene.fbx(filepath=str(out_dir / "29_bad_scale.fbx"), use_selection=False)

    # 10. Negative scale
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_NegScaleProp", col, scale=(-1.0, 1.0, 1.0), mat=mat)
    _save(out_dir, "10_negative_scale.blend")

    # 11. Wrong scene unit system
    col = _reset_scene()
    bpy.context.scene.unit_settings.system = "IMPERIAL"
    bpy.context.scene.unit_settings.scale_length = 0.01
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_ImperialProp", col, mat=mat)
    _save(out_dir, "11_wrong_unit_system.blend")

    # 12. Missing UV layer
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_NoUVProp", col, with_uv=False, mat=mat)
    _save(out_dir, "12_missing_uv_layer.blend")

    # 13. UV out of bounds
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    obj = _make_clean_cube("SM_UVOOBProp", col, mat=mat)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    uv = bm.loops.layers.uv.active
    for f in bm.faces:
        for loop in f.loops:
            loop[uv].uv = (1.75, 1.25)
    bm.to_mesh(obj.data)
    bm.free()
    _save(out_dir, "13_uv_out_of_bounds.blend")

    # 14. UV zero area faces
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    obj = _make_clean_cube("SM_UVZeroProp", col, mat=mat)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    uv = bm.loops.layers.uv.active
    for loop in bm.faces[0].loops:
        loop[uv].uv = (0.5, 0.5)
    bm.to_mesh(obj.data)
    bm.free()
    _save(out_dir, "14_uv_zero_area.blend")

    # 15. Empty material slot (R2 repairable)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    obj = _make_clean_cube("SM_EmptySlotProp", col, mat=mat)
    obj.data.materials.append(None)  # Extra empty slot
    _save(out_dir, "15_empty_material_slot.blend")

    # 16. Unassigned faces (no material)
    col = _reset_scene()
    _make_clean_cube("SM_NoMatProp", col, mat=None)
    _save(out_dir, "16_unassigned_faces.blend")

    # 17. Missing external texture file
    col = _reset_scene()
    mat = _make_pbr_material("M_MissingTex", bc_raw_filepath="//textures/T_DoesNotExist_BC.png")
    _make_clean_cube("SM_MissingTexProp", col, mat=mat)
    _save(out_dir, "17_missing_texture_file.blend")

    # 18. Oversized 4K texture
    col = _reset_scene()
    mat = _make_pbr_material("M_4KMat", bc_path=tex_bc_4k)
    _make_clean_cube("SM_BigTexProp", col, mat=mat)
    _save(out_dir, "18_oversized_texture_4k.blend")

    # 19. Wrong texture color space role (Normal map set to sRGB, R2 repairable)
    col = _reset_scene()
    mat = _make_pbr_material("M_BadCSMat", bc_path=tex_bc_1k, n_path=tex_n_1k, n_colorspace="sRGB")
    _make_clean_cube("SM_BadCSProp", col, mat=mat)
    _save(out_dir, "19_wrong_colorspace_role.blend")

    # 20. Excluded helpers & reference collections must be ignored
    col = _reset_scene()
    qa_col = bpy.data.collections.new("QA_HELPERS")
    bpy.context.scene.collection.children.link(qa_col)
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_CleanProp", col, mat=mat)
    _make_clean_cube("_HiddenHelper", col, scale=(5.0, 5.0, 5.0), with_uv=False, mat=None)
    _make_clean_cube("BadRefProp", qa_col, scale=(-2.0, 2.0, 2.0), with_uv=False, mat=None)
    _save(out_dir, "20_excluded_helpers_ignored.blend")

    # 21. Empty EXPORT collection scope
    _reset_scene("EXPORT")
    other_col = bpy.data.collections.new("SceneObjects")
    bpy.context.scene.collection.children.link(other_col)
    _make_clean_cube("SM_OutsideExport", other_col)
    _save(out_dir, "21_empty_export_scope.blend")

    # 22. Blender 5.3+ POINTCLOUD explicitly reported as `not_checked`
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_WithPointCloud", col, mat=mat)
    if hasattr(bpy.data, "pointclouds"):
        pc_data = bpy.data.pointclouds.new("PC_ScanCloud")
        pc_obj = bpy.data.objects.new("PC_ScanCloud", pc_data)
        col.objects.link(pc_obj)
    _save(out_dir, "22_pointcloud_not_checked.blend")

    # 23. Complete LOD set (LOD0, LOD1, LOD2)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_Rock_LOD0", col, mat=mat)
    _make_clean_cube("SM_Rock_LOD1", col, mat=mat)
    _make_clean_cube("SM_Rock_LOD2", col, mat=mat)
    _save(out_dir, "23_lods_complete.blend")

    # 24. Corrupt .blend file
    (out_dir / "24_corrupt_file.blend").write_bytes(b"NOT_A_REAL_BLENDER_FILE_CORRUPTED_BYTES_12345")

    # 25. Demo Crate v1 (approved clean baseline)
    col = _reset_scene()
    mat_v1 = _make_pbr_material("M_Chest", bc_path=tex_bc_1k, n_path=tex_n_1k)
    _make_clean_cube("SM_Chest", col, size=2.0, mat=mat_v1, bg_uid="chest-main-001")
    _make_clean_cube("UCX_Chest", col, size=2.0, with_uv=False, mat=None, bg_uid="chest-col-001")
    _save(out_dir, "25_demo_crate_v1_clean.blend")

    # 26. Demo Crate v2 (regressed: subdivided +100% tris, 4K texture, pivot shifted, UCX removed, UV lost)
    col = _reset_scene()
    mat_v2 = _make_pbr_material("M_Chest", bc_path=tex_bc_4k, n_path=tex_n_1k, n_colorspace="sRGB")
    mesh = bpy.data.meshes.new("SM_Chest_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=3, use_grid_fill=True)
    bm.to_mesh(mesh)
    bm.free()
    obj_v2 = bpy.data.objects.new("SM_Chest_Renamed", mesh)
    obj_v2.location = (0.5, 0.0, 0.0)  # Pivot shifted by 0.5m
    obj_v2.data.materials.append(mat_v2)
    obj_v2["bg_uid"] = "chest-main-001"
    col.objects.link(obj_v2)
    _save(out_dir, "26_demo_crate_v2_regressed.blend")

    # 27. Demo Crate v2 re-saved clean (different SHA-256 bytes, identical structural quality -> MUST PASS compare!)
    col = _reset_scene()
    mat_v1b = _make_pbr_material("M_Chest", bc_path=tex_bc_1k, n_path=tex_n_1k)
    obj_clean = _make_clean_cube("SM_Chest", col, size=2.0, mat=mat_v1b, bg_uid="chest-main-001")
    obj_clean["benign_note"] = "re-saved without structural regressions"
    _make_clean_cube("UCX_Chest", col, size=2.0, with_uv=False, mat=None, bg_uid="chest-col-001")
    _save(out_dir, "27_demo_crate_v2_resaved_clean.blend")

    # 31. Combined multi-R2 repair test fixture (scale + empty slot + loose vert + bad colorspace)
    col = _reset_scene()
    mat_rep = _make_pbr_material("M_RepairMat", bc_path=tex_bc_1k, n_path=tex_n_1k, n_colorspace="sRGB")
    rep_obj = _make_clean_cube("SM_RepairTarget", col, scale=(2.0, 2.0, 2.0), mat=mat_rep)
    rep_obj.data.materials.append(None)
    bm = bmesh.new()
    bm.from_mesh(rep_obj.data)
    bm.verts.new((4.0, 4.0, 4.0))
    bm.to_mesh(rep_obj.data)
    bm.free()
    _save(out_dir, "31_r2_repairable.blend")

    # --- Complex Production Edge Cases (32..53) ---

    def _assign_non_overlapping_cube_uv(mesh_data: bpy.types.Mesh, layer_name: str = "UVMap") -> None:
        bm_u = bmesh.new()
        bm_u.from_mesh(mesh_data)
        uv_l = bm_u.loops.layers.uv.get(layer_name) or bm_u.loops.layers.uv.new(layer_name)
        # Pack 6 faces cleanly into a 3x2 grid with margins inside [0, 1]
        for idx, face in enumerate(bm_u.faces):
            gx = idx % 3
            gy = (idx // 3) % 2
            u0, u1 = gx * 0.32 + 0.02, gx * 0.32 + 0.30
            v0, v1 = gy * 0.48 + 0.02, gy * 0.48 + 0.44
            quad = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
            for li, loop in enumerate(face.loops):
                loop[uv_l].uv = quad[li % 4]
        bm_u.to_mesh(mesh_data)
        bm_u.free()

    # 32. Unapplied SUBSURF modifier blowing evaluated triangle budget (12 base -> 49,152 eval tris!)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    sub_obj = _make_clean_cube("SM_SubsurfBomb", col, mat=mat)
    sub_mod = sub_obj.modifiers.new("Subdivision", type="SUBSURF")
    sub_mod.levels = 6
    sub_mod.render_levels = 6
    _save(out_dir, "32_unapplied_subsurf_over_budget.blend")

    # 33. Whitelisted TRIANGULATE modifier (should pass cleanly with 0 warnings)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    tri_obj = _make_clean_cube("SM_TriModClean", col, mat=mat)
    tri_obj.modifiers.new("Triangulate", type="TRIANGULATE")
    _save(out_dir, "33_unapplied_allowed_triangulate.blend")

    # 34. Unapplied MIRROR modifier within budget (warning only)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    mir_obj = _make_clean_cube("SM_MirrorProp", col, location=(2.0, 0.0, 0.0), mat=mat)
    mir_obj.modifiers.new("Mirror", type="MIRROR")
    _save(out_dir, "34_unapplied_mirror_within_budget.blend")

    # 35. Inverted normals — closed shell completely inside-out (R2 repairable)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    inv_obj = _make_clean_cube("SM_InvertedClosed", col, mat=mat)
    bm = bmesh.new()
    bm.from_mesh(inv_obj.data)
    bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
    bm.to_mesh(inv_obj.data)
    bm.free()
    _save(out_dir, "35_inverted_normals_closed.blend")

    # 36. Inverted normals — single flipped face (inconsistent winding edges)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    flip_obj = _make_clean_cube("SM_FlippedFace", col, mat=mat)
    bm = bmesh.new()
    bm.from_mesh(flip_obj.data)
    bm.faces.ensure_lookup_table()
    bmesh.ops.reverse_faces(bm, faces=[bm.faces[0]])
    bm.to_mesh(flip_obj.data)
    bm.free()
    _save(out_dir, "36_inverted_normals_single_face.blend")

    # 37. Clean open plane (true negative for inverted_normals — open sheets must NOT false-positive!)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    plane_mesh = bpy.data.meshes.new("SM_OpenPlane_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=1.0)
    uv = bm.loops.layers.uv.new("UVMap")
    for idx, f in enumerate(bm.faces):
        gx, gy = idx % 2, idx // 2
        quad = [(gx * 0.45 + 0.02, gy * 0.45 + 0.02), (gx * 0.45 + 0.42, gy * 0.45 + 0.02),
                (gx * 0.45 + 0.42, gy * 0.45 + 0.42), (gx * 0.45 + 0.02, gy * 0.45 + 0.42)]
        for li, loop in enumerate(f.loops):
            loop[uv].uv = quad[li % 4]
    bm.to_mesh(plane_mesh)
    bm.free()
    plane_obj = bpy.data.objects.new("SM_OpenPlane", plane_mesh)
    plane_obj.data.materials.append(mat)
    col.objects.link(plane_obj)
    _save(out_dir, "37_open_plane_clean_normals.blend")

    # 38. Clean non-overlapping UV0 (true negative for uv.overlap)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    uv_ok = _make_clean_cube("SM_CleanUVPack", col, with_uv=False, mat=mat)
    _assign_non_overlapping_cube_uv(uv_ok.data, "UVMap")
    _save(out_dir, "38_uv_clean_non_overlapping.blend")

    # 39. Overlapping stacked UVs on UV0 (positive for uv.overlap)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_StackedUV", col, with_uv=True, mat=mat)  # All 6 faces stacked on [0.1..0.9]
    _save(out_dir, "39_uv_overlapping_stacked.blend")

    # 40. Valid Lightmap UV2 channel (non-overlapping UV2 inside [0, 1])
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    lm_ok = _make_clean_cube("SM_LightmapValid", col, with_uv=False, mat=mat)
    _assign_non_overlapping_cube_uv(lm_ok.data, "UVMap")
    _assign_non_overlapping_cube_uv(lm_ok.data, "LightmapUV")
    _save(out_dir, "40_lightmap_uv2_valid.blend")

    # 41. Missing Lightmap UV2 channel (only UV0 present)
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    lm_miss = _make_clean_cube("SM_LightmapMissing", col, with_uv=False, mat=mat)
    _assign_non_overlapping_cube_uv(lm_miss.data, "UVMap")
    _save(out_dir, "41_lightmap_uv2_missing.blend")

    # 42. Overlapping Lightmap UV2 channel
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    lm_ov = _make_clean_cube("SM_LightmapOverlap", col, with_uv=False, mat=mat)
    _assign_non_overlapping_cube_uv(lm_ov.data, "UVMap")
    bm = bmesh.new()
    bm.from_mesh(lm_ov.data)
    uv2 = bm.loops.layers.uv.new("LightmapUV")
    for face in bm.faces:
        for li, loop in enumerate(face.loops):
            loop[uv2].uv = [(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)][li % 4]
    bm.to_mesh(lm_ov.data)
    bm.free()
    _save(out_dir, "42_lightmap_uv2_overlapping.blend")

    # 43. Out-of-bounds Lightmap UV2 channel
    col = _reset_scene()
    mat = _make_pbr_material("M_Mat", bc_path=tex_bc_1k)
    lm_oob = _make_clean_cube("SM_LightmapOOB", col, with_uv=False, mat=mat)
    _assign_non_overlapping_cube_uv(lm_oob.data, "UVMap")
    _assign_non_overlapping_cube_uv(lm_oob.data, "LightmapUV")
    bm = bmesh.new()
    bm.from_mesh(lm_oob.data)
    uv2 = bm.loops.layers.uv.get("LightmapUV")
    bm.faces.ensure_lookup_table()
    for loop in bm.faces[0].loops:
        u, v = loop[uv2].uv
        loop[uv2].uv = (u + 1.2, v)
    bm.to_mesh(lm_oob.data)
    bm.free()
    _save(out_dir, "43_lightmap_uv2_oob.blend")

    # 44. Packed 1K texture (external source deleted after packing -> MUST PASS!)
    col = _reset_scene()
    tmp_pack_1k = _write_solid_png(tex_dir / "T_TempPack_BC.png", 1024, 1024, (90, 140, 200))
    mat_p1 = _make_pbr_material("M_Packed1K", bc_path=tmp_pack_1k)
    for img in bpy.data.images:
        if img.filepath:
            img.pack()
    _make_clean_cube("SM_PackedValid", col, mat=mat_p1)
    _save(out_dir, "44_packed_textures_valid_1k.blend")
    tmp_pack_1k.unlink(missing_ok=True)

    # 45. Packed oversized 4K texture (probed from packed bytes -> triggers texture.max_dimension!)
    col = _reset_scene()
    tmp_pack_4k = _write_solid_png(tex_dir / "T_TempPack4K_BC.png", 4096, 4096, (200, 90, 90))
    mat_p4 = _make_pbr_material("M_Packed4K", bc_path=tmp_pack_4k)
    for img in bpy.data.images:
        if img.filepath:
            img.pack()
    _make_clean_cube("SM_Packed4K", col, mat=mat_p4)
    _save(out_dir, "45_packed_texture_oversized_4k.blend")
    tmp_pack_4k.unlink(missing_ok=True)

    # 46. Valid UDIM TILED texture (tiles 1001 & 1002 exist on disk -> MUST NOT false-positive missing!)
    udim_1001 = _write_solid_png(tex_dir / "T_Hero_BC.1001.png", 1024, 1024, (120, 180, 120))
    _write_solid_png(tex_dir / "T_Hero_BC.1002.png", 1024, 1024, (140, 190, 120))
    col = _reset_scene()
    mat_udim = bpy.data.materials.new("M_UDIMValid")
    nt = mat_udim.node_tree
    tex_node = nt.nodes.new("ShaderNodeTexImage")
    img_u = bpy.data.images.load(str(udim_1001), check_existing=False)
    img_u.source = "TILED"
    img_u.filepath = "//textures/T_Hero_BC.<UDIM>.png"
    img_u.tiles.new(tile_number=1002)
    img_u.colorspace_settings.name = "sRGB"
    tex_node.image = img_u
    _make_clean_cube("SM_UDIMValid", col, mat=mat_udim)
    _save(out_dir, "46_udim_valid_tiles.blend")

    # 47. UDIM TILED texture with missing tile 1002 -> triggers texture.missing_files!
    udim_m_1001 = _write_solid_png(tex_dir / "T_MissingUdim_BC.1001.png", 1024, 1024, (120, 120, 180))
    col = _reset_scene()
    mat_udim_m = bpy.data.materials.new("M_UDIMMissing")
    nt = mat_udim_m.node_tree
    tex_node = nt.nodes.new("ShaderNodeTexImage")
    img_um = bpy.data.images.load(str(udim_m_1001), check_existing=False)
    img_um.source = "TILED"
    img_um.filepath = "//textures/T_MissingUdim_BC.<UDIM>.png"
    img_um.tiles.new(tile_number=1002)  # 1002 file intentionally absent!
    img_um.colorspace_settings.name = "sRGB"
    tex_node.image = img_um
    _make_clean_cube("SM_UDIMMissingTile", col, mat=mat_udim_m)
    _save(out_dir, "47_udim_missing_tile.blend")

    # 48. Valid External Linked Library
    col = _reset_scene()
    mat_lib = _make_pbr_material("M_LibMat", bc_path=tex_bc_1k)
    _make_clean_cube("SM_LinkedSource", col, mat=mat_lib)
    lib_source_path = _save(out_dir, "48_lib_source.blend")

    col = _reset_scene()
    with bpy.data.libraries.load(str(lib_source_path), link=True) as (data_from, data_to):
        data_to.objects = ["SM_LinkedSource"]
    for linked_obj in data_to.objects:
        if linked_obj is not None:
            col.objects.link(linked_obj)
    _save(out_dir, "48_linked_library_valid.blend")

    # 49. Broken / Missing External Linked Library
    col = _reset_scene()
    mat_lib2 = _make_pbr_material("M_LibMat2", bc_path=tex_bc_1k)
    _make_clean_cube("SM_GhostLibObj", col, mat=mat_lib2)
    temp_lib_path = _save(out_dir, "49_temp_deleted_lib.blend")

    col = _reset_scene()
    mat_local = _make_pbr_material("M_Local", bc_path=tex_bc_1k)
    _make_clean_cube("SM_HostMesh", col, mat=mat_local)
    with bpy.data.libraries.load(str(temp_lib_path), link=True) as (data_from, data_to):
        data_to.objects = ["SM_GhostLibObj"]
    for linked_obj in data_to.objects:
        if linked_obj is not None:
            col.objects.link(linked_obj)
    _save(out_dir, "49_linked_library_missing.blend")
    temp_lib_path.unlink(missing_ok=True)

    # 50. Complex Multi-Part Hierarchy + ShaderNodeGroup Master Material (TRUE NEGATIVE -> PASS!)
    col = _reset_scene()
    ng = bpy.data.node_groups.new("NG_MasterPBR", "ShaderNodeTree")
    ng_tex = ng.nodes.new("ShaderNodeTexImage")
    ng_img = bpy.data.images.load(str(tex_bc_1k), check_existing=True)
    ng_img.colorspace_settings.name = "sRGB"
    ng_tex.image = ng_img

    mat_complex = bpy.data.materials.new("M_TurretMaster")
    grp_node = mat_complex.node_tree.nodes.new("ShaderNodeGroup")
    grp_node.node_tree = ng

    base_p = _make_clean_cube("SM_TurretBase", col, size=2.0, with_uv=False, mat=mat_complex, bg_uid="turret-base")
    _assign_non_overlapping_cube_uv(base_p.data, "UVMap")
    _assign_non_overlapping_cube_uv(base_p.data, "LightmapUV")
    head_p = _make_clean_cube("SM_TurretHead", col, size=1.0, location=(0.0, 0.0, 1.5), with_uv=False, mat=mat_complex, bg_uid="turret-head")
    _assign_non_overlapping_cube_uv(head_p.data, "UVMap")
    _assign_non_overlapping_cube_uv(head_p.data, "LightmapUV")
    head_p.parent = base_p
    barrel_p = _make_clean_cube("SM_TurretBarrel", col, size=0.4, location=(0.8, 0.0, 0.0), with_uv=False, mat=mat_complex, bg_uid="turret-barrel")
    _assign_non_overlapping_cube_uv(barrel_p.data, "UVMap")
    _assign_non_overlapping_cube_uv(barrel_p.data, "LightmapUV")
    barrel_p.parent = head_p
    _make_clean_cube("UCX_TurretBase", col, size=2.2, with_uv=False, mat=None, bg_uid="turret-col")
    _save(out_dir, "50_complex_hierarchy_nodegroup.blend")

    # 51. Missing Texture hidden inside nested ShaderNodeGroup
    col = _reset_scene()
    ng_bad = bpy.data.node_groups.new("NG_BrokenPBR", "ShaderNodeTree")
    ng_bad_tex = ng_bad.nodes.new("ShaderNodeTexImage")
    bad_img = bpy.data.images.new("T_HiddenMissing_BC.png", width=64, height=64)
    bad_img.source = "FILE"
    bad_img.filepath = "//textures/T_HiddenMissing_BC.png"
    ng_bad_tex.image = bad_img

    mat_bad_ng = bpy.data.materials.new("M_BrokenGroup")
    grp_bad = mat_bad_ng.node_tree.nodes.new("ShaderNodeGroup")
    grp_bad.node_tree = ng_bad
    _make_clean_cube("SM_HiddenMissingTex", col, mat=mat_bad_ng)
    _save(out_dir, "51_nodegroup_hidden_missing_tex.blend")

    # 52. High-poly stress asset (5,120 tris, non-overlapping UV grid for overlap benchmark)
    col = _reset_scene()
    mat = _make_pbr_material("M_Stress", bc_path=tex_bc_1k)
    hp_mesh = bpy.data.meshes.new("SM_StressProp_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=50, y_segments=50, size=2.0)  # 5,000 tris
    uv = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for loop in f.loops:
            # Map [-2, 2] cleanly into [0.02, 0.98] without any overlap!
            u = (loop.vert.co.x + 2.0) / 4.0 * 0.96 + 0.02
            v = (loop.vert.co.y + 2.0) / 4.0 * 0.96 + 0.02
            loop[uv].uv = (u, v)
    bm.to_mesh(hp_mesh)
    bm.free()
    hp_obj = bpy.data.objects.new("SM_StressGrid", hp_mesh)
    hp_obj.data.materials.append(mat)
    col.objects.link(hp_obj)
    _save(out_dir, "52_highpoly_stress_clean.blend")

    # 53. v2 Modifier-Only Triangle Regression (same SM_Chest + bg_uid + unapplied SUBSURF level 2 -> 192 eval tris!)
    col = _reset_scene()
    mat_v1m = _make_pbr_material("M_Chest", bc_path=tex_bc_1k, n_path=tex_n_1k)
    chest_mod = _make_clean_cube("SM_Chest", col, size=2.0, mat=mat_v1m, bg_uid="chest-main-001")
    sm = chest_mod.modifiers.new("Subsurf", type="SUBSURF")
    sm.levels = 2
    sm.render_levels = 2
    _make_clean_cube("UCX_Chest", col, size=2.0, with_uv=False, mat=None, bg_uid="chest-col-001")
    _save(out_dir, "53_v2_modifier_regression.blend")


def main() -> int:
    args = _parse_args(sys.argv)
    generate_all(Path(args.out).resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

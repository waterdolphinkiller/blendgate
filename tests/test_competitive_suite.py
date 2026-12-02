"""End-to-end real Blender 5.3+ test suite for BlendGate 2026-2027 Competitive Capabilities:
1. Game Art Core QA: N-gons (+ R2 triangulate_ngons), Texel Density, UV Packing, Collision Convex Hull.
2. AI 3D Intake QA (ai-3d-intake): Floating Debris Fragments, UV Island Fragmentation, Albedo Lighting Pollution.
3. Skeletal Mesh & Rigging QA (unreal-skeletal-mesh): Bone Influences >4, Unweighted Verts, Unnormalized Weights,
   Armature Integrity, and R2 Skin Weight Auto-Repair round-trip.
4. OpenUSD Adapter (.usdc/.usda) over Warm Blender Worker Pool + optional usdchecker bridge.
5. Blender N-Panel Addon `blendgate.select_finding_elements` real Edit Mode geometry selection.
6. PR/MR Markdown Comments + Slack / Discord / Feishu / WeCom Webhook payloads & `blendgate notify` CLI.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from blendgate.bridges import (
    SUPPORTED_PROVIDERS,
    build_webhook_payload,
    format_pr_comment_markdown,
)
from blendgate.cli import app
from blendgate.core.scanner import scan_asset
from blendgate.core.worker_pool import BlenderWorkerPool
from blendgate.discovery import discover_blender
from blendgate.exit_codes import ExitCode
from blendgate.repairs import apply_with_rescan
from tests.test_gltf_adapter import _build_glb

BLENDER_BIN = discover_blender()
ADDON_PATH = Path(__file__).resolve().parent.parent / "addons" / "blendgate_panel" / "__init__.py"


# ---------------------------------------------------------------------------
# 1. Pure-Python Tests: PR Comment + Slack / Discord / Feishu / WeCom Webhooks
# ---------------------------------------------------------------------------


def test_pr_comment_and_all_team_webhooks_cli(tmp_path: Path):
    glb = _build_glb(tmp_path / "badProp.glb", node_name="badProp", scale=[2.0, 2.0, 2.0], uvs=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)])
    scan_res = scan_asset(glb, "unreal-static-prop")
    report_json = tmp_path / "scan.json"
    report_json.write_text(json.dumps(scan_res, indent=2), encoding="utf-8")

    # EN & ZH PR Comments
    md_en = format_pr_comment_markdown(scan_res, report_url="https://ci.studio.local/report.html", lang="en")
    md_zh = format_pr_comment_markdown(scan_res, report_url="https://ci.studio.local/report.html", lang="zh")
    assert "❌ FAIL" in md_en
    assert "naming.object_regex" in md_en
    assert "查看完整 HTML 验收报告" in md_zh

    # All 4 webhook providers build valid schemas
    for prov in SUPPORTED_PROVIDERS:
        payload = build_webhook_payload(scan_res, prov, report_url="https://ci.studio.local/report.html", lang="zh")
        assert isinstance(payload, dict)
        if prov == "slack":
            assert "blocks" in payload
        elif prov == "discord":
            assert "embeds" in payload and payload["embeds"][0]["color"] == 0xEF4444
        elif prov == "feishu":
            assert payload["msg_type"] == "interactive"
            assert payload["card"]["header"]["template"] == "red"
        elif prov == "wecom":
            assert payload["msgtype"] == "markdown"

    # CLI `blendgate notify` dry-run and PR comment modes
    runner = CliRunner()
    r_pr = runner.invoke(app, ["notify", str(report_json), "--pr-comment", "--lang", "zh"])
    assert r_pr.exit_code == int(ExitCode.PASS)
    assert "关键缺陷列表" in r_pr.stdout

    r_feishu = runner.invoke(app, ["notify", str(report_json), "--provider", "feishu", "--dry-run"])
    assert r_feishu.exit_code == int(ExitCode.PASS)
    parsed = json.loads(r_feishu.stdout)
    assert parsed["msg_type"] == "interactive"


# ---------------------------------------------------------------------------
# 2. Real Blender 5.3+ Fixture Generator for All New Capabilities
# ---------------------------------------------------------------------------


def _generate_competitive_fixtures(out_dir: Path) -> dict[str, Path]:
    assert BLENDER_BIN is not None
    out_dir.mkdir(parents=True, exist_ok=True)
    gen_py = out_dir / "_gen_comp.py"
    gen_py.write_text(
        '''import sys, struct, zlib
from pathlib import Path
import bmesh, bpy

out_dir = Path(sys.argv[sys.argv.index("--") + 1])

def write_png(path: Path, width: int, height: int, rgb_fn):
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            r, g, b = rgb_fn(x, y, width, height)
            rows.extend((r, g, b))
    idat = zlib.compress(bytes(rows), level=1)
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    path.write_bytes(b"\\x89PNG\\r\\n\\x1a\\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))

def reset_export():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 1.0
    col = bpy.data.collections.new("EXPORT")
    bpy.context.scene.collection.children.link(col)
    return col

def move_to_col(obj, col):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)

def add_mat_with_image(obj, img_path: Path | None = None, mat_name: str = "M_Mat"):
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    if img_path is not None:
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        img = bpy.data.images.load(str(img_path))
        img.colorspace_settings.name = "sRGB"
        tex_node.image = img
        if bsdf:
            nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
    obj.data.materials.append(mat)

# Pre-create clean matte albedo and lighting-polluted albedo PNGs
tex_dir = out_dir / "textures"
tex_dir.mkdir(parents=True, exist_ok=True)
clean_bc = tex_dir / "T_Clean_BC.png"
polluted_bc = tex_dir / "T_Polluted_BC.png"
write_png(clean_bc, 64, 64, lambda x, y, w, h: (128, 130, 125))
write_png(polluted_bc, 64, 64, lambda x, y, w, h: (2, 2, 2) if x < w // 3 else ((254, 254, 254) if x > 2 * w // 3 else (120, 120, 120)))

# 1. N-gon cylinder (2 16-vert N-gon endcaps) -> testable + R2 auto-repairable!
col = reset_export()
bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.5, depth=1.0, end_fill_type="NGON")
cyl = bpy.context.active_object
cyl.name = "SM_NgonCyl"
move_to_col(cyl, col)
add_mat_with_image(cyl, clean_bc)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "01_ngon_cyl.blend"))

# 2. Shrunken UV cube (fails Texel Density min & UV Packing Efficiency)
col = reset_export()
bpy.ops.mesh.primitive_cube_add(size=2.0)
tiny_uv = bpy.context.active_object
tiny_uv.name = "SM_TinyUV"
move_to_col(tiny_uv, col)
uv_layer = tiny_uv.data.uv_layers.active
for loop in uv_layer.data:
    loop.uv = (loop.uv.x * 0.05 + 0.1, loop.uv.y * 0.05 + 0.1)
add_mat_with_image(tiny_uv, clean_bc)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "02_tiny_uv_td.blend"))

# 3. Collision proxies: clean convex box vs concave L-shape collider
col = reset_export()
bpy.ops.mesh.primitive_cube_add(size=1.0)
box_col = bpy.context.active_object
box_col.name = "UCX_CleanBox"
move_to_col(box_col, col)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "03_collider_convex.blend"))

col = reset_export()
# Build a closed watertight concave L-shaped extruded prism (clearly non-convex!)
bm = bmesh.new()
# 2D L-shape polygon in XY extruded along Z
pts_2d = [(0, 0), (2, 0), (2, 1), (1, 1), (1, 2), (0, 2)]
v_bot = [bm.verts.new((x, y, 0.0)) for x, y in pts_2d]
v_top = [bm.verts.new((x, y, 1.0)) for x, y in pts_2d]
bm.faces.new(list(reversed(v_bot)))
bm.faces.new(v_top)
n = len(pts_2d)
for i in range(n):
    j = (i + 1) % n
    bm.faces.new((v_bot[i], v_bot[j], v_top[j], v_top[i]))
bmesh.ops.triangulate(bm, faces=list(bm.faces))
bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
mesh_l = bpy.data.meshes.new("UCX_ConcaveL")
bm.to_mesh(mesh_l)
bm.free()
obj_l = bpy.data.objects.new("UCX_ConcaveL", mesh_l)
col.objects.link(obj_l)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "04_collider_concave.blend"))

# 4. AI 3D Dirty Intake: main sphere + 3 floating tiny debris cubes + shattered UV soup + polluted Albedo!
col = reset_export()
bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=10, radius=1.0)
ai_obj = bpy.context.active_object
ai_obj.name = "SM_AiDirtyProp"
# Add 3 floating micro-cubes merged into same mesh
debris = []
for i in range(3):
    bpy.ops.mesh.primitive_cube_add(size=0.04, location=(2.0 + i * 0.2, 0.0, 0.0))
    debris.append(bpy.context.active_object)
bpy.ops.object.select_all(action="DESELECT")
ai_obj.select_set(True)
for d in debris:
    d.select_set(True)
bpy.context.view_layer.objects.active = ai_obj
bpy.ops.object.join()
move_to_col(ai_obj, col)
# Shatter UV into disconnected per-face micro-islands (1 island per face!)
uv_l = ai_obj.data.uv_layers.active
n_p = len(ai_obj.data.polygons)
grid_n = 20
for fi, poly in enumerate(ai_obj.data.polygons):
    gx = (fi % grid_n) / grid_n
    gy = ((fi // grid_n) % grid_n) / grid_n
    step = 0.6 / grid_n
    offsets = [(0.0, 0.0), (step, 0.0), (step, step), (0.0, step)]
    for li, loop_idx in enumerate(poly.loop_indices):
        ox, oy = offsets[li % 4]
        uv_l.data[loop_idx].uv = (gx + ox, gy + oy)
add_mat_with_image(ai_obj, polluted_bc, mat_name="M_AiDirty")
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "05_ai_3d_dirty.blend"))

# 5. Clean Skeletal Mesh (single root, <=4 influences, normalized, all weighted)
def build_rigged_blend(filepath: Path, *, bad_influences=False, add_unweighted=False, bad_norm=False, extra_root=False):
    col = reset_export()
    bpy.ops.object.armature_add(enter_editmode=True, location=(0, 0, 0))
    arm_obj = bpy.context.active_object
    arm_obj.name = "SK_Rig"
    eb = arm_obj.data.edit_bones
    root = eb[0]
    root.name = "root"
    root.head = (0, 0, 0)
    root.tail = (0, 0, 0.5)
    prev = root
    bone_names = ["root"]
    for i in range(1, 7):
        b = eb.new(f"spine_{i:02d}")
        b.head = (0, 0, i * 0.5)
        b.tail = (0, 0, (i + 1) * 0.5)
        b.parent = prev
        prev = b
        bone_names.append(b.name)
    if extra_root:
        b2 = eb.new("orphan_root")
        b2.head = (1, 0, 0)
        b2.tail = (1, 0, 0.5)
    bpy.ops.object.mode_set(mode="OBJECT")
    move_to_col(arm_obj, col)

    bpy.ops.mesh.primitive_cube_add(size=1.0)
    mesh_obj = bpy.context.active_object
    mesh_obj.name = "SK_HeroMesh"
    move_to_col(mesh_obj, col)
    add_mat_with_image(mesh_obj, clean_bc)
    mod = mesh_obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = arm_obj

    vgs = [mesh_obj.vertex_groups.new(name=bn) for bn in bone_names]
    for v in mesh_obj.data.vertices:
        if add_unweighted and v.index == 0:
            continue  # leave vertex 0 unweighted!
        if bad_influences and v.index == 1:
            # 6 bone influences > 4!
            for bi in range(6):
                vgs[bi].add([v.index], 0.25 if bad_norm else (1.0 / 6.0), "REPLACE")
        elif bad_norm and v.index == 2:
            vgs[0].add([v.index], 0.9, "REPLACE")
            vgs[1].add([v.index], 0.9, "REPLACE")
        else:
            vgs[0].add([v.index], 0.6, "REPLACE")
            vgs[1].add([v.index], 0.4, "REPLACE")
    bpy.ops.wm.save_as_mainfile(filepath=str(filepath))

build_rigged_blend(out_dir / "06_rig_clean.blend")
build_rigged_blend(out_dir / "07_rig_flawed.blend", bad_influences=True, add_unweighted=True, bad_norm=True, extra_root=True)
build_rigged_blend(out_dir / "08_rig_r2_repairable.blend", bad_influences=True, add_unweighted=False, bad_norm=True, extra_root=False)

# 6. OpenUSD exports (.usdc clean + bad scale) directly via Blender 5.3 native USD exporter!
col = reset_export()
bpy.ops.mesh.primitive_cube_add(size=1.0)
u_ok = bpy.context.active_object
u_ok.name = "SM_UsdClean"
u_ok.data.name = "SM_UsdClean"
move_to_col(u_ok, col)
add_mat_with_image(u_ok, clean_bc)
bpy.ops.wm.usd_export(filepath=str(out_dir / "09_clean.usdc"))

col = reset_export()
bpy.ops.mesh.primitive_cube_add(size=1.0)
u_bad = bpy.context.active_object
u_bad.name = "SM_UsdBadScale"
u_bad.data.name = "SM_UsdBadScale"
u_bad.scale = (2.5, 2.5, 2.5)
move_to_col(u_bad, col)
add_mat_with_image(u_bad, clean_bc)
bpy.ops.wm.usd_export(filepath=str(out_dir / "10_bad_scale.usdc"))
''',
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["BLENDER_USER_CONFIG"] = str(out_dir / "_bcfg")
    env["BLENDER_USER_CACHE"] = str(out_dir / "_bcache")
    env["BLENDER_USER_EXTENSIONS"] = str(out_dir / "_bext")
    proc = subprocess.run(
        [
            str(BLENDER_BIN),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(gen_py),
            "--",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"Competitive fixture generation failed:\n{proc.stdout}\n{proc.stderr}"
    return {
        "ngon_cyl": out_dir / "01_ngon_cyl.blend",
        "tiny_uv": out_dir / "02_tiny_uv_td.blend",
        "col_convex": out_dir / "03_collider_convex.blend",
        "col_concave": out_dir / "04_collider_concave.blend",
        "ai_dirty": out_dir / "05_ai_3d_dirty.blend",
        "rig_clean": out_dir / "06_rig_clean.blend",
        "rig_flawed": out_dir / "07_rig_flawed.blend",
        "rig_r2": out_dir / "08_rig_r2_repairable.blend",
        "usd_clean": out_dir / "09_clean.usdc",
        "usd_bad": out_dir / "10_bad_scale.usdc",
    }


@pytest.mark.blender
def test_competitive_suite_real_blender_end_to_end(tmp_path: Path):
    if BLENDER_BIN is None:
        pytest.skip("Blender executable not found on host.")

    fx = _generate_competitive_fixtures(tmp_path / "fx")

    game_art_policy = tmp_path / "game-art-strict.yaml"
    game_art_policy.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: game-art-strict
  name: Game Art Strict (TD + N-gon + Convex Collider)
rules:
  geometry.ngons:
    enabled: true
    severity: error
    max_ngons: 0
  uv.texel_density:
    enabled: true
    severity: error
    reference_texture_size: 1024
    min_px_per_cm: 2.0
    max_variance_ratio: 2.5
  uv.packing_efficiency:
    enabled: true
    severity: error
    min_coverage: 0.35
  collision.convex_hull:
    enabled: true
    severity: error
    max_vertices: 256
    max_triangles: 512
    concavity_tolerance: 0.005
""",
        encoding="utf-8",
    )

    with BlenderWorkerPool(BLENDER_BIN, max_workers=1) as pool:
        # 1. N-gons detection + element-level face_indices evidence
        r_ngon = scan_asset(fx["ngon_cyl"], game_art_policy, worker_pool=pool)
        ngon_findings = [f for f in r_ngon["findings"] if f["rule_id"] == "geometry.ngons"]
        assert len(ngon_findings) == 1
        assert ngon_findings[0]["observed"]["ngon_faces"] == 2
        elem_ev = [e for e in ngon_findings[0]["evidence"] if e.get("type") == "mesh_elements"]
        assert len(elem_ev) == 1 and elem_ev[0]["key"] == "face_indices" and len(elem_ev[0]["value"]) == 2

        # 2. Texel Density & UV Packing Efficiency failure on tiny shrunken UV
        r_td = scan_asset(fx["tiny_uv"], game_art_policy, worker_pool=pool)
        td_ids = {f["rule_id"] for f in r_td["findings"]}
        assert "uv.texel_density" in td_ids
        assert "uv.packing_efficiency" in td_ids

        # 3. Collision Convex Hull: clean box passes, concave L-shape fails with concavity_violation
        r_col_ok = scan_asset(fx["col_convex"], game_art_policy, worker_pool=pool)
        assert not any(f["rule_id"] == "collision.convex_hull" for f in r_col_ok["findings"])

        r_col_bad = scan_asset(fx["col_concave"], game_art_policy, worker_pool=pool)
        col_f = [f for f in r_col_bad["findings"] if f["rule_id"] == "collision.convex_hull"]
        assert len(col_f) == 1
        assert "concavity_violation" in col_f[0]["observed"]

        # 4. AI 3D Intake Profile (`ai-3d-intake`): catches fragments + UV soup + Albedo pollution!
        r_ai = scan_asset(fx["ai_dirty"], "ai-3d-intake", worker_pool=pool)
        assert r_ai["status"] == "fail"
        ai_ids = {f["rule_id"] for f in r_ai["findings"]}
        assert "geometry.floating_fragments" in ai_ids
        assert "uv.island_fragmentation" in ai_ids
        assert "texture.albedo_lighting_pollution" in ai_ids

        # 5. Skeletal Mesh & Rigging (`unreal-skeletal-mesh`): clean passes, flawed catches all 4 rig rules!
        r_rig_ok = scan_asset(fx["rig_clean"], "unreal-skeletal-mesh", worker_pool=pool)
        assert r_rig_ok["status"] == "pass", f"Clean rig unexpectedly failed: {r_rig_ok['findings']}"

        r_rig_bad = scan_asset(fx["rig_flawed"], "unreal-skeletal-mesh", worker_pool=pool)
        assert r_rig_bad["status"] == "fail"
        rig_ids = {f["rule_id"] for f in r_rig_bad["findings"]}
        assert "rig.max_bone_influences" in rig_ids
        assert "rig.unweighted_vertices" in rig_ids
        assert "rig.unnormalized_weights" in rig_ids
        assert "rig.armature_integrity" in rig_ids

        # 6. OpenUSD Adapter (.usdc) via Warm Blender Worker Pool!
        r_usd_ok = scan_asset(fx["usd_clean"], "unreal-static-prop", worker_pool=pool)
        assert r_usd_ok["adapter"] == "usd"
        assert r_usd_ok["status"] == "pass", f"Clean USD failed: {r_usd_ok['findings']}"

        r_usd_bad = scan_asset(fx["usd_bad"], "unreal-static-prop", worker_pool=pool)
        assert r_usd_bad["adapter"] == "usd"
        assert r_usd_bad["status"] == "fail"
        assert any(f["rule_id"] == "transform.unapplied_scale" for f in r_usd_bad["findings"])

    # 7. R2 Auto-Repair round-trip: `triangulate_ngons` fixes 01_ngon_cyl.blend cleanly!
    ngon_copy = fx["ngon_cyl"].parent / "ngon_repair.blend"
    ngon_copy.write_bytes(fx["ngon_cyl"].read_bytes())
    ngon_only_pol = tmp_path / "ngon-only.yaml"
    ngon_only_pol.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: ngon-only
  name: N-gon Only
rules:
  geometry.ngons:
    enabled: true
    severity: error
    max_ngons: 0
""",
        encoding="utf-8",
    )
    rep_ngon = apply_with_rescan(ngon_copy, ngon_only_pol, approved=True, blender_bin=BLENDER_BIN)
    assert rep_ngon["status"] == "pass", f"N-gon repair failed: {rep_ngon}"
    assert rep_ngon["post_scan"]["inventory"][0]["ngon_faces"] == 0

    # 8. R2 Auto-Repair round-trip: `limit_bone_influences` + `normalize_skin_weights` fixes skeletal rig!
    rig_copy = fx["rig_r2"].parent / "rig_repair.blend"
    rig_copy.write_bytes(fx["rig_r2"].read_bytes())
    rep_rig = apply_with_rescan(rig_copy, "unreal-skeletal-mesh", approved=True, blender_bin=BLENDER_BIN)
    assert rep_rig["status"] == "pass", f"Rig repair failed: {rep_rig}"
    assert rep_rig["post_scan"]["summary"]["errors"] == 0
    assert rep_rig["post_scan"]["summary"]["warnings"] == 0

    # 9. Real Blender 5.3 N-Panel Addon test: `blendgate.select_finding_elements` selects exact N-gon faces in Edit Mode!
    addon_test_py = tmp_path / "_test_npanel_select.py"
    ngon_indices_json = json.dumps(elem_ev[0]["value"])
    addon_test_py.write_text(
        f'''import importlib.util, json, bmesh, bpy
spec = importlib.util.spec_from_file_location("blendgate_panel", {str(ADDON_PATH)!r})
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.register()

bpy.ops.wm.open_mainfile(filepath={str(fx["ngon_cyl"])!r}, load_ui=False, use_scripts=False)
props = bpy.context.scene.blendgate_settings
item = props.findings.add()
item.severity = "error"
item.status = "fail"
item.rule_id = "geometry.ngons"
item.object_path = "EXPORT/SM_NgonCyl"
item.object_name = "SM_NgonCyl"
item.summary = "2 N-gons"
item.element_kind = "face_indices"
item.element_indices_json = {ngon_indices_json!r}
item.element_count = 2
props.active_finding_index = 0

res = bpy.ops.blendgate.select_finding_elements()
assert "FINISHED" in res, f"Operator returned {{res}}"
assert bpy.context.mode == "EDIT_MESH", f"Expected EDIT_MESH, got {{bpy.context.mode}}"
bm = bmesh.from_edit_mesh(bpy.context.active_object.data)
bm.faces.ensure_lookup_table()
selected_faces = [f.index for f in bm.faces if f.select]
assert len(selected_faces) == 2, f"Expected 2 selected N-gon faces, got {{selected_faces}}"
assert all(len(bm.faces[i].verts) == 16 for i in selected_faces)
mod.unregister()
print("NPANEL_SELECT_OK", selected_faces)
''',
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["BLENDER_USER_CONFIG"] = str(tmp_path / "_acfg")
    env["BLENDER_USER_CACHE"] = str(tmp_path / "_acache")
    env["BLENDER_USER_EXTENSIONS"] = str(tmp_path / "_aext")
    proc_addon = subprocess.run(
        [
            str(BLENDER_BIN),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(addon_test_py),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )
    assert proc_addon.returncode == 0, f"N-Panel test failed:\n{proc_addon.stdout}\n{proc_addon.stderr}"
    assert "NPANEL_SELECT_OK" in proc_addon.stdout

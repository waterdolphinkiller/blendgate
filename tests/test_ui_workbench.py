"""End-to-end automated tests for BlendGate Local Studio Workbench (`blendgate ui`) & N-Panel v0.3.0.

Verifies every single Workbench API endpoint in-process (zero socket dependency), drag-and-drop
base64 upload, JSON/HTML/SARIF/PR export, baseline creation, v1-vs-v2 direct model comparison,
R2 repair plan + approved apply + download, VLM dry-run rubric, `.blendgate.yaml` generator,
and Blender 5.3 N-Panel v0.3.0 registration.
"""

from __future__ import annotations

import base64
import json
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest

from blendgate.discovery import discover_blender
from blendgate.ui.server import WorkbenchApp, WorkbenchState


def _app_get(app: WorkbenchApp, path: str) -> tuple[int, bytes, str]:
    st, ctype, _hdrs, body = app.handle_request("GET", path)
    return (st, body, ctype)


def _app_post_json(app: WorkbenchApp, path: str, body: dict[str, Any]) -> dict[str, Any]:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    st, _ctype, _hdrs, resp_bytes = app.handle_request("POST", path, raw)
    assert st == 200, f"POST {path} returned {st}: {resp_bytes.decode('utf-8', errors='replace')}"
    return json.loads(resp_bytes.decode("utf-8"))


def _make_simple_glb_bytes(name: str = "SM_Box", mat_name: str = "M_Box", scale: list[float] | None = None) -> bytes:
    pos_raw = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    uv_raw = struct.pack("<6f", 0.05, 0.05, 0.95, 0.05, 0.05, 0.95)
    idx_raw = struct.pack("<3H", 0, 1, 2)
    buf = bytearray()

    def _add(b: bytes) -> tuple[int, int]:
        while len(buf) % 4 != 0:
            buf.append(0)
        off = len(buf)
        buf.extend(b)
        return (off, len(b))

    p_off, p_len = _add(pos_raw)
    u_off, u_len = _add(uv_raw)
    i_off, i_len = _add(idx_raw)

    node: dict[str, Any] = {"name": name, "mesh": 0}
    if scale is not None:
        node["scale"] = scale

    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [node],
        "meshes": [
            {
                "name": name,
                "primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}],
            }
        ],
        "materials": [{"name": mat_name}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": 3, "min": [0, 0, 0], "max": [1, 1, 0]},
            {"bufferView": 1, "componentType": 5126, "type": "VEC2", "count": 3},
            {"bufferView": 2, "componentType": 5123, "type": "SCALAR", "count": 3},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": p_off, "byteLength": p_len},
            {"buffer": 0, "byteOffset": u_off, "byteLength": u_len},
            {"buffer": 0, "byteOffset": i_off, "byteLength": i_len},
        ],
        "buffers": [{"byteLength": len(buf)}],
    }
    jb = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    while len(jb) % 4 != 0:
        jb += b" "
    while len(buf) % 4 != 0:
        buf.append(0)
    total = 12 + 8 + len(jb) + 8 + len(buf)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<II", len(jb), 0x4E4F534A)
        + jb
        + struct.pack("<II", len(buf), 0x004E4942)
        + bytes(buf)
    )


def _make_clean_ply_bytes() -> bytes:
    header = (
        "ply\nformat binary_little_endian 1.0\nelement vertex 10\n"
        "property float x\nproperty float y\nproperty float z\n"
        "property float opacity\nproperty float scale_0\nproperty float scale_1\nproperty float scale_2\n"
        "end_header\n"
    ).encode("ascii")
    body = b"".join(struct.pack("<fffffff", i * 0.05, 0.0, 0.0, 2.5, -3.0, -3.0, -3.0) for i in range(10))
    return header + body


def test_workbench_all_api_endpoints_and_exports(tmp_path: Path) -> None:
    state = WorkbenchState(workspace_dir=tmp_path)
    app = WorkbenchApp(state)

    try:
        # 1. Root HTML serves clean zero-AI-look workbench
        code, raw_html, ctype = _app_get(app, "/")
        assert code == 200
        assert "text/html" in ctype
        html_str = raw_html.decode("utf-8")
        assert "BlendGate Studio Workbench" in html_str
        for btn_id in (
            "btn-scan-run",
            "btn-batch-run",
            "btn-repair-plan",
            "btn-cmp-run",
            "btn-judge-dry",
            "btn-init-gen",
            "btn-doctor-refresh",
        ):
            assert btn_id in html_str

        # 2. Health, Doctor, Profiles (14), Profile Detail, Rules (55)
        st_d, raw_doc, _ = _app_get(app, "/api/doctor")
        assert st_d == 200 and json.loads(raw_doc.decode("utf-8"))["ok"] is True

        st_p, raw_profs, _ = _app_get(app, "/api/profiles")
        assert st_p == 200 and len(json.loads(raw_profs.decode("utf-8"))["profiles"]) >= 14

        st_pd, raw_pdet, _ = _app_get(app, "/api/profiles/unreal-nanite-asset")
        pdet = json.loads(raw_pdet.decode("utf-8"))
        assert st_pd == 200 and pdet["policy_id"] == "unreal-nanite-asset" and "material.max_slots" in pdet["yaml"]

        st_r, raw_rules, _ = _app_get(app, "/api/rules")
        assert st_r == 200 and json.loads(raw_rules.decode("utf-8"))["total_rules"] >= 55

        # 3. Single Scan via drag-drop base64 GLB + JSON / HTML / SARIF / PR exports + Baseline
        glb_ok = _make_simple_glb_bytes("SM_WebCube", "M_WebCube")
        glb_bad = _make_simple_glb_bytes("SM_WebCube", "M_WebCube", scale=[2.0, 2.0, 2.0])
        scan_resp = _app_post_json(
            app,
            "/api/scan",
            {
                "filename": "SM_WebCube.glb",
                "file_b64": base64.b64encode(glb_ok).decode("ascii"),
                "profile": "generic-static-prop",
            },
        )
        assert scan_resp["ok"] is True and scan_resp["result"]["status"] == "pass"
        rep_id = scan_resp["report_id"]

        for fmt, expected_marker in (
            ("json", b'"status": "pass"'),
            ("html", b"BlendGate"),
            ("sarif", b'"version": "2.1.0"'),
        ):
            st, body, _ = _app_get(app, f"/api/reports/{rep_id}/{fmt}?lang=zh")
            assert st == 200 and expected_marker in body

        _, pr_raw, _ = _app_get(app, f"/api/reports/{rep_id}/pr?lang=zh")
        assert "PASS" in json.loads(pr_raw.decode("utf-8"))["markdown"]

        base_resp = _app_post_json(
            app,
            "/api/baseline/create",
            {"upload_id": scan_resp["upload_id"], "profile": "generic-static-prop"},
        )
        st_b, base_bytes, _ = _app_get(app, f"/api/artifacts/{base_resp['baseline_artifact_id']}")
        assert st_b == 200 and b'"totals"' in base_bytes

        # 4. Multi-file Batch Audit (GLB + 3DGS PLY)
        batch_resp = _app_post_json(
            app,
            "/api/batch",
            {
                "profile": "generic-static-prop",
                "files": [
                    {"filename": "SM_WebCube.glb", "file_b64": base64.b64encode(glb_ok).decode("ascii")},
                    {"filename": "SM_BadScale.glb", "file_b64": base64.b64encode(glb_bad).decode("ascii")},
                    {"filename": "scan.ply", "file_b64": base64.b64encode(_make_clean_ply_bytes()).decode("ascii")},
                ],
            },
        )
        assert batch_resp["ok"] is True and batch_resp["result"]["summary"]["total_assets"] == 3
        st_bh, b_html, _ = _app_get(app, f"/api/reports/{batch_resp['report_id']}/html?lang=en")
        assert st_bh == 200 and b"SM_BadScale.glb" in b_html

        # 5. Version Diff directly comparing two uploaded 3D GLB files (v1 vs v2)!
        cmp_resp = _app_post_json(
            app,
            "/api/compare",
            {
                "baseline_filename": "v1.glb",
                "baseline_b64": base64.b64encode(glb_ok).decode("ascii"),
                "candidate_filename": "v2.glb",
                "candidate_b64": base64.b64encode(glb_ok).decode("ascii"),
                "profile": "generic-static-prop",
            },
        )
        assert cmp_resp["ok"] is True and cmp_resp["result"]["status"] == "pass"
        st_ch, cmp_html, _ = _app_get(app, f"/api/reports/{cmp_resp['report_id']}/html?lang=zh")
        assert st_ch == 200 and b"BlendGate" in cmp_html

        # 6. .blendgate.yaml Studio Config Generator
        init_resp = _app_post_json(app, "/api/init-config", {"preset": "nanite"})
        assert "unreal-nanite-asset" in init_resp["yaml"] and "splats/**" in init_resp["yaml"]
    finally:
        state.cleanup()


@pytest.mark.blender
def test_workbench_real_blender_repair_vlm_dryrun_and_npanel_v3(tmp_path: Path) -> None:
    blender_bin = discover_blender()
    if blender_bin is None:
        pytest.skip("Blender executable not available")

    bad_blend = tmp_path / "SM_ScaleFix.blend"
    gen = tmp_path / "gen.py"
    gen.write_text(
        f"""
import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
col = bpy.data.collections.new("EXPORT")
bpy.context.scene.collection.children.link(col)
bpy.ops.mesh.primitive_cube_add(size=1.0)
obj = bpy.context.active_object
obj.name = "SM_ScaleFix"
for c in list(obj.users_collection):
    c.objects.unlink(obj)
col.objects.link(obj)
obj.scale = (2.0, 2.0, 2.0)
m = bpy.data.materials.new("M_ScaleFix")
obj.data.materials.append(m)
bpy.ops.wm.save_as_mainfile(filepath=r"{str(bad_blend)}")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [str(blender_bin), "--background", "--factory-startup", "--python", str(gen)],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    state = WorkbenchState(blender_bin=blender_bin, workspace_dir=tmp_path)
    app = WorkbenchApp(state)

    try:
        # 1. Repair Plan (Dry-Run) via upload
        plan_resp = _app_post_json(
            app,
            "/api/repair/plan",
            {
                "filename": "SM_ScaleFix.blend",
                "file_b64": base64.b64encode(bad_blend.read_bytes()).decode("ascii"),
                "profile": "unreal-static-prop",
            },
        )
        assert plan_resp["plan"]["auto_fixable_count"] >= 1

        # 2. Apply Approved R2 Repair & download repaired .blend
        apply_resp = _app_post_json(
            app,
            "/api/repair/apply",
            {"upload_id": plan_resp["upload_id"], "profile": "unreal-static-prop", "approved": True},
        )
        assert apply_resp["result"]["status"] == "pass"
        assert apply_resp["result"]["post_scan"]["summary"]["errors"] == 0
        st_f, rep_bytes, _ = _app_get(app, f"/api/artifacts/{apply_resp['repaired_artifact_id']}")
        assert st_f == 200 and (
            rep_bytes[:7] == b"BLENDER" or rep_bytes[:4] == b"\x28\xb5\x2f\xfd" or rep_bytes[:2] == b"\x1f\x8b"
        )

        # 3. VLM Judge Dry-Run with real Blender 5.3.0 4-view turntable renders!
        judge_resp = _app_post_json(
            app,
            "/api/judge",
            {
                "asset_path": str(bad_blend),
                "provider": "gemini",
                "prompt": "Stylized metal crate",
                "dry_run": True,
            },
        )
        assert judge_resp["ok"] is True
        assert judge_resp["vlm_result"]["dry_run"] is True
        assert len(judge_resp["thumbnails"]) == 4
    finally:
        state.cleanup()

    # 4. Verify upgraded Blender N-Panel addon v0.3.0 registers cleanly in real Blender 5.3.0
    addon_path = Path(__file__).resolve().parents[1] / "addons" / "blendgate_panel" / "__init__.py"
    check_script = tmp_path / "check_addon_v3.py"
    check_script.write_text(
        f"""
import importlib.util
import bpy

spec = importlib.util.spec_from_file_location("blendgate_panel", r"{str(addon_path)}")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.register()
assert hasattr(bpy.types.Scene, "blendgate_settings")
assert hasattr(bpy.ops.blendgate, "run_check")
assert hasattr(bpy.ops.blendgate, "select_finding_object")
assert hasattr(bpy.ops.blendgate, "select_finding_elements")
assert hasattr(bpy.ops.blendgate, "preview_repair_plan")
assert hasattr(bpy.ops.blendgate, "apply_safe_repair")
assert hasattr(bpy.ops.blendgate, "open_workbench")
assert hasattr(bpy.ops.blendgate, "open_html_report")
mod.unregister()
print("NPANEL_V3_OK")
""",
        encoding="utf-8",
    )
    aproc = subprocess.run(
        [str(blender_bin), "--background", "--factory-startup", "--python", str(check_script)],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert aproc.returncode == 0 and "NPANEL_V3_OK" in aproc.stdout, aproc.stderr

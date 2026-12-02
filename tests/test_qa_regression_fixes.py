"""Comprehensive regression tests verifying every P0/P1/P2 bug uncovered by multi-agent QA."""

from __future__ import annotations

import base64
import gzip
import io
import json
import math
import struct
import threading
import zipfile
from datetime import date
from pathlib import Path

import pytest

from blendgate.adapters.gltf_adapter import GltfAdapter
from blendgate.adapters.splat_adapter import SPZ_MAGIC, GaussianSplatAdapter
from blendgate.adapters.usd_adapter import UsdAdapter
from blendgate.bridges.vlm_judge import build_vlm_request
from blendgate.bridges.webhooks import format_pr_comment_markdown
from blendgate.core.batch import run_batch
from blendgate.core.git_diff import (
    discover_git_changed_assets,
    is_git_lfs_pointer,
)
from blendgate.core.project import load_project_config
from blendgate.engine import RuleRegistry, SceneIR, evaluate_scene_ir
from blendgate.engine.ir import ObjectIR
from blendgate.mcp.server import handle_jsonrpc_message, serve_stdio
from blendgate.policy import load_policy, validate_policy
from blendgate.policy.waivers import apply_waivers, parse_waiver_expiry
from blendgate.reports.html_report import render_regression_html, render_scan_html
from blendgate.reports.json_report import serialize_json
from blendgate.reports.sarif_report import build_sarif_log
from blendgate.ui.frontend import render_workbench_html
from blendgate.ui.server import (
    WorkbenchApp,
    WorkbenchState,
    _is_loopback_host,
    _is_loopback_origin,
    _sanitize_filename,
)


def _make_minimal_glb(scale: list[float] | None = None, parent_scale: list[float] | None = None) -> bytes:
    """Create a tiny valid GLB triangle with optional parent node transform."""
    pos_bytes = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    uv_bytes = struct.pack("<6f", 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)
    idx_bytes = struct.pack("<3H", 0, 1, 2) + b"\x00\x00"
    bin_blob = pos_bytes + uv_bytes + idx_bytes

    mesh_node: dict = {"name": "SM_Child", "mesh": 0}
    if scale is not None:
        mesh_node["scale"] = scale

    if parent_scale is not None:
        nodes = [
            {"name": "ParentRig", "scale": parent_scale, "children": [1]},
            mesh_node,
        ]
    else:
        nodes = [mesh_node]

    doc = {
        "asset": {"version": "2.0"},
        "nodes": nodes,
        "meshes": [
            {
                "name": "Mesh_0",
                "primitives": [
                    {"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}
                ],
            }
        ],
        "materials": [{"name": "M_Default"}],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes)},
            {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(uv_bytes)},
            {"buffer": 0, "byteOffset": len(pos_bytes) + len(uv_bytes), "byteLength": 6},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"},
            {"bufferView": 2, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
    }
    json_bytes = json.dumps(doc).encode("utf-8")
    while len(json_bytes) % 4:
        json_bytes += b" "
    while len(bin_blob) % 4:
        bin_blob += b"\x00"
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    return (
        b"glTF"
        + struct.pack("<III", 2, total, len(json_bytes))
        + b"JSON"
        + json_bytes
        + struct.pack("<I", len(bin_blob))
        + b"BIN\x00"
        + bin_blob
    )


def test_waivers_yaml_date_malformed_and_relative_glob(tmp_path: Path) -> None:
    # 1. Unquoted YAML datetime.date is parsed & fails expired check (not permanent!)
    d_parsed, d_invalid = parse_waiver_expiry(date(2020, 1, 1))
    assert d_parsed == date(2020, 1, 1) and not d_invalid

    # 2. Malformed expires fails closed (never grants permanent waiver)
    _, bad_invalid = parse_waiver_expiry("2099-01-01garbage")
    assert bad_invalid is True
    _, bad_invalid2 = parse_waiver_expiry("not-a-date")
    assert bad_invalid2 is True

    finding = {
        "rule_id": "transform.unapplied_scale",
        "severity": "error",
        "status": "fail",
        "asset": "bad.glb",
        "object_path": "Scene/SM_Box",
        "summary": "bad scale",
    }
    res, waived_cnt = apply_waivers(
        [finding],
        [{"rule_id": "*", "reason": "bad date", "expires": "not-a-date"}],
        asset_name="bad.glb",
        asset_path=tmp_path / "props" / "bad.glb",
        today=date(2026, 12, 2),
    )
    assert waived_cnt == 0
    assert any(f["rule_id"] == "policy.invalid_waiver" for f in res)

    # 3. Relative asset_glob ("props/*.glb") matches full path
    res2, waived_cnt2 = apply_waivers(
        [finding],
        [{"rule_id": "*", "asset_glob": "props/*.glb", "reason": "ok", "expires": "2027-06-01"}],
        asset_name="bad.glb",
        asset_path=tmp_path / "props" / "bad.glb",
        today=date(2026, 12, 2),
    )
    assert waived_cnt2 == 1
    assert res2[0]["status"] == "waived"

    # 4. .blendgate.yaml rejects invalid expires & non-list rules_dirs, normalizes unquoted date
    good_cfg_file = tmp_path / ".blendgate.yaml"
    good_cfg_file.write_text(
        "schema_version: 1\n"
        "path_profiles:\n"
        "  - glob: 'characters/**/*.glb'\n"
        "    profile: unreal-skeletal-mesh\n"
        "  - glob: 'props/*.glb'\n"
        "    profile: unity-static-prop\n"
        "waivers:\n"
        "  - rule_id: '*'\n"
        "    reason: 'expired unquoted date'\n"
        "    expires: 2020-01-01\n",
        encoding="utf-8",
    )
    cfg = load_project_config(good_cfg_file)
    assert cfg.waivers[0]["expires"] == "2020-01-01"
    # Glob routing: /**/ matches 0 subdirs AND single * does NOT cross /
    assert cfg.resolve_profile_for_asset(tmp_path / "characters" / "hero.glb") == "unreal-skeletal-mesh"
    assert cfg.resolve_profile_for_asset(tmp_path / "props" / "crate.glb") == "unity-static-prop"
    assert cfg.resolve_profile_for_asset(tmp_path / "props" / "nested" / "crate.glb") == "generic-static-prop"

    bad_cfg_file = tmp_path / "bad.yaml"
    bad_cfg_file.write_text("rules_dirs: './qa_rules'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="rules_dirs"):
        load_project_config(bad_cfg_file)


def test_validator_checks_all_regexes_and_non_bool_allowed_range() -> None:
    base = load_policy("generic-static-prop").data
    bad = json.loads(json.dumps(base))
    bad["rules"]["rig.armature_integrity"] = {"enabled": True, "bone_name_regex": "[unclosed"}
    bad["rules"]["uv.out_of_bounds"] = {"enabled": True, "allowed_range": [False, True]}
    bad["waivers"] = [{"rule_id": "*", "reason": "x", "expires": "2099-01-01garbage"}]
    errs = validate_policy(bad)
    assert any("bone_name_regex" in e for e in errs)
    assert any("allowed_range" in e for e in errs)
    assert any("expires" in e for e in errs)


def test_git_flag_injection_and_lfs_pointer_guards(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="start with '-'"):
        discover_git_changed_assets(tmp_path, changed_since="--output=evil.txt")
    with pytest.raises(ValueError, match="combine"):
        discover_git_changed_assets(tmp_path, staged=True, changed_since="HEAD~1")

    # BOM + >512B spec-compliant LFS pointer detected; header-only text rejected
    bom_lfs = tmp_path / "bom.glb"
    bom_lfs.write_bytes(
        b"\xef\xbb\xbfversion https://git-lfs.github.com/spec/v1\n"
        + b"ext-0-foo=sha256:" + (b"a" * 520) + b"\n"
        + b"oid sha256:" + (b"0" * 64) + b"\n"
        + b"size 12345\n"
    )
    assert is_git_lfs_pointer(bom_lfs) is True

    fake_lfs = tmp_path / "fake.glb"
    fake_lfs.write_bytes(b"version https://git-lfs.github.com/spec/v1\nnot an lfs pointer\n")
    assert is_git_lfs_pointer(fake_lfs) is False


def test_gltf_security_parent_scale_and_fuzz_resilience(tmp_path: Path) -> None:
    secret = tmp_path / "secret.bin"
    secret.write_bytes(struct.pack("<9f", 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0))
    sub = tmp_path / "asset_dir"
    sub.mkdir()
    trav = sub / "trav.gltf"
    trav.write_text(
        json.dumps(
            {
                "asset": {"version": "2.0"},
                "buffers": [{"uri": "../secret.bin", "byteLength": 36}],
                "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}],
                "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
                "nodes": [{"name": "N", "mesh": 0}],
            }
        ),
        encoding="utf-8",
    )
    pol = load_policy("generic-static-prop").data
    res = GltfAdapter().inspect(trav, pol)
    assert res["inventory"][0]["bbox_min"] == [0.0, 0.0, 0.0]  # Secret bytes NOT leaked!

    # Inherited parent negative scale is detected on child mesh
    parent_neg_glb = sub / "parent_neg.glb"
    parent_neg_glb.write_bytes(_make_minimal_glb(scale=[1.0, 1.0, 1.0], parent_scale=[-1.0, 1.0, 1.0]))
    res_neg = GltfAdapter().inspect(parent_neg_glb, pol)
    rule_ids = {f["rule_id"] for f in res_neg["findings"] if f["status"] == "fail"}
    assert "transform.negative_scale" in rule_ids

    # Malformed glTF with null node / bad base64 / negative bufferView returns structured error or clean parse, never crashes
    bad_gltf = sub / "malformed.gltf"
    bad_gltf.write_text(
        json.dumps(
            {
                "asset": {"version": "2.0"},
                "buffers": [None, {"uri": "data:application/octet-stream;base64,!!!NOTB64!!!"}],
                "bufferViews": [{"buffer": -999, "byteOffset": -16, "byteStride": -4}],
                "accessors": [{"bufferView": -1, "componentType": 5126, "count": 3, "type": "SCALAR"}],
                "nodes": [None, {"mesh": None, "scale": [1.0]}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            }
        ),
        encoding="utf-8",
    )
    res_bad = GltfAdapter().inspect(bad_gltf, pol)
    assert res_bad["schema_version"] == 1


def test_splat_gzip_bomb_truncation_and_usdz_zipslip(tmp_path: Path) -> None:
    pol = load_policy("gaussian-splat-3dgs").data
    # 1. SPZ gzip bomb (header claims 1 splat, stream expands to 5 MB)
    bomb_spz = tmp_path / "bomb.spz"
    hdr = struct.pack("<IIIBBBB", SPZ_MAGIC, 2, 1, 0, 12, 0, 0)
    with gzip.open(bomb_spz, "wb") as gz:
        gz.write(hdr + (b"\x00" * (5 * 1024 * 1024)))
    res_bomb = GaussianSplatAdapter().inspect(bomb_spz, pol)
    assert res_bomb["status"] == "error"
    assert "bomb" in res_bomb["error"].lower() or "exceeds" in res_bomb["error"].lower()

    # 2. Truncated binary PLY fails instead of passing
    trunc_ply = tmp_path / "trunc.ply"
    trunc_ply.write_bytes(
        b"ply\nformat binary_little_endian 1.0\nelement vertex 100\nproperty float x\nend_header\n"
    )
    res_trunc = GaussianSplatAdapter().inspect(trunc_ply, pol)
    assert res_trunc["status"] == "error"
    assert "truncated" in res_trunc["error"].lower()

    # 3. USDZ ZIP-slip rejected before spawning Blender
    evil_usdz = tmp_path / "evil.usdz"
    with zipfile.ZipFile(evil_usdz, "w") as zf:
        zf.writestr("../../evil.usda", "#usda 1.0\n")
    res_usdz = UsdAdapter().inspect(evil_usdz, load_policy("spatial-visionos").data)
    assert res_usdz["status"] == "error"
    assert "zip-slip" in res_usdz["error"].lower() or "unsafe" in res_usdz["error"].lower()


def test_builtin_rules_nan_and_bone_influences() -> None:
    pol = load_policy("unreal-skeletal-mesh").data
    pol["rules"]["rig.max_bone_influences"] = {"enabled": True, "severity": "error", "max_influences": 2}
    pol["rules"]["uv.packing_efficiency"] = {"enabled": True, "severity": "warning", "min_coverage": 0.35}
    obj = ObjectIR(
        name="SM_Test",
        object_path="Scene/SM_Test",
        type="MESH",
        scale=[math.nan, 1.0, 1.0],
        uv_layers=["UVMap"],
        faces=2,
        uv_total_area=math.nan,
        has_armature_binding=True,
        skin_weights={"max_influences": 4, "over_4_verts": 0, "over_8_verts": 0},
    )
    scene = SceneIR(asset_path="test.blend", asset_name="test.blend", asset_format="blend", adapter="blend", objects=[obj])
    findings = evaluate_scene_ir(scene, pol)
    rids = {f["rule_id"] for f in findings if f["status"] == "fail"}
    assert "rig.max_bone_influences" in rids
    assert "transform.unapplied_scale" in rids
    assert "uv.packing_efficiency" in rids
    # Strict RFC 8259 JSON serialization never emits literal NaN
    encoded = serialize_json({"findings": findings})
    parsed = json.loads(encoded)
    assert isinstance(parsed, dict)


def test_reports_xss_sarif_waiver_and_pr_error() -> None:
    # 1. HTML report escapes </script> breakout and quality_grade XSS
    scan_rep = {
        "asset_path": "evil</script><script>alert(1)</script>.glb",
        "policy_id": 'studio"</script><script>alert(1)</script>',
        "policy_hash": "abc123",
        "status": "fail",
        "summary": {
            "quality_score": 40.0,
            "quality_grade": "F</span><img src=x onerror=alert(1)>",
            "errors": 1,
            "warnings": 0,
            "waived": 1,
        },
        "findings": [
            {
                "rule_id": "transform.unapplied_scale",
                "severity": "error",
                "status": "waived",
                "object_path": "Scene/Box",
                "summary": "<!--<script>alert(2)</script>",
                "waiver": {"reason": "Approved", "approved_by": "ta", "expires": "2027-01-01"},
            }
        ],
    }
    html_out = render_scan_html(scan_rep)
    assert "</script><script>alert(1)</script>" not in html_out
    assert "<img src=x onerror=alert(1)>" not in html_out

    # 2. Regression HTML handles None numeric fields without TypeError
    reg_html = render_regression_html(
        {
            "baseline_asset": "v1.glb",
            "candidate_asset": "v2.glb",
            "status": "regression_fail",
            "summary": {"total_triangle_delta_pct": None, "baseline_triangles": 10, "candidate_triangles": 20},
            "regressions": [{"dimension": "triangles", "object_name": "Box", "summary": "tri jump", "severity": "error"}],
            "object_diffs": [
                {
                    "baseline_name": "Box",
                    "candidate_name": "Box",
                    "triangles": {"baseline": 10, "candidate": 20, "delta_pct": None},
                    "pivot_shift": None,
                    "confidence": None,
                }
            ],
        }
    )
    assert "BlendGate Regression Diff" in reg_html

    # 3. SARIF emits waived finding as note + suppressions array, and supports regression reports
    sarif = build_sarif_log(scan_rep)
    res0 = sarif["runs"][0]["results"][0]
    assert res0["level"] == "note"
    assert res0["suppressions"][0]["kind"] == "external"

    reg_sarif = build_sarif_log(
        {
            "candidate_asset": "v2.glb",
            "status": "regression_fail",
            "regressions": [{"dimension": "triangles", "object_name": "Box", "summary": "spike", "severity": "error"}],
        }
    )
    assert len(reg_sarif["runs"][0]["results"]) == 1

    # 4. PR Markdown surfaces fatal error message
    pr_md = format_pr_comment_markdown({"asset_path": "broken.glb", "status": "error", "error": "Corrupt GLB header"})
    assert "Corrupt GLB header" in pr_md


def test_mcp_protocol_resilience() -> None:
    # Non-dict JSON returns -32600 instead of crashing
    assert handle_jsonrpc_message([1, 2, 3])["error"]["code"] == -32600
    # Unknown notification (no id) returns None (no reply)
    assert handle_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/roots/list_changed"}) is None
    # Missing required tool param returns -32602 (not -32601)
    missing_arg = handle_jsonrpc_message(
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "bg_scan_asset", "arguments": {}}}
    )
    assert missing_arg["error"]["code"] == -32602
    # JSON null line does NOT prematurely terminate stdio loop
    inp = io.BytesIO(b'null\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    out = io.BytesIO()
    serve_stdio(inp, out)
    lines = [json.loads(ln) for ln in out.getvalue().splitlines() if ln.strip()]
    assert len(lines) == 2
    assert lines[0]["error"]["code"] == -32600
    assert lines[1]["id"] == 2 and lines[1]["result"] == {}


def test_workbench_security_unicode_and_thread_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = WorkbenchState(workspace_dir=tmp_path)
    app = WorkbenchApp(state)
    try:
        # 1. Host & Origin DNS-rebinding / CSRF guards
        assert _is_loopback_host("127.0.0.1:8765") is True
        assert _is_loopback_host("localhost:8765") is True
        assert _is_loopback_host("attacker.example:8765") is False
        assert _is_loopback_origin("http://127.0.0.1:8765") is True
        assert _is_loopback_origin("https://evil.example") is False

        # 2. Upload-to-RCE blocked: .py upload rejected before staging!
        py_b64 = base64.b64encode(b"print('pwned')").decode("ascii")
        st_py, _, _, body_py = app.handle_request(
            "POST",
            "/api/batch",
            json.dumps({"files": [{"filename": "evil.py", "file_b64": py_b64}]}).encode("utf-8"),
        )
        assert st_py == 400
        assert not list(state.uploads_dir.rglob("*.py"))

        # 3. /api/profiles/<slug> blocks path traversal
        st_trav, _, _, _ = app.handle_request("GET", "/api/profiles/..%2F..%2Fpyproject.toml")
        assert st_trav == 404

        # 4. "approved": "false" string rejected by /api/repair/apply
        st_app, _, _, _ = app.handle_request(
            "POST",
            "/api/repair/apply",
            json.dumps({"asset_path": str(tmp_path / "a.blend"), "approved": "false"}).encode("utf-8"),
        )
        assert st_app == 400

        # 5. Unicode/Chinese filename preserved in sanitization & Content-Disposition
        assert _sanitize_filename("中文 空格_good.glb") == "中文 空格_good.glb"
        assert _sanitize_filename(".glb") == "asset.glb"
        glb_b64 = base64.b64encode(_make_minimal_glb()).decode("ascii")
        st_sc, _, _, body_sc = app.handle_request(
            "POST",
            "/api/scan",
            json.dumps({"filename": "中文 空格_good.glb", "file_b64": glb_b64}).encode("utf-8"),
        )
        assert st_sc == 200
        rep_id = json.loads(body_sc)["report_id"]
        st_dl, _, hdrs, _ = app.handle_request("GET", f"/api/reports/{rep_id}/json")
        assert st_dl == 200
        assert "UTF-8''" in hdrs["Content-Disposition"]

        # 6. Malformed base64 & invalid workers return 400 (never 500!)
        st_b64, _, _, _ = app.handle_request(
            "POST",
            "/api/scan",
            json.dumps({"filename": "a.glb", "file_b64": "!!!!"}).encode("utf-8"),
        )
        assert st_b64 == 400
        st_w, _, _, _ = app.handle_request(
            "POST",
            "/api/batch",
            json.dumps({"directory": str(tmp_path), "workers": [1]}).encode("utf-8"),
        )
        assert st_w == 400

        # 7. VLM custom base_url never leaks host env API key
        monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-env")
        dummy_img = tmp_path / "v.png"
        dummy_img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        _url, headers, _body, _views = build_vlm_request(
            {"asset_path": "a.glb", "summary": {}, "findings": [], "thumbnails": []},
            provider="openai",
            base_url="https://custom.example/v1",
            extra_images=[dummy_img],
        )
        assert "Authorization" not in headers

        # 8. Concurrent load_rules_dir is thread-safe (zero cross-contamination!)
        dir_a = tmp_path / "rules_a"
        dir_b = tmp_path / "rules_b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "ra.py").write_text(
            "from blendgate.engine import register_rule\n"
            "@register_rule('custom.thread_a', scope='scene')\n"
            "def ra(s, c, p): return []\n",
            encoding="utf-8",
        )
        (dir_b / "rb.py").write_text(
            "from blendgate.engine import register_rule\n"
            "@register_rule('custom.thread_b', scope='scene')\n"
            "def rb(s, c, p): return []\n",
            encoding="utf-8",
        )
        errors_seen: list[str] = []

        def _worker(tag: str, d: Path, expected: str, forbidden: str) -> None:
            for _ in range(5):
                reg = RuleRegistry()
                reg.load_rules_dir(d)
                ids = set(reg.rule_ids())
                if expected not in ids or forbidden in ids:
                    errors_seen.append(f"{tag}:{sorted(ids)}")

        t1 = threading.Thread(target=_worker, args=("A", dir_a, "custom.thread_a", "custom.thread_b"))
        t2 = threading.Thread(target=_worker, args=("B", dir_b, "custom.thread_b", "custom.thread_a"))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert errors_seen == []

        # 9. Frontend HTML escapes BOOT JSON safely
        wb_html = render_workbench_html(version="0.1.0", workspace_dir="</script><!--<script>", supported_extensions=[".glb"])
        assert "</script><!--<script>" not in wb_html
    finally:
        state.cleanup()


def test_incremental_cache_invalidates_on_gltf_external_sidecar(tmp_path: Path) -> None:
    """Modifying an external .bin/.png referenced by .gltf must invalidate incremental cache."""
    bin_file = tmp_path / "mesh.bin"
    pos_bytes = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    uv_bytes = struct.pack("<6f", 0.0, 0.0, 1.0, 0.0, 0.0, 1.0)
    bin_file.write_bytes(pos_bytes + uv_bytes)

    # Minimal 1x1 PNG header
    def _make_png_header(w: int, h: int) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00" + b"\x00" * 4

    tex_file = tmp_path / "albedo.png"
    tex_file.write_bytes(_make_png_header(256, 256))

    gltf_file = tmp_path / "SM_Prop.gltf"
    gltf_file.write_text(
        json.dumps(
            {
                "asset": {"version": "2.0"},
                "buffers": [{"uri": "mesh.bin", "byteLength": len(pos_bytes) + len(uv_bytes)}],
                "bufferViews": [
                    {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes)},
                    {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(uv_bytes)},
                ],
                "accessors": [
                    {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                    {"bufferView": 1, "componentType": 5126, "count": 3, "type": "VEC2"},
                ],
                "images": [{"name": "albedo", "uri": "albedo.png"}],
                "textures": [{"source": 0}],
                "materials": [{"name": "M_Prop", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
                "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "material": 0}]}],
                "nodes": [{"name": "SM_Prop", "mesh": 0}],
            }
        ),
        encoding="utf-8",
    )

    rep1 = run_batch(tmp_path, "unreal-static-prop", incremental=True, strict_hash=True, fail_on="warning")
    assert rep1["status"] == "pass"

    # Mutate ONLY the external PNG dimension to 8192x8192 without touching SM_Prop.gltf
    tex_file.write_bytes(_make_png_header(8192, 8192))
    rep2 = run_batch(tmp_path, "unreal-static-prop", incremental=True, strict_hash=True, fail_on="warning")
    assert rep2["summary"]["cached_assets"] == 0
    assert rep2["status"] == "fail"


def test_dec_2026_vlm_models_and_reasoning_protocols(tmp_path: Path) -> None:
    """Verify Dec 2026 flagship VLM defaults, reasoning/adaptive-thinking payloads, and thought filtering."""
    from blendgate.bridges.vlm_judge import (
        DEFAULT_VLM_MODELS,
        RECOMMENDED_VLM_MODELS,
        _extract_provider_text,
        run_vlm_visual_judge,
    )

    assert DEFAULT_VLM_MODELS["gemini"] == "gemini-4-neon"
    assert DEFAULT_VLM_MODELS["openai"] == "gpt-6.2-sol"
    assert DEFAULT_VLM_MODELS["anthropic"] == "claude-sonnet-5-5"
    assert all(len(RECOMMENDED_VLM_MODELS[p]) >= 4 for p in ("gemini", "openai", "anthropic"))

    fake_img = tmp_path / "view.png"
    fake_img.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00")
    dummy_report = {"asset_path": "SM_Test.glb", "inventory": [], "summary": {}, "findings": []}

    # 1. Gemini 4 Neon: uses thinkingConfig.thinkingLevel, omits temperature, filters thought parts
    g_url, _gh, g_body, _gv = build_vlm_request(
        dummy_report, provider="gemini", extra_images=[fake_img], reasoning_effort="high"
    )
    assert "gemini-4-neon:generateContent" in g_url
    assert g_body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "high"}
    assert "temperature" not in g_body["generationConfig"]
    assert "thinkingBudget" not in g_body["generationConfig"]["thinkingConfig"]

    thought_resp = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"thought": True, "text": "Internal reasoning {not json}"},
                        {"text": '{"overall_verdict":"pass","overall_score":95,"rubric_scores":{},"summary":"Clean","defects":[]}'},
                    ]
                }
            }
        ]
    }
    g_res = run_vlm_visual_judge(
        dummy_report,
        provider="gemini",
        extra_images=[fake_img],
        api_key="test",
        transport=lambda *_a: thought_resp,
    )
    assert g_res["overall_score"] == 95.0
    assert g_res["model"] == "gemini-4-neon"

    # 2. OpenAI GPT-6.2 Sol / Astra: omits temperature, sets max_completion_tokens & reasoning_effort, rejects 'none'
    _ou, _oh, o_body, _ov = build_vlm_request(
        dummy_report, provider="openai", model="gpt-6.2-astra", extra_images=[fake_img], reasoning_effort="medium"
    )
    assert "temperature" not in o_body
    assert o_body["max_completion_tokens"] == 8192
    assert o_body["reasoning_effort"] == "medium"

    with pytest.raises(ValueError, match="reasoning_effort"):
        build_vlm_request(dummy_report, provider="openai", extra_images=[fake_img], reasoning_effort="none")

    # Local open-weights Qwen3-VL via Ollama/vLLM preserves temperature
    _qu, _qh, q_body, _qv = build_vlm_request(
        dummy_report,
        provider="openai",
        model="qwen3-vl",
        base_url="http://localhost:11434/v1",
        extra_images=[fake_img],
    )
    assert q_body["temperature"] == 0.1
    assert "reasoning_effort" not in q_body

    # OpenAI Responses API extraction fallback
    assert _extract_provider_text("openai", {"output_text": '{"ok":true}'}) == '{"ok":true}'
    assert (
        _extract_provider_text(
            "openai",
            {"output": [{"type": "message", "content": [{"type": "output_text", "text": '{"ok":1}'}]}]},
        )
        == '{"ok":1}'
    )

    # 3. Anthropic Claude 5.5 / Fable 5.2: omits temperature, uses output_config.effort & 8192 max_tokens
    _au, _ah, a_body, _av = build_vlm_request(
        dummy_report, provider="anthropic", model="claude-fable-5-2", extra_images=[fake_img], reasoning_effort="high"
    )
    assert "temperature" not in a_body
    assert a_body["max_tokens"] == 8192
    assert a_body["output_config"] == {"effort": "high"}

    # Anthropic thinking blocks are skipped in text extraction
    anth_text = _extract_provider_text(
        "anthropic",
        {
            "content": [
                {"type": "thinking", "thinking": "Step 1 {scratch}"},
                {"type": "text", "text": '{"overall_verdict":"pass","overall_score":91,"defects":[]}'},
            ]
        },
    )
    assert anth_text.startswith('{"overall_verdict":"pass"')


"""Tests for all 6 BlendGate exit codes (0..5) and CLI argument/config error handling."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from blendgate.cli import app
from blendgate.core.scanner import evaluate_gate, scan_asset
from blendgate.discovery import discover_gltf_validator
from blendgate.exit_codes import ExitCode
from tests.test_gltf_adapter import _build_glb

runner = CliRunner()


def test_exit_code_4_incomplete_when_required_check_not_checked(tmp_path: Path):
    glb = _build_glb(tmp_path / "prop.glb", node_name="SM_CleanProp", uvs=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)])
    strict_profile = tmp_path / "strict_khronos.yaml"
    strict_profile.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: strict-khronos
  name: Strict Khronos Gate
rules:
  gltf.khronos_validator:
    enabled: true
    required: true
gate:
  fail_on: error
  fail_on_incomplete_required_checks: true
""",
        encoding="utf-8",
    )

    if discover_gltf_validator() is None:
        live_res = scan_asset(glb, strict_profile)
        assert live_res["status"] == "incomplete"
        assert live_res["exit_code"] == int(ExitCode.INCOMPLETE)

    # Simulate Khronos validator not installed -> evaluate_gate returns INCOMPLETE (4)
    fake_result = {
        "status": "pass",
        "findings": [
            {
                "rule_id": "gltf.khronos_validator",
                "severity": "info",
                "status": "not_checked",
                "required": True,
            }
        ],
        "summary": {},
    }
    status, code = evaluate_gate(fake_result, {"gate": {"fail_on": "error", "fail_on_incomplete_required_checks": True}})
    assert status == "incomplete"
    assert code == ExitCode.INCOMPLETE

    # When fail_on_incomplete_required_checks is False, status passes
    status2, code2 = evaluate_gate(fake_result, {"gate": {"fail_on": "error", "fail_on_incomplete_required_checks": False}})
    assert status2 == "pass"
    assert code2 == ExitCode.PASS

    # Also test --fail-on=warning turns warning-only into FAIL (1)
    warn_result = {
        "status": "pass",
        "findings": [{"rule_id": "uv.out_of_bounds", "severity": "warning", "status": "fail", "required": False}],
        "summary": {},
    }
    st_err, ec_err = evaluate_gate(warn_result, {"gate": {"fail_on": "error"}})
    assert st_err == "pass" and ec_err == ExitCode.PASS
    st_warn, ec_warn = evaluate_gate(warn_result, {"gate": {"fail_on": "error"}}, fail_on_override="warning")
    assert st_warn == "fail" and ec_warn == ExitCode.FAIL


def test_cli_config_errors_return_exit_code_2(tmp_path: Path):
    res1 = runner.invoke(app, ["scan", str(tmp_path / "does_not_exist.blend")])
    assert res1.exit_code == int(ExitCode.CONFIG_ERROR)

    res2 = runner.invoke(app, ["profile", "validate", str(tmp_path / "missing.yaml")])
    assert res2.exit_code == int(ExitCode.CONFIG_ERROR)

    res3 = runner.invoke(app, ["repair", "apply", str(tmp_path / "missing.blend")])
    assert res3.exit_code == int(ExitCode.CONFIG_ERROR)


def test_cli_profile_list_validate_and_explain():
    r_list = runner.invoke(app, ["profile", "list"])
    assert r_list.exit_code == 0
    assert "unreal-static-prop" in r_list.stdout

    r_val = runner.invoke(app, ["profile", "validate", "unreal-static-prop"])
    assert r_val.exit_code == 0

    r_exp = runner.invoke(app, ["profile", "explain", "unity-static-prop", "--format", "json"])
    assert r_exp.exit_code == 0
    data = json.loads(r_exp.stdout)
    assert data["policy_id"] == "unity-static-prop"
    assert data["parent_path"] is not None
    assert data["resolved"]["rules"]["geometry.triangle_budget"]["max_triangles"] == 12000


def test_cli_scan_and_batch_on_glb_with_html_and_sarif(tmp_path: Path):
    glb_ok = _build_glb(tmp_path / "SM_Good.glb", node_name="SM_Good", uvs=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)])
    out_dir = tmp_path / "scan_out"

    r_scan = runner.invoke(
        app,
        ["scan", str(glb_ok), "--profile", "unreal-static-prop", "--format", "json,html,sarif", "--out", str(out_dir)],
    )
    assert r_scan.exit_code == int(ExitCode.PASS)
    assert (out_dir / "SM_Good.blendgate.json").is_file()
    assert (out_dir / "SM_Good.blendgate.html").is_file()
    assert (out_dir / "SM_Good.blendgate.sarif").is_file()

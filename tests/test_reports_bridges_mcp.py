"""Tests for HTML/SARIF reports, Unreal DataValidation bridge, MCP read-only server, and Blender addon."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from blendgate.bridges import merge_unreal_into_report, parse_unreal_validation_log
from blendgate.mcp import TOOL_DEFINITIONS, handle_jsonrpc_message
from blendgate.reports import build_sarif_log, render_batch_html, render_regression_html


def test_html_report_is_zero_external_dependency_and_has_checklist():
    batch = {
        "schema_version": 1,
        "generated_at": "2026-12-02T00:00:00Z",
        "blender_version": "5.3.0",
        "root_directory": "/delivery",
        "policy_id": "unreal-static-prop",
        "policy_hash": "abcdef1234567890",
        "resolved_policy": {"schema_version": 1, "profile": {"id": "unreal-static-prop"}},
        "status": "fail",
        "exit_code": 1,
        "summary": {
            "total_assets": 2,
            "passed_assets": 1,
            "failed_assets": 1,
            "pass_rate_pct": 50.0,
            "total_errors": 1,
            "total_warnings": 1,
            "total_not_checked": 1,
        },
        "assets": [
            {
                "asset_path": "/delivery/SM_Bad.blend",
                "asset_format": "blend",
                "status": "fail",
                "duration_ms": 120.5,
                "summary": {"inspected_objects": 1, "errors": 1, "warnings": 1, "not_checked": 1},
                "thumbnails": [{"label": "iso_front", "path": "x.png", "data_uri": "data:image/png;base64,AAAA"}],
                "inventory": [{"name": "SM_Bad", "triangles": 500}],
                "findings": [
                    {
                        "rule_id": "transform.unapplied_scale",
                        "rule_version": 1,
                        "severity": "error",
                        "status": "fail",
                        "asset": "SM_Bad.blend",
                        "object_path": "EXPORT/SM_Bad",
                        "summary": "Unapplied scale [2,1,1]",
                        "observed": [2, 1, 1],
                        "expected": [1, 1, 1],
                        "fix": {"hint": "Apply scale"},
                    }
                ],
            }
        ],
    }

    html = render_batch_html(batch)
    assert "Copy Markdown Revision Checklist" in html
    assert "data:image/png;base64,AAAA" in html
    assert "transform.unapplied_scale" in html
    # Zero external script/css CDN links!
    assert not re.search(r'<script[^>]+src="https?://', html)
    assert not re.search(r'<link[^>]+href="https?://', html)

    sarif = build_sarif_log(batch)
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"][0]["results"]) == 1
    assert sarif["runs"][0]["results"][0]["ruleId"] == "transform.unapplied_scale"

    reg_html = render_regression_html(
        {
            "status": "regression_fail",
            "baseline_asset": "v1.blend",
            "candidate_asset": "v2.blend",
            "compared_at": "2026-12-02T00:00:00Z",
            "file_hash_changed": True,
            "baseline_thumbnails": [{"label": "iso_front", "data_uri": "data:image/png;base64,V1IMG"}],
            "candidate_thumbnails": [{"label": "iso_front", "data_uri": "data:image/png;base64,V2IMG"}],
            "summary": {"matched_objects": 1, "added_objects": 0, "removed_objects": 0, "baseline_triangles": 100, "candidate_triangles": 200, "total_triangle_delta_pct": 100.0},
            "object_diffs": [],
            "regressions": [{"object_name": "SM_Crate", "dimension": "triangle_growth", "severity": "error", "summary": "+100%", "baseline": 100, "candidate": 200}],
        },
        lang="zh",
    )
    assert "BlendGate 版本回归对比报告" in reg_html
    assert "data:image/png;base64,V1IMG" in reg_html
    assert "data:image/png;base64,V2IMG" in reg_html
    assert "toggleVdiff" in reg_html
    assert "setOverlayOpacity" in reg_html
    assert "setLang('zh')" in reg_html

    zh_batch_html = render_batch_html(batch, lang="zh")
    assert "BlendGate 资产质量验收单" in zh_batch_html
    assert "一键复制 Markdown 返修清单" in zh_batch_html
    assert not re.search(r'<script[^>]+src="https?://', zh_batch_html)


def test_unreal_data_validation_log_parsing_and_merge():
    sample_log = """
    LogInit: Display: Starting UnrealEditor-Cmd
    LogDataValidation: Error: /Game/Props/SM_SciFiCrate: StaticMesh has no simple collision primitives.
    LogDataValidation: Warning: /Game/Props/T_Crate_BC: Texture group should be World.
    AssetCheck: Error: /Game/Props/M_Crate: Missing parent master material.
    """
    findings = parse_unreal_validation_log(sample_log, source_label="MyGame.uproject")
    assert len(findings) == 3
    assert sum(1 for f in findings if f["severity"] == "error") == 2
    assert sum(1 for f in findings if f["severity"] == "warning") == 1
    assert findings[0]["object_path"] == "/Game/Props/SM_SciFiCrate"

    base_batch = {
        "schema_version": 1,
        "policy_id": "unreal-static-prop",
        "status": "pass",
        "exit_code": 0,
        "summary": {"total_assets": 1, "passed_assets": 1, "failed_assets": 0, "total_errors": 0, "total_warnings": 0},
        "assets": [{"asset_path": "SM_SciFiCrate.blend", "status": "pass", "findings": []}],
    }
    merged = merge_unreal_into_report(base_batch, findings)
    assert merged["status"] == "fail"
    assert merged["exit_code"] == 1
    assert merged["summary"]["total_errors"] == 2
    assert merged["summary"]["total_warnings"] == 1


def test_mcp_server_exposes_exact_seven_readonly_tools_and_forbids_execute_bpy():
    # Initialize handshake
    init_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "blendgate-mcp"

    list_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert list_resp is not None
    tool_names = [t["name"] for t in list_resp["result"]["tools"]]
    assert tool_names == [
        "bg_doctor",
        "bg_scan_asset",
        "bg_batch_scan",
        "bg_compare_baseline",
        "bg_get_report",
        "bg_explain_profile",
        "bg_repair_plan",
    ]
    assert len(TOOL_DEFINITIONS) == 7
    assert "execute_bpy" not in tool_names

    # Reject unknown / mutating tool
    bad_call = handle_jsonrpc_message(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "execute_bpy", "arguments": {}}}
    )
    assert bad_call is not None
    assert "error" in bad_call

    # Call bg_explain_profile
    explain_resp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "bg_explain_profile", "arguments": {"profile": "unreal-static-prop"}},
        }
    )
    assert explain_resp is not None
    assert explain_resp["result"]["isError"] is False
    parsed = json.loads(explain_resp["result"]["content"][0]["text"])
    assert parsed["policy_id"] == "unreal-static-prop"
    assert len(parsed["policy_hash"]) == 64


def test_blender_thin_addon_has_valid_syntax_and_zero_rule_duplication():
    addon_file = Path(__file__).resolve().parent.parent / "addons" / "blendgate_panel" / "__init__.py"
    source = addon_file.read_text(encoding="utf-8")
    ast.parse(source)
    # Invariant: addon must never import bmesh or re-implement rule logic
    assert "import bmesh" not in source
    assert "subprocess.run" in source
    assert "blendgate.run_check" in source

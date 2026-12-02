"""Tests for matte SVG quality badges and the Nov 2026 SEO/GEO/AEO static site generator."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from typer.testing import CliRunner

from blendgate.cli import app
from blendgate.reports.badge import render_badge_svg
from blendgate.reports.html_report import render_scan_html
from blendgate.site import build_static_site


def test_svg_badge_rendering_all_report_kinds() -> None:
    scan_pass = render_badge_svg(
        {"status": "pass", "summary": {"quality_score": 100.0, "quality_grade": "A", "errors": 0, "warnings": 0}}
    )
    assert "<svg" in scan_pass and "PASS 100/100 A" in scan_pass and "#1f6f3c" in scan_pass
    ET.fromstring(scan_pass)

    scan_fail = render_badge_svg(
        {"status": "fail", "summary": {"quality_score": 60.0, "quality_grade": "D", "errors": 2, "warnings": 1}}
    )
    assert "FAIL · 2 errors" in scan_fail and "#9e2a2b" in scan_fail
    ET.fromstring(scan_fail)

    batch_svg = render_badge_svg(
        {
            "status": "pass",
            "assets": [{}],
            "summary": {"total_assets": 12, "pass_rate_pct": 100.0, "failed_assets": 0, "error_assets": 0},
        }
    )
    assert "100% PASS · 12 assets" in batch_svg
    ET.fromstring(batch_svg)

    diff_svg = render_badge_svg(
        {"status": "regression_fail", "regressions": [{"dimension": "triangles"}, {"dimension": "uv"}]}
    )
    assert "REGRESSION · 2 found" in diff_svg
    ET.fromstring(diff_svg)


def test_html_report_includes_opengraph_preview_metadata() -> None:
    doc = render_scan_html(
        {
            "asset_path": "SM_Hero.glb",
            "policy_id": "unreal-static-prop",
            "status": "pass",
            "summary": {"quality_score": 100.0, "quality_grade": "A", "errors": 0, "warnings": 0},
            "findings": [],
        }
    )
    assert 'property="og:title"' in doc
    assert 'property="og:description"' in doc
    assert 'name="twitter:card"' in doc


def test_build_static_site_nov_2026_seo_geo_aeo_completeness(tmp_path: Path) -> None:
    out = tmp_path / "site"
    summary = build_static_site(out, base_url="https://blendgate.dev")

    assert summary["rule_pages"] == 55
    assert summary["profile_pages"] == 14
    assert summary["total_pages"] == 55 + 14 + 4  # home, compare, profiles/, rules/

    # 1. Verify robots.txt explicitly welcomes major AI search & citation crawlers
    robots = (out / "robots.txt").read_text(encoding="utf-8")
    for bot in ("OAI-SearchBot", "GPTBot", "ClaudeBot", "PerplexityBot", "Google-Extended", "Googlebot"):
        assert f"User-agent: {bot}" in robots
    assert "Sitemap: https://blendgate.dev/sitemap.xml" in robots

    # 2. Verify llms.txt & llms-full.txt
    llms = (out / "llms.txt").read_text(encoding="utf-8")
    assert llms.startswith("# BlendGate")
    assert "https://blendgate.dev/llms-full.txt" in llms
    assert "transform.negative_scale" in llms
    assert "ai-3d-intake" in llms

    llms_full = (out / "llms-full.txt").read_text(encoding="utf-8")
    assert "55 built-in rules" in llms_full
    assert "splat.corrupt_values" in llms_full

    # 3. Verify sitemap.xml parses cleanly as valid XML and covers all 73 pages
    tree = ET.fromstring((out / "sitemap.xml").read_text(encoding="utf-8"))
    locs = [el.text for el in tree.iter() if el.tag.endswith("loc")]
    assert len(locs) == summary["total_pages"]
    assert "https://blendgate.dev/" in locs
    assert "https://blendgate.dev/rules/transform-negative-scale/" in locs
    assert "https://blendgate.dev/profiles/unreal-static-prop/" in locs

    # 4. Verify Homepage JSON-LD blocks parse cleanly (SoftwareApplication + HowTo + FAQPage)
    home_html = (out / "index.html").read_text(encoding="utf-8")
    ld_blocks = re.findall(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', home_html, re.S)
    assert len(ld_blocks) == 3
    ld_types = {json.loads(blk)["@type"] for blk in ld_blocks}
    assert ld_types == {"SoftwareApplication", "HowTo", "FAQPage"}
    assert "11:40 PM" in home_html  # Human storytelling opener present

    # 5. Verify a sample rule page and profile page have valid JSON-LD and zero raw script tags
    rule_html = (out / "rules" / "transform-negative-scale" / "index.html").read_text(encoding="utf-8")
    rule_lds = re.findall(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', rule_html, re.S)
    assert {json.loads(b)["@type"] for b in rule_lds} == {"TechArticle", "HowTo"}

    prof_html = (out / "profiles" / "ai-3d-intake" / "index.html").read_text(encoding="utf-8")
    prof_lds = re.findall(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', prof_html, re.S)
    assert {json.loads(b)["@type"] for b in prof_lds} == {"TechArticle"}

    # 6. Verify real screenshots copied and OpenGraph og:image + JSON-LD screenshot present
    for img_name in ("workbench-scan.png", "workbench-repair.png", "workbench-vlm.png"):
        assert (out / "assets" / img_name).is_file()
        assert f"assets/{img_name}" in home_html
    assert 'property="og:image" content="https://blendgate.dev/assets/workbench-scan.png"' in home_html
    sw_ld = next(json.loads(b) for b in ld_blocks if json.loads(b)["@type"] == "SoftwareApplication")
    assert sw_ld["screenshot"] == "https://blendgate.dev/assets/workbench-scan.png"

    # 7. Verify CLI `blendgate build-site` works cleanly
    runner = CliRunner()
    cli_out = tmp_path / "cli_site"
    res = runner.invoke(app, ["build-site", "--out", str(cli_out), "--base-url", "https://example.org"])
    assert res.exit_code == 0, res.output
    assert (cli_out / "index.html").is_file()
    assert (cli_out / "llms.txt").is_file()


def test_builtin_demo_assets_and_workbench_demo_api(tmp_path: Path) -> None:
    """Verify built-in broken .glb, .spz, and .blend demos trigger real findings and R2 repairs."""
    from blendgate.core.samples import materialize_demo_asset
    from blendgate.core.scanner import scan_asset
    from blendgate.discovery import discover_blender
    from blendgate.repairs import apply_with_rescan, build_repair_plan
    from blendgate.ui.server import WorkbenchApp, WorkbenchState

    # 1. Zero-Blender .glb demo fails realistic Unreal rules
    glb_info = materialize_demo_asset("glb", tmp_path / "glb")
    glb_res = scan_asset(glb_info["path"], glb_info["recommended_profile"])
    glb_rules = {f["rule_id"] for f in glb_res["findings"] if f["status"] == "fail"}
    assert glb_res["status"] == "fail"
    assert {"transform.negative_scale", "naming.object_regex", "geometry.degenerate_faces", "uv.active_layer"} <= glb_rules

    # 2. Zero-Blender 3DGS .spz demo fails 3DGS budget rules
    spz_info = materialize_demo_asset("splat", tmp_path / "spz")
    spz_res = scan_asset(spz_info["path"], spz_info["recommended_profile"])
    spz_rules = {f["rule_id"] for f in spz_res["findings"] if f["status"] == "fail"}
    assert {"splat.sh_degree_budget", "splat.scale_anomalies", "splat.opacity_bloat"} <= spz_rules

    # 3. Workbench /api/demo/prepare -> /api/scan works seamlessly
    state = WorkbenchState(workspace_dir=tmp_path)
    wb = WorkbenchApp(state)
    try:
        st, _, _, raw = wb.handle_request("POST", "/api/demo/prepare", json.dumps({"kind": "glb"}).encode("utf-8"))
        assert st == 200
        prep = json.loads(raw.decode("utf-8"))
        assert prep["ok"] is True and prep["recommended_profile"] == "unreal-static-prop"

        st2, _, _, raw2 = wb.handle_request(
            "POST",
            "/api/scan",
            json.dumps({"upload_id": prep["upload_id"], "profile": prep["recommended_profile"]}).encode("utf-8"),
        )
        assert st2 == 200
        scan_resp = json.loads(raw2.decode("utf-8"))
        assert scan_resp["result"]["status"] == "fail"

        # 4. If Blender is installed, .blend demo works directly under unreal-static-prop (EXPORT collection!)
        if discover_blender() is not None:
            blend_info = materialize_demo_asset("blend", tmp_path / "blend")
            plan = build_repair_plan(blend_info["path"], blend_info["recommended_profile"])
            r2_actions = {p["action"] for p in plan["actions"]}
            assert {"apply_scale", "recalculate_normals", "remove_empty_material_slots"} <= r2_actions
            outcome = apply_with_rescan(
                blend_info["path"],
                blend_info["recommended_profile"],
                approved=True,
                backup_dir=tmp_path / "backups",
            )
            assert len(outcome["applied"]) >= 3
            assert outcome["post_scan"]["status"] == "pass"
            assert outcome["post_scan"]["summary"]["errors"] == 0
    finally:
        state.cleanup()


def test_ci_action_and_perforce_trigger_templates() -> None:
    """Validate GitHub Action, GitLab CI, and Perforce P4 trigger templates."""
    import importlib.util

    import yaml

    repo_root = Path(__file__).resolve().parents[1]

    action_doc = yaml.safe_load((repo_root / "action.yml").read_text(encoding="utf-8"))
    assert action_doc["runs"]["using"] == "composite"
    assert {"path", "profile", "changed-since", "upload-sarif"} <= set(action_doc["inputs"].keys())

    gh_wf = yaml.safe_load((repo_root / "templates" / "ci" / "github-workflow-blendgate.yml").read_text(encoding="utf-8"))
    assert "asset-gate" in gh_wf["jobs"]

    gl_ci = yaml.safe_load((repo_root / "templates" / "ci" / "gitlab-ci-blendgate.yml").read_text(encoding="utf-8"))
    assert "blendgate_3d_gate" in gl_ci

    # Load and unit-test Perforce trigger parser & rejection formatter
    p4_path = repo_root / "templates" / "perforce" / "p4_blendgate_trigger.py"
    spec = importlib.util.spec_from_file_location("p4_blendgate_trigger", p4_path)
    assert spec is not None and spec.loader is not None
    p4_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(p4_mod)

    sample_describe = """Change 4821 by alex@ws_art on 2026/12/02 10:15:00

\tUpdate vendor props for level 3

Affected files ...

... //depot/Game/Art/Props/SM_Crate.blend#3 edit
... //depot/Game/Art/Props/OldProp.fbx#2 delete
... //depot/Game/Art/Props/Notes.txt#1 add
... //depot/Game/Art/Captures/Room.spz#1 add
"""
    desc, files = p4_mod.parse_p4_describe(sample_describe)
    assert "Update vendor props" in desc
    assert files == [
        "//depot/Game/Art/Props/SM_Crate.blend",
        "//depot/Game/Art/Captures/Room.spz",
    ]
    msg = p4_mod.format_p4_rejection_message(
        {
            "assets": [
                {
                    "asset_path": "SM_Crate.blend",
                    "status": "fail",
                    "summary": {"quality_score": 45.0},
                    "findings": [
                        {
                            "status": "fail",
                            "rule_id": "transform.negative_scale",
                            "severity": "error",
                            "object_path": "EXPORT/SM_Crate",
                            "summary": "Negative scale [-1, 1, 1]",
                            "fix": {"hint": "Apply scale in Blender."},
                        }
                    ],
                }
            ]
        },
        "4821",
    )
    assert "changelist 4821" in msg and "transform.negative_scale" in msg


"""Full end-to-end integration tests running against real headless Blender (5.2 LTS / 5.3+)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from blendgate.cli import app
from blendgate.core.batch import run_batch
from blendgate.core.runner import compute_file_sha256
from blendgate.core.scanner import scan_asset
from blendgate.core.watcher import watch_directory
from blendgate.discovery import discover_blender
from blendgate.exit_codes import ExitCode
from blendgate.mcp import call_tool
from blendgate.regression import compare_against_baseline, create_baseline
from blendgate.repairs import apply_with_rescan, build_repair_plan
from blendgate.schemas import validate_against_schema

BLENDER_BIN = discover_blender()
FIXTURE_GEN_SCRIPT = Path(__file__).resolve().parent / "fixtures" / "generate_fixtures.py"

pytestmark = pytest.mark.blender


@pytest.fixture(scope="module")
def generated_fixtures(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if BLENDER_BIN is None:
        pytest.skip("Blender executable not found on host.")
    out_dir = tmp_path_factory.mktemp("blendgate_fixtures")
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
            str(FIXTURE_GEN_SCRIPT),
            "--",
            "--out",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"Fixture generation failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return out_dir


def test_doctor_command_detects_real_blender():
    runner = CliRunner()
    res = runner.invoke(app, ["doctor", "--json"])
    assert res.exit_code == int(ExitCode.PASS)
    payload = json.loads(res.stdout)
    assert payload["found"] is True
    assert payload["version_string"] is not None


@pytest.mark.parametrize(
    ("filename", "expected_status", "expected_exit", "expected_rule_id"),
    [
        ("01_valid_crate.blend", "pass", ExitCode.PASS, None),
        ("02_bad_naming.blend", "fail", ExitCode.FAIL, "naming.object_regex"),
        ("03_duplicate_names.blend", "fail", ExitCode.FAIL, "naming.duplicate_names_in_scope"),
        ("04_empty_mesh.blend", "fail", ExitCode.FAIL, "geometry.empty_mesh"),
        ("05_over_tri_budget.blend", "fail", ExitCode.FAIL, "geometry.triangle_budget"),
        ("06_degenerate_faces.blend", "fail", ExitCode.FAIL, "geometry.degenerate_faces"),
        ("07_loose_elements.blend", "pass", ExitCode.PASS, "geometry.loose_elements"),
        ("08_non_manifold_edges.blend", "pass", ExitCode.PASS, "geometry.non_manifold_edges"),
        ("09_unapplied_scale.blend", "fail", ExitCode.FAIL, "transform.unapplied_scale"),
        ("10_negative_scale.blend", "fail", ExitCode.FAIL, "transform.negative_scale"),
        ("11_wrong_unit_system.blend", "pass", ExitCode.PASS, "scene.unit_system"),
        ("12_missing_uv_layer.blend", "fail", ExitCode.FAIL, "uv.active_layer"),
        ("13_uv_out_of_bounds.blend", "pass", ExitCode.PASS, "uv.out_of_bounds"),
        ("14_uv_zero_area.blend", "pass", ExitCode.PASS, "uv.zero_area_faces"),
        ("15_empty_material_slot.blend", "fail", ExitCode.FAIL, "material.empty_slots"),
        ("16_unassigned_faces.blend", "fail", ExitCode.FAIL, "material.unassigned_faces"),
        ("17_missing_texture_file.blend", "fail", ExitCode.FAIL, "texture.missing_files"),
        ("18_oversized_texture_4k.blend", "pass", ExitCode.PASS, "texture.max_dimension"),
        ("19_wrong_colorspace_role.blend", "pass", ExitCode.PASS, "texture.color_space_role"),
        ("20_excluded_helpers_ignored.blend", "pass", ExitCode.PASS, None),
        ("21_empty_export_scope.blend", "pass", ExitCode.PASS, "scene.empty_scope"),
        ("22_pointcloud_not_checked.blend", "pass", ExitCode.PASS, "scene.uninspected_object_type"),
        ("24_corrupt_file.blend", "error", ExitCode.BLENDER_ERROR, None),
    ],
)
def test_real_blend_fixture_matrix_and_readonly_invariant(
    generated_fixtures: Path,
    filename: str,
    expected_status: str,
    expected_exit: ExitCode,
    expected_rule_id: str | None,
):
    target = generated_fixtures / filename
    before_sha = compute_file_sha256(target)
    before_bytes = target.stat().st_size

    res = scan_asset(target, "unreal-static-prop")

    # Phase 1 Gate: source bytes 100% unchanged!
    assert compute_file_sha256(target) == before_sha
    assert target.stat().st_size == before_bytes
    assert res["source_unchanged"] is True

    # Schema compliance
    assert validate_against_schema(res, "worker-result.schema.json") == []

    assert res["status"] == expected_status
    assert res["exit_code"] == int(expected_exit)

    found_rules = {f["rule_id"] for f in res["findings"]}
    if expected_rule_id is None:
        if expected_status == "pass":
            assert res["summary"]["errors"] == 0
            assert res["summary"]["warnings"] == 0
    else:
        assert expected_rule_id in found_rules


def test_expected_lods_rule_opt_in(generated_fixtures: Path, tmp_path: Path):
    lod_profile = tmp_path / "lods.yaml"
    lod_profile.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: unreal-with-lods
  name: Unreal With LODs
rules:
  export.expected_lods:
    enabled: true
    severity: error
    levels: [LOD0, LOD1, LOD2]
""",
        encoding="utf-8",
    )
    ok_res = scan_asset(generated_fixtures / "23_lods_complete.blend", lod_profile)
    assert ok_res["status"] == "pass"

    fail_res = scan_asset(generated_fixtures / "01_valid_crate.blend", lod_profile)
    assert fail_res["status"] == "fail"
    assert "export.expected_lods" in {f["rule_id"] for f in fail_res["findings"]}


def test_fbx_fresh_session_reimport_and_glb_exported_from_blender(generated_fixtures: Path):
    clean_fbx = scan_asset(generated_fixtures / "28_valid_crate.fbx", "unreal-static-prop")
    assert clean_fbx["adapter"] == "fbx"
    assert clean_fbx["status"] == "pass"
    assert clean_fbx["summary"]["inspected_objects"] >= 1

    bad_fbx = scan_asset(generated_fixtures / "29_bad_scale.fbx", "unreal-static-prop")
    assert bad_fbx["status"] == "fail"
    assert "transform.unapplied_scale" in {f["rule_id"] for f in bad_fbx["findings"]}

    clean_glb = scan_asset(generated_fixtures / "30_valid_crate.glb", "unreal-static-prop")
    assert clean_glb["adapter"] == "glb"
    assert clean_glb["status"] == "pass"


def test_batch_incremental_cache_thumbnails_and_watcher(generated_fixtures: Path, tmp_path: Path):
    drop_dir = tmp_path / "vendor_drop"
    drop_dir.mkdir()
    for fname in ("01_valid_crate.blend", "09_unapplied_scale.blend", "24_corrupt_file.blend", "30_valid_crate.glb"):
        shutil.copy2(generated_fixtures / fname, drop_dir / fname)
    # Copy textures folder so relative refs remain valid
    shutil.copytree(generated_fixtures / "textures", drop_dir / "textures")

    report_dir = tmp_path / "report"

    # First batch run with thumbnails & incremental caching
    r1 = run_batch(
        drop_dir,
        "unreal-static-prop",
        report_dir=report_dir,
        incremental=True,
        render_thumbs=True,
        formats=("json", "html", "sarif"),
    )
    assert r1["summary"]["total_assets"] == 4
    assert r1["summary"]["passed_assets"] == 2
    assert r1["summary"]["failed_assets"] == 1
    assert r1["summary"]["error_assets"] == 1
    assert r1["summary"]["cached_assets"] == 0
    assert (report_dir / "blendgate-report.json").is_file()
    assert (report_dir / "blendgate-report.html").is_file()
    assert (report_dir / "blendgate-report.sarif").is_file()

    # Verify failed asset rendered real PNG evidence thumbnail(s) embedded in HTML
    failed_entry = next(a for a in r1["assets"] if a["asset_path"].endswith("09_unapplied_scale.blend"))
    assert len(failed_entry["thumbnails"]) >= 1
    assert failed_entry["thumbnails"][0]["data_uri"].startswith("data:image/png;base64,")

    # Second run with --incremental reuses cache for non-error assets (3 cached, 1 corrupt retried)
    r2 = run_batch(
        drop_dir,
        "unreal-static-prop",
        report_dir=report_dir,
        incremental=True,
        render_thumbs=True,
    )
    assert r2["summary"]["cached_assets"] == 3

    # Watcher single cycle test
    watch_reports = watch_directory(drop_dir, "unreal-static-prop", report_dir=tmp_path / "watch_out", max_cycles=1, interval_sec=0.1)
    assert len(watch_reports) == 1
    assert (tmp_path / "watch_out" / "blendgate-report.html").is_file()


def test_real_blend_baseline_and_regression_diff(generated_fixtures: Path, tmp_path: Path):
    base_json = tmp_path / "crate_base.json"
    baseline = create_baseline(generated_fixtures / "25_demo_crate_v1_clean.blend", "unreal-static-prop", base_json)
    assert base_json.is_file()
    assert baseline["totals"]["objects"] == 2

    # Compare v2 regressed (tris spiked, 4K tex, pivot shifted, UV lost, UCX removed)
    diff_reg = compare_against_baseline(generated_fixtures / "26_demo_crate_v2_regressed.blend", base_json)
    assert diff_reg["status"] == "regression_fail"
    assert diff_reg["exit_code"] == int(ExitCode.REGRESSION_FAIL)
    dims = {r["dimension"] for r in diff_reg["regressions"]}
    assert "triangle_growth" in dims
    assert "pivot_shift" in dims
    assert "uv_layer_loss" in dims
    assert "texture_resolution_upsize" in dims
    assert "texture_colorspace_change" in dims
    assert "lod_or_collision_loss" in dims

    # Compare v2 re-saved clean (different SHA-256 hash, identical geometry/metrics) -> MUST PASS!
    diff_clean = compare_against_baseline(generated_fixtures / "27_demo_crate_v2_resaved_clean.blend", base_json)
    assert diff_clean["file_hash_changed"] is True
    assert diff_clean["status"] == "pass"
    assert diff_clean["exit_code"] == int(ExitCode.PASS)
    assert diff_clean["regressions"] == []


def test_safe_repair_plan_and_apply_with_backup_and_rescan(generated_fixtures: Path, tmp_path: Path):
    shutil.copytree(generated_fixtures / "textures", tmp_path / "textures")
    target = tmp_path / "31_r2_repairable.blend"
    shutil.copy2(generated_fixtures / "31_r2_repairable.blend", target)
    orig_sha = compute_file_sha256(target)

    # Dry-run plan must NEVER modify source file
    plan = build_repair_plan(target, "unreal-static-prop")
    assert compute_file_sha256(target) == orig_sha
    assert plan["auto_fixable_count"] == 4
    planned_actions = {a["action"] for a in plan["actions"]}
    assert planned_actions == {"apply_scale", "remove_empty_material_slots", "clean_loose_elements", "fix_texture_colorspace"}

    # Refuses without approval
    with pytest.raises(PermissionError):
        apply_with_rescan(target, "unreal-static-prop", approved=False)

    # Apply with explicit approval creates backup and fixes all 4 R2 issues!
    res = apply_with_rescan(target, "unreal-static-prop", approved=True)
    assert Path(res["backup_path"]).is_file()
    assert compute_file_sha256(Path(res["backup_path"])) == orig_sha
    assert len(res["applied"]) == 4
    assert res["status"] == "pass"
    assert res["after_summary"]["errors"] == 0
    assert res["after_summary"]["warnings"] == 0


def test_mcp_and_cli_produce_identical_scan_schema(generated_fixtures: Path):
    target = generated_fixtures / "09_unapplied_scale.blend"
    cli_runner = CliRunner()
    cli_res = cli_runner.invoke(app, ["scan", str(target), "--profile", "unreal-static-prop"])
    assert cli_res.exit_code == int(ExitCode.FAIL)
    cli_json = json.loads(cli_res.stdout)

    mcp_json = call_tool("bg_scan_asset", {"asset_path": str(target), "profile": "unreal-static-prop"})

    assert cli_json["status"] == mcp_json["status"]
    assert cli_json["exit_code"] == mcp_json["exit_code"]
    assert cli_json["policy_hash"] == mcp_json["policy_hash"]
    assert cli_json["findings"] == mcp_json["findings"]
    assert cli_json["inventory"] == mcp_json["inventory"]


@pytest.mark.parametrize(
    ("filename", "expected_status", "expected_rule_id"),
    [
        ("32_unapplied_subsurf_over_budget.blend", "fail", "geometry.triangle_budget"),
        ("32_unapplied_subsurf_over_budget.blend", "fail", "modifiers.unapplied_modifiers"),
        ("33_unapplied_allowed_triangulate.blend", "pass", None),
        ("34_unapplied_mirror_within_budget.blend", "pass", "modifiers.unapplied_modifiers"),
        ("35_inverted_normals_closed.blend", "fail", "geometry.inverted_normals"),
        ("36_inverted_normals_single_face.blend", "fail", "geometry.inverted_normals"),
        ("37_open_plane_clean_normals.blend", "pass", None),
        ("44_packed_textures_valid_1k.blend", "pass", None),
        ("45_packed_texture_oversized_4k.blend", "pass", "texture.max_dimension"),
        ("46_udim_valid_tiles.blend", "pass", None),
        ("47_udim_missing_tile.blend", "fail", "texture.missing_files"),
        ("48_linked_library_valid.blend", "pass", None),
        ("49_linked_library_missing.blend", "fail", "scene.missing_linked_libraries"),
        ("50_complex_hierarchy_nodegroup.blend", "pass", None),
        ("51_nodegroup_hidden_missing_tex.blend", "fail", "texture.missing_files"),
        ("52_highpoly_stress_clean.blend", "pass", None),
    ],
)
def test_complex_production_edge_cases(
    generated_fixtures: Path,
    filename: str,
    expected_status: str,
    expected_rule_id: str | None,
):
    res = scan_asset(generated_fixtures / filename, "unreal-static-prop")
    assert validate_against_schema(res, "worker-result.schema.json") == []
    assert res["status"] == expected_status
    rules = {f["rule_id"] for f in res["findings"]}
    if expected_rule_id is None:
        assert res["summary"]["errors"] == 0
        assert res["summary"]["warnings"] == 0
    else:
        assert expected_rule_id in rules


def test_uv_overlap_and_lightmap_uv2_rules(generated_fixtures: Path, tmp_path: Path):
    strict_uv = tmp_path / "strict_uv.yaml"
    strict_uv.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: unreal-strict-uv
  name: Unreal Strict UV
rules:
  uv.overlap:
    enabled: true
    severity: error
    max_overlap_ratio: 0.02
    exclude_name_patterns:
      - '^(UCX|UBX|USP|UCP)_'
  uv.lightmap_channel:
    enabled: true
    severity: error
    channel_index: 1
    require_in_bounds: true
    max_overlap_ratio: 0.0
    exclude_name_patterns:
      - '^(UCX|UBX|USP|UCP)_'
""",
        encoding="utf-8",
    )

    assert "uv.overlap" not in {f["rule_id"] for f in scan_asset(generated_fixtures / "38_uv_clean_non_overlapping.blend", strict_uv)["findings"]}
    assert "uv.overlap" in {f["rule_id"] for f in scan_asset(generated_fixtures / "39_uv_overlapping_stacked.blend", strict_uv)["findings"]}
    assert scan_asset(generated_fixtures / "40_lightmap_uv2_valid.blend", strict_uv)["status"] == "pass"
    assert scan_asset(generated_fixtures / "50_complex_hierarchy_nodegroup.blend", strict_uv)["status"] == "pass"

    for bad_lm in ("41_lightmap_uv2_missing.blend", "42_lightmap_uv2_overlapping.blend", "43_lightmap_uv2_oob.blend"):
        r = scan_asset(generated_fixtures / bad_lm, strict_uv)
        assert r["status"] == "fail"
        assert "uv.lightmap_channel" in {f["rule_id"] for f in r["findings"]}


def test_inverted_normals_r2_auto_repair(generated_fixtures: Path, tmp_path: Path):
    shutil.copytree(generated_fixtures / "textures", tmp_path / "textures")
    target = tmp_path / "35_inverted_normals_closed.blend"
    shutil.copy2(generated_fixtures / "35_inverted_normals_closed.blend", target)

    plan = build_repair_plan(target, "unreal-static-prop")
    assert any(a["action"] == "recalculate_normals" for a in plan["actions"])

    res = apply_with_rescan(target, "unreal-static-prop", approved=True)
    assert res["status"] == "pass"
    assert res["after_summary"]["errors"] == 0


def test_visual_diff_baseline_thumbnails_and_modifier_triangle_regression(generated_fixtures: Path, tmp_path: Path):
    base_json = tmp_path / "crate_visual_base.json"
    base = create_baseline(
        generated_fixtures / "25_demo_crate_v1_clean.blend",
        "unreal-static-prop",
        base_json,
        render_thumbs=True,
    )
    assert len(base["thumbnails"]) >= 1
    assert base["thumbnails"][0]["data_uri"].startswith("data:image/png;base64,")

    # Compare v2 with unapplied Subsurf modifier -> must auto-render thumbs & catch evaluated triangle growth!
    diff = compare_against_baseline(generated_fixtures / "53_v2_modifier_regression.blend", base_json)
    assert diff["status"] == "regression_fail"
    assert diff["exit_code"] == int(ExitCode.REGRESSION_FAIL)
    assert any(r["dimension"] == "triangle_growth" for r in diff["regressions"])
    assert len(diff["baseline_thumbnails"]) >= 1
    assert len(diff["candidate_thumbnails"]) >= 1


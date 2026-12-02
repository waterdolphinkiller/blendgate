"""BlendGate Launch Demo (§9.1) — 3-Version Sci-Fi Crate Showcase.

Generates three real `.blend` versions using Blender and runs the exact three-act demo:
  1. Version A (Flawed Outsourcing Draft): unapplied scale, missing texture, bad naming
     -> `blendgate batch --render-thumbs` blocks & generates shareable HTML revision checklist.
  2. Version B (AI/Manual Revised with Hidden Regressions): fixes Version A issues, but
     triangle count spikes and texture jumps 1K -> 4K with pivot shift & removed collision proxy
     -> `blendgate compare --against v1_baseline.json` catches every regression (Exit Code 5).
  3. Version C (Compliant Final Delivery): passes both quality gate and baseline diff (Exit Code 0).

Usage:
    uv run python scripts/run_launch_demo.py --out ./demo-output
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from pathlib import Path

from blendgate.core.batch import run_batch
from blendgate.core.scanner import scan_asset
from blendgate.discovery import discover_blender
from blendgate.regression import compare_against_baseline, create_baseline
from blendgate.reports import write_html_report, write_json_report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run BlendGate 3-version Launch Demo")
    parser.add_argument("--out", default="./demo-output", help="Output directory for demo assets & reports")
    args = parser.parse_args()

    blender = discover_blender()
    if blender is None:
        raise SystemExit("Blender executable not found. Install Blender 5.2 LTS / 5.3+ or set BLENDER_EXECUTABLE.")

    out_root = Path(args.out).resolve()
    fixtures_dir = out_root / "fixtures"
    out_root.mkdir(parents=True, exist_ok=True)

    gen_script = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "generate_fixtures.py"
    print(f"[1/4] Generating real Blender assets with {blender} ...")
    env = os.environ.copy()
    env["BLENDER_USER_CONFIG"] = str(out_root / "_bcfg")
    env["BLENDER_USER_CACHE"] = str(out_root / "_bcache")
    env["BLENDER_USER_EXTENSIONS"] = str(out_root / "_bext")
    subprocess.run(
        [
            str(blender),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(gen_script),
            "--",
            "--out",
            str(fixtures_dir),
        ],
        env=env,
        check=True,
    )

    # Act 1: Outsourcing drop audit (Version A flawed + clean reference)
    act1_dir = out_root / "act1_vendor_drop"
    act1_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(fixtures_dir / "textures", act1_dir / "textures", dirs_exist_ok=True)
    shutil.copy2(fixtures_dir / "02_bad_naming.blend", act1_dir / "Crate_VersionA_BadNaming.blend")
    shutil.copy2(fixtures_dir / "09_unapplied_scale.blend", act1_dir / "Crate_VersionA_UnappliedScale.blend")
    shutil.copy2(fixtures_dir / "17_missing_texture_file.blend", act1_dir / "Crate_VersionA_MissingTex.blend")
    shutil.copy2(fixtures_dir / "01_valid_crate.blend", act1_dir / "SM_SciFiCrate_VersionC_Clean.blend")

    print("[2/4] Act 1 — Batch auditing outsourcing delivery & rendering thumbnails ...")
    batch_report = run_batch(
        act1_dir,
        "unreal-static-prop",
        report_dir=out_root / "act1_delivery_report",
        incremental=True,
        render_thumbs=True,
        formats=("json", "html", "sarif"),
        lang="zh",
    )
    print(f"      Act 1 result: status={batch_report['status']} exit_code={batch_report['exit_code']}")
    print(f"      HTML report:  {out_root / 'act1_delivery_report' / 'blendgate-report.html'}")

    # Act 2: Baseline v1 (with visual reference thumbnails) vs Regressed v2 (auto visual diff)
    print("[3/4] Act 2 — Creating v1 visual baseline & catching v2 hidden regressions ...")
    base_json = out_root / "act2_crate_v1.baseline.json"
    create_baseline(
        fixtures_dir / "25_demo_crate_v1_clean.blend",
        "unreal-static-prop",
        base_json,
        render_thumbs=True,
    )
    diff_report = compare_against_baseline(
        fixtures_dir / "26_demo_crate_v2_regressed.blend",
        base_json,
        render_thumbs=True,
    )
    write_json_report(diff_report, out_root / "act2_regression_diff.json")
    write_html_report(diff_report, out_root / "act2_regression_diff.html", kind="regression", lang="zh")
    print(f"      Act 2 result: status={diff_report['status']} exit_code={diff_report['exit_code']} regressions={len(diff_report['regressions'])}")
    print(f"      Diff HTML:    {out_root / 'act2_regression_diff.html'}")

    # Act 3: Final compliant Version C passes gate cleanly
    print("[4/4] Act 3 — Verifying final compliant Version C asset ...")
    final_res = scan_asset(fixtures_dir / "01_valid_crate.blend", "unreal-static-prop")
    write_html_report(final_res, out_root / "act3_final_pass.html", kind="scan", lang="zh")
    print(f"      Act 3 result: status={final_res['status']} exit_code={final_res['exit_code']}")
    print(f"      Final HTML:   {out_root / 'act3_final_pass.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

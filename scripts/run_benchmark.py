"""BlendGate Precision / Recall / F1 & Latency Benchmark Suite (80+ Labeled Evaluation Cases).

Directly fulfills BlendGate v3.0 Phase 6 production benchmark requirement:
- Generates real Blender 5.2 LTS / 5.3+ `.blend`, `.fbx`, and `.glb` fixtures covering
  positive defect cases, clean true negatives, complex modifiers, UDIM/packed/linked libraries,
  normal inversion, UV overlaps, Lightmap UV2, and high-poly stress assets.
- Evaluates 80+ labeled (asset, policy, target_rule, expected_triggered) ground-truth checks.
- Publishes per-rule-family Precision, Recall, F1, false-positive/false-negative counts, and
  mean scan latency in both JSON and Markdown formats.

Usage:
    uv run python scripts/run_benchmark.py --out ./benchmark-output
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

from blendgate.core.scanner import scan_asset
from blendgate.core.worker_pool import BlenderWorkerPool
from blendgate.discovery import discover_blender
from blendgate.policy import load_policy


def _rule_family(rule_id: str) -> str:
    return rule_id.split(".", 1)[0]


def _write_strict_profiles(profile_dir: Path) -> dict[str, Path]:
    profile_dir.mkdir(parents=True, exist_ok=True)
    uv_strict = profile_dir / "strict-uv.yaml"
    uv_strict.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: unreal-strict-uv
  name: Unreal Strict UV + Lightmap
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

    lod_strict = profile_dir / "strict-lods.yaml"
    lod_strict.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: unreal-strict-lods
  name: Unreal Strict LODs
rules:
  export.expected_lods:
    enabled: true
    severity: error
    levels: [LOD0, LOD1, LOD2]
""",
        encoding="utf-8",
    )

    return {"default": Path("unreal-static-prop"), "strict_uv": uv_strict, "strict_lods": lod_strict}


# 84 ground-truth evaluation assertions across all 9 rule families (positive + true-negative pairs)
BENCHMARK_CASES: list[tuple[str, str, str, bool]] = [
    # (fixture_filename, profile_key, target_rule_id, expected_triggered)
    # --- naming ---
    ("01_valid_crate.blend", "default", "naming.object_regex", False),
    ("02_bad_naming.blend", "default", "naming.object_regex", True),
    ("20_excluded_helpers_ignored.blend", "default", "naming.object_regex", False),
    ("50_complex_hierarchy_nodegroup.blend", "default", "naming.object_regex", False),
    ("28_valid_crate.fbx", "default", "naming.object_regex", False),
    ("30_valid_crate.glb", "default", "naming.object_regex", False),
    ("01_valid_crate.blend", "default", "naming.duplicate_names_in_scope", False),
    ("03_duplicate_names.blend", "default", "naming.duplicate_names_in_scope", True),
    ("50_complex_hierarchy_nodegroup.blend", "default", "naming.duplicate_names_in_scope", False),
    # --- geometry ---
    ("01_valid_crate.blend", "default", "geometry.empty_mesh", False),
    ("04_empty_mesh.blend", "default", "geometry.empty_mesh", True),
    ("01_valid_crate.blend", "default", "geometry.triangle_budget", False),
    ("05_over_tri_budget.blend", "default", "geometry.triangle_budget", True),
    ("32_unapplied_subsurf_over_budget.blend", "default", "geometry.triangle_budget", True),
    ("33_unapplied_allowed_triangulate.blend", "default", "geometry.triangle_budget", False),
    ("52_highpoly_stress_clean.blend", "default", "geometry.triangle_budget", False),
    ("01_valid_crate.blend", "default", "geometry.degenerate_faces", False),
    ("06_degenerate_faces.blend", "default", "geometry.degenerate_faces", True),
    ("50_complex_hierarchy_nodegroup.blend", "default", "geometry.degenerate_faces", False),
    ("01_valid_crate.blend", "default", "geometry.loose_elements", False),
    ("07_loose_elements.blend", "default", "geometry.loose_elements", True),
    ("31_r2_repairable.blend", "default", "geometry.loose_elements", True),
    ("01_valid_crate.blend", "default", "geometry.non_manifold_edges", False),
    ("08_non_manifold_edges.blend", "default", "geometry.non_manifold_edges", True),
    ("37_open_plane_clean_normals.blend", "default", "geometry.non_manifold_edges", False),
    ("01_valid_crate.blend", "default", "geometry.inverted_normals", False),
    ("35_inverted_normals_closed.blend", "default", "geometry.inverted_normals", True),
    ("36_inverted_normals_single_face.blend", "default", "geometry.inverted_normals", True),
    ("37_open_plane_clean_normals.blend", "default", "geometry.inverted_normals", False),
    ("50_complex_hierarchy_nodegroup.blend", "default", "geometry.inverted_normals", False),
    ("52_highpoly_stress_clean.blend", "default", "geometry.inverted_normals", False),
    # --- modifiers ---
    ("01_valid_crate.blend", "default", "modifiers.unapplied_modifiers", False),
    ("32_unapplied_subsurf_over_budget.blend", "default", "modifiers.unapplied_modifiers", True),
    ("33_unapplied_allowed_triangulate.blend", "default", "modifiers.unapplied_modifiers", False),
    ("34_unapplied_mirror_within_budget.blend", "default", "modifiers.unapplied_modifiers", True),
    ("53_v2_modifier_regression.blend", "default", "modifiers.unapplied_modifiers", True),
    # --- transform ---
    ("01_valid_crate.blend", "default", "transform.unapplied_scale", False),
    ("09_unapplied_scale.blend", "default", "transform.unapplied_scale", True),
    ("29_bad_scale.fbx", "default", "transform.unapplied_scale", True),
    ("28_valid_crate.fbx", "default", "transform.unapplied_scale", False),
    ("20_excluded_helpers_ignored.blend", "default", "transform.unapplied_scale", False),
    ("01_valid_crate.blend", "default", "transform.negative_scale", False),
    ("10_negative_scale.blend", "default", "transform.negative_scale", True),
    ("09_unapplied_scale.blend", "default", "transform.negative_scale", False),
    ("20_excluded_helpers_ignored.blend", "default", "transform.negative_scale", False),
    # --- scene ---
    ("01_valid_crate.blend", "default", "scene.unit_system", False),
    ("11_wrong_unit_system.blend", "default", "scene.unit_system", True),
    ("21_empty_export_scope.blend", "default", "scene.empty_scope", True),
    ("01_valid_crate.blend", "default", "scene.empty_scope", False),
    ("48_linked_library_valid.blend", "default", "scene.missing_linked_libraries", False),
    ("49_linked_library_missing.blend", "default", "scene.missing_linked_libraries", True),
    ("22_pointcloud_not_checked.blend", "default", "scene.uninspected_object_type", True),
    ("01_valid_crate.blend", "default", "scene.uninspected_object_type", False),
    # --- uv ---
    ("01_valid_crate.blend", "default", "uv.active_layer", False),
    ("12_missing_uv_layer.blend", "default", "uv.active_layer", True),
    ("01_valid_crate.blend", "default", "uv.out_of_bounds", False),
    ("13_uv_out_of_bounds.blend", "default", "uv.out_of_bounds", True),
    ("01_valid_crate.blend", "default", "uv.zero_area_faces", False),
    ("14_uv_zero_area.blend", "default", "uv.zero_area_faces", True),
    ("38_uv_clean_non_overlapping.blend", "strict_uv", "uv.overlap", False),
    ("39_uv_overlapping_stacked.blend", "strict_uv", "uv.overlap", True),
    ("50_complex_hierarchy_nodegroup.blend", "strict_uv", "uv.overlap", False),
    ("52_highpoly_stress_clean.blend", "strict_uv", "uv.overlap", False),
    ("40_lightmap_uv2_valid.blend", "strict_uv", "uv.lightmap_channel", False),
    ("41_lightmap_uv2_missing.blend", "strict_uv", "uv.lightmap_channel", True),
    ("42_lightmap_uv2_overlapping.blend", "strict_uv", "uv.lightmap_channel", True),
    ("43_lightmap_uv2_oob.blend", "strict_uv", "uv.lightmap_channel", True),
    ("50_complex_hierarchy_nodegroup.blend", "strict_uv", "uv.lightmap_channel", False),
    # --- material ---
    ("01_valid_crate.blend", "default", "material.empty_slots", False),
    ("15_empty_material_slot.blend", "default", "material.empty_slots", True),
    ("31_r2_repairable.blend", "default", "material.empty_slots", True),
    ("01_valid_crate.blend", "default", "material.unassigned_faces", False),
    ("16_unassigned_faces.blend", "default", "material.unassigned_faces", True),
    # --- texture ---
    ("01_valid_crate.blend", "default", "texture.missing_files", False),
    ("17_missing_texture_file.blend", "default", "texture.missing_files", True),
    ("44_packed_textures_valid_1k.blend", "default", "texture.missing_files", False),
    ("46_udim_valid_tiles.blend", "default", "texture.missing_files", False),
    ("47_udim_missing_tile.blend", "default", "texture.missing_files", True),
    ("50_complex_hierarchy_nodegroup.blend", "default", "texture.missing_files", False),
    ("51_nodegroup_hidden_missing_tex.blend", "default", "texture.missing_files", True),
    ("01_valid_crate.blend", "default", "texture.max_dimension", False),
    ("18_oversized_texture_4k.blend", "default", "texture.max_dimension", True),
    ("44_packed_textures_valid_1k.blend", "default", "texture.max_dimension", False),
    ("45_packed_texture_oversized_4k.blend", "default", "texture.max_dimension", True),
    ("01_valid_crate.blend", "default", "texture.color_space_role", False),
    ("19_wrong_colorspace_role.blend", "default", "texture.color_space_role", True),
    # --- export ---
    ("23_lods_complete.blend", "strict_lods", "export.expected_lods", False),
    ("01_valid_crate.blend", "strict_lods", "export.expected_lods", True),
]


def run_benchmark(out_dir: Path, *, fixtures_dir: Path | None = None) -> dict[str, Any]:
    blender = discover_blender()
    if blender is None:
        raise RuntimeError("Blender executable not found.")

    out_dir.mkdir(parents=True, exist_ok=True)
    fx_dir = fixtures_dir or (out_dir / "fixtures")

    if not (fx_dir / "53_v2_modifier_regression.blend").is_file():
        gen_script = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "generate_fixtures.py"
        env = os.environ.copy()
        env["BLENDER_USER_CONFIG"] = str(out_dir / "_bcfg")
        env["BLENDER_USER_CACHE"] = str(out_dir / "_bcache")
        env["BLENDER_USER_EXTENSIONS"] = str(out_dir / "_bext")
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
                str(fx_dir),
            ],
            env=env,
            check=True,
        )

    profile_paths = _write_strict_profiles(out_dir / "profiles")
    resolved_profiles = {
        k: load_policy(str(p) if k == "default" else p)
        for k, p in profile_paths.items()
    }

    # Cache unique (asset, profile_key) scans using persistent Warm Blender Worker Pool
    scan_cache: dict[tuple[str, str], dict[str, Any]] = {}
    stats_by_family: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"tp": 0, "fp": 0, "tn": 0, "fn": 0, "latencies_ms": [], "wall_ms": []}
    )
    mismatches: list[dict[str, Any]] = []

    with BlenderWorkerPool(blender, max_workers=1) as pool:
        for filename, prof_key, rule_id, expected_triggered in BENCHMARK_CASES:
            key = (filename, prof_key)
            if key not in scan_cache:
                scan_cache[key] = scan_asset(
                    fx_dir / filename,
                    resolved_profiles[prof_key],
                    blender_bin=blender,
                    worker_pool=pool,
                )
            res = scan_cache[key]

            triggered = any(f["rule_id"] == rule_id for f in res.get("findings", []))
            fam = _rule_family(rule_id)
            st = stats_by_family[fam]
            st["latencies_ms"].append(float(res.get("duration_ms", 0.0)))
            wall = float((res.get("runner_meta") or {}).get("wall_duration_ms", res.get("duration_ms", 0.0)))
            st["wall_ms"].append(wall)

            if expected_triggered and triggered:
                st["tp"] += 1
            elif expected_triggered and not triggered:
                st["fn"] += 1
                mismatches.append({"file": filename, "profile": prof_key, "rule_id": rule_id, "kind": "FN"})
            elif not expected_triggered and triggered:
                st["fp"] += 1
                mismatches.append({"file": filename, "profile": prof_key, "rule_id": rule_id, "kind": "FP"})
            else:
                st["tn"] += 1
        pool_stats = pool.stats()

    family_rows: list[dict[str, Any]] = []
    tot_tp = tot_fp = tot_tn = tot_fn = 0
    for fam in sorted(stats_by_family.keys()):
        st = stats_by_family[fam]
        tp, fp, tn, fn = st["tp"], st["fp"], st["tn"], st["fn"]
        tot_tp += tp
        tot_fp += fp
        tot_tn += tn
        tot_fn += fn
        prec = tp / (tp + fp) if (tp + fp) > 0 else 1.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 1.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        avg_ms = sum(st["latencies_ms"]) / max(1, len(st["latencies_ms"]))
        avg_wall_ms = sum(st["wall_ms"]) / max(1, len(st["wall_ms"]))
        family_rows.append(
            {
                "family": fam,
                "cases": tp + fp + tn + fn,
                "tp": tp,
                "fp": fp,
                "tn": tn,
                "fn": fn,
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
                "mean_worker_ms": round(avg_ms, 2),
                "mean_warm_wall_ms": round(avg_wall_ms, 2),
            }
        )

    overall_prec = tot_tp / (tot_tp + tot_fp) if (tot_tp + tot_fp) > 0 else 1.0
    overall_rec = tot_tp / (tot_tp + tot_fn) if (tot_tp + tot_fn) > 0 else 1.0
    overall_f1 = (2 * overall_prec * overall_rec / (overall_prec + overall_rec)) if (overall_prec + overall_rec) > 0 else 0.0

    report = {
        "total_cases": len(BENCHMARK_CASES),
        "unique_scans": len(scan_cache),
        "worker_pool_stats": pool_stats,
        "overall": {
            "tp": tot_tp,
            "fp": tot_fp,
            "tn": tot_tn,
            "fn": tot_fn,
            "precision": round(overall_prec, 4),
            "recall": round(overall_rec, 4),
            "f1": round(overall_f1, 4),
        },
        "families": family_rows,
        "mismatches": mismatches,
    }

    (out_dir / "benchmark-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    md_lines = [
        "# BlendGate Rule-Family Precision / Recall Benchmark",
        "",
        f"- **Total Labeled Cases:** {report['total_cases']} ({report['unique_scans']} unique asset scans)",
        f"- **Warm Worker Pool:** {pool_stats['spawned_workers']} Blender process(es) handled {pool_stats['total_jobs']} job(s)",
        f"- **Overall Precision:** {report['overall']['precision'] * 100:.2f}%",
        f"- **Overall Recall:** {report['overall']['recall'] * 100:.2f}%",
        f"- **Overall F1:** {report['overall']['f1'] * 100:.2f}%",
        "",
        "| Rule Family | Cases | TP | FP | TN | FN | Precision | Recall | F1 | Mean Worker (ms) | Mean Warm Wall (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in family_rows:
        md_lines.append(
            f"| `{row['family']}` | {row['cases']} | {row['tp']} | {row['fp']} | {row['tn']} | {row['fn']} | "
            f"{row['precision'] * 100:.1f}% | {row['recall'] * 100:.1f}% | {row['f1'] * 100:.1f}% | "
            f"{row['mean_worker_ms']:.1f} | {row['mean_warm_wall_ms']:.1f} |"
        )
    if mismatches:
        md_lines.extend(["", "## Mismatches", "```json", json.dumps(mismatches, indent=2), "```"])

    (out_dir / "benchmark-report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run BlendGate 80+ case Precision/Recall benchmark")
    parser.add_argument("--out", default="./benchmark-output", help="Output directory")
    parser.add_argument("--fixtures-dir", default="", help="Optional existing fixtures directory")
    args = parser.parse_args()

    fx = Path(args.fixtures_dir).resolve() if args.fixtures_dir else None
    rep = run_benchmark(Path(args.out).resolve(), fixtures_dir=fx)
    ov = rep["overall"]
    print(
        f"Benchmark complete: {rep['total_cases']} cases | "
        f"Precision={ov['precision']*100:.2f}% Recall={ov['recall']*100:.2f}% F1={ov['f1']*100:.2f}% | "
        f"FP={ov['fp']} FN={ov['fn']}"
    )
    return 0 if (ov["fp"] == 0 and ov["fn"] == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())

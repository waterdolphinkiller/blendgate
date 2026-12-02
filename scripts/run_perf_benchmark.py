"""BlendGate 2026-2027 Industrial Performance Benchmark:
1. Warm Worker Pool vs Cold Isolated Subprocesses vs SQLite WAL Incremental Cache (batch throughput).
2. NumPy-Vectorized Mesh Inspection Latency across 10k / 100k / 300k / 500k triangle meshes.

Usage:
    .venv/Scripts/python.exe scripts/run_perf_benchmark.py --out ./benchmark-output
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from blendgate.core.batch import run_batch
from blendgate.core.scanner import scan_asset
from blendgate.core.worker_pool import BlenderWorkerPool
from blendgate.discovery import discover_blender
from blendgate.policy import load_policy


def _generate_perf_assets(blender: Path, out_dir: Path, batch_count: int = 12) -> tuple[Path, list[tuple[str, Path]]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    batch_dir = out_dir / "batch_12"
    hp_dir = out_dir / "highpoly"
    batch_dir.mkdir(parents=True, exist_ok=True)
    hp_dir.mkdir(parents=True, exist_ok=True)

    script = out_dir / "_gen_perf.py"
    script.write_text(
        '''import sys
from pathlib import Path
import bpy

batch_dir = Path(sys.argv[sys.argv.index("--") + 1])
hp_dir = Path(sys.argv[sys.argv.index("--") + 2])
batch_count = int(sys.argv[sys.argv.index("--") + 3])

def make_prop_scene(name: str, segments: int, rings: int, out_path: Path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 1.0
    col = bpy.data.collections.new("EXPORT")
    bpy.context.scene.collection.children.link(col)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=rings, radius=1.0)
    obj = bpy.context.active_object
    obj.name = name
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)
    mat = bpy.data.materials.new("M_Perf")
    obj.data.materials.append(mat)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_path))

for i in range(batch_count):
    make_prop_scene(f"SM_Prop_{i:02d}", 32, 16, batch_dir / f"prop_{i:02d}.blend")

tiers = [
    ("10k_tris", 80, 64),      # ~10,080 tris
    ("100k_tris", 256, 200),   # ~101,888 tris
    ("300k_tris", 440, 344),   # ~301,840 tris
    ("500k_tris", 560, 450),   # ~502,880 tris
]
for label, seg, rng in tiers:
    make_prop_scene(f"SM_Stress_{label}", seg, rng, hp_dir / f"{label}.blend")
''',
        encoding="utf-8",
    )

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
            str(script),
            "--",
            str(batch_dir),
            str(hp_dir),
            str(batch_count),
        ],
        env=env,
        check=True,
    )

    hp_files = [
        ("10k_tris", hp_dir / "10k_tris.blend"),
        ("100k_tris", hp_dir / "100k_tris.blend"),
        ("300k_tris", hp_dir / "300k_tris.blend"),
        ("500k_tris", hp_dir / "500k_tris.blend"),
    ]
    return batch_dir, hp_files


def run_perf_benchmark(out_dir: Path) -> dict[str, Any]:
    blender = discover_blender()
    if blender is None:
        raise RuntimeError("Blender executable not found.")

    out_dir.mkdir(parents=True, exist_ok=True)
    batch_dir, hp_files = _generate_perf_assets(blender, out_dir / "perf_assets", batch_count=12)

    # 1. Batch throughput: Cold Isolated (1w) vs Warm Pool (1w) vs Warm Pool (4w) vs SQLite WAL Cache (2nd run)
    t0 = time.perf_counter()
    r_cold = run_batch(
        batch_dir,
        "unreal-static-prop",
        workers=1,
        isolate_per_file=True,
        incremental=False,
        blender_bin=blender,
    )
    cold_ms = round((time.perf_counter() - t0) * 1000, 1)

    t0 = time.perf_counter()
    r_warm1 = run_batch(
        batch_dir,
        "unreal-static-prop",
        workers=1,
        isolate_per_file=False,
        incremental=True,
        cache_dir=out_dir / "perf_cache",
        blender_bin=blender,
    )
    warm1_ms = round((time.perf_counter() - t0) * 1000, 1)

    t0 = time.perf_counter()
    r_cached = run_batch(
        batch_dir,
        "unreal-static-prop",
        workers=1,
        isolate_per_file=False,
        incremental=True,
        cache_dir=out_dir / "perf_cache",
        blender_bin=blender,
    )
    cached_ms = round((time.perf_counter() - t0) * 1000, 1)

    t0 = time.perf_counter()
    r_warm4 = run_batch(
        batch_dir,
        "unreal-static-prop",
        workers=4,
        isolate_per_file=False,
        incremental=False,
        blender_bin=blender,
    )
    warm4_ms = round((time.perf_counter() - t0) * 1000, 1)

    # Measure pure steady-state warm per-asset latency (excluding the 1st worker boot)
    warm_hit_latencies = [
        float((a.get("runner_meta") or {}).get("wall_duration_ms", 0.0))
        for a in r_warm1["assets"]
        if (a.get("runner_meta") or {}).get("warm_hit")
    ]
    cold_latencies = [
        float((a.get("runner_meta") or {}).get("wall_duration_ms", 0.0))
        for a in r_cold["assets"]
    ]
    mean_warm_hit_ms = round(sum(warm_hit_latencies) / max(1, len(warm_hit_latencies)), 1)
    mean_cold_ms = round(sum(cold_latencies) / max(1, len(cold_latencies)), 1)

    # 2. High-Poly NumPy-Vectorized Mesh Stress Benchmark (10k -> 500k triangles)
    hp_policy_path = out_dir / "highpoly_policy.yaml"
    hp_policy_path.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: perf-highpoly
  name: Perf HighPoly
rules:
  geometry.triangle_budget:
    max_triangles: 1000000
  geometry.inverted_normals:
    enabled: true
    severity: error
""",
        encoding="utf-8",
    )
    hp_policy = load_policy(hp_policy_path)
    hp_rows: list[dict[str, Any]] = []

    with BlenderWorkerPool(blender, max_workers=1) as pool:
        # Warm up pool once before timing high-poly scans
        _ = scan_asset(batch_dir / "prop_00.blend", hp_policy, worker_pool=pool)
        for label, path in hp_files:
            res = scan_asset(path, hp_policy, worker_pool=pool)
            inv = res["inventory"][0]
            hp_rows.append(
                {
                    "tier": label,
                    "vertices": inv["vertices"],
                    "faces": inv["faces"],
                    "triangles": inv["triangles"],
                    "status": res["status"],
                    "worker_inspect_ms": res["duration_ms"],
                    "warm_wall_ms": (res.get("runner_meta") or {}).get("wall_duration_ms", 0.0),
                    "vectorized_numpy": (res.get("engine_meta") or {}).get("vectorized_numpy", False),
                }
            )

    summary = {
        "batch_size": 12,
        "batch_modes": {
            "cold_isolated_1w_ms": cold_ms,
            "warm_pool_1w_ms": warm1_ms,
            "warm_pool_4w_ms": warm4_ms,
            "sqlite_wal_cached_ms": cached_ms,
            "cached_assets_hit": r_cached["summary"]["cached_assets"],
            "mean_cold_per_asset_ms": mean_cold_ms,
            "mean_warm_hit_per_asset_ms": mean_warm_hit_ms,
            "warm_per_asset_speedup_x": round(mean_cold_ms / max(0.1, mean_warm_hit_ms), 2),
            "batch_12_warm1_speedup_x": round(cold_ms / max(0.1, warm1_ms), 2),
            "batch_12_cache_speedup_x": round(cold_ms / max(0.1, cached_ms), 2),
            "warm4_assets_passed": r_warm4["summary"]["passed_assets"],
        },
        "highpoly_numpy_tiers": hp_rows,
    }

    (out_dir / "perf-benchmark.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    md = [
        "# BlendGate 2026-2027 Core Engine Performance Benchmark",
        "",
        "## 1. Batch Throughput (12 `.blend` assets)",
        "",
        "| Mode | Total Wall Time (ms) | Mean Per-Asset (ms) | Speedup vs Cold |",
        "|---|---:|---:|---:|",
        f"| Cold Isolated (`--isolated`, 1w) | {cold_ms:,.1f} | {mean_cold_ms:,.1f} | 1.0x |",
        f"| Warm Worker Pool (1w) | {warm1_ms:,.1f} | {mean_warm_hit_ms:,.1f} (steady warm hit) | **{summary['batch_modes']['batch_12_warm1_speedup_x']}x** (per-asset **{summary['batch_modes']['warm_per_asset_speedup_x']}x**) |",
        f"| Warm Worker Pool (4w) | {warm4_ms:,.1f} | — | **{round(cold_ms / max(0.1, warm4_ms), 2)}x** |",
        f"| SQLite WAL Incremental Cache (fast stat-hit) | {cached_ms:,.1f} | {round(cached_ms / 12, 2)} | **{summary['batch_modes']['batch_12_cache_speedup_x']}x** |",
        "",
        "## 2. NumPy-Vectorized High-Poly Mesh Inspection (Zero-`bmesh`)",
        "",
        "| Tier | Vertices | Triangles | Status | Worker Inspect (ms) | Warm Wall (ms) | Vectorized NumPy |",
        "|---|---:|---:|---|---:|---:|---|",
    ]
    for row in hp_rows:
        md.append(
            f"| `{row['tier']}` | {row['vertices']:,} | {row['triangles']:,} | {row['status']} | "
            f"**{row['worker_inspect_ms']:,.1f}** | {row['warm_wall_ms']:,.1f} | {row['vectorized_numpy']} |"
        )

    (out_dir / "perf-benchmark.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="./benchmark-output")
    args = parser.parse_args()
    summary = run_perf_benchmark(Path(args.out).resolve())
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

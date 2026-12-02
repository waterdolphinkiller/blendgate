"""Tests for BlendGate 2026-2027 Industrial Core Engine Upgrades:
1. Typed AssetIR + @register_rule studio custom plugins (--rules-dir) across GLB & .blend.
2. NumPy-vectorized high-poly (100k+ tri) mesh inspection inside Blender 5.3+.
3. Persistent Warm Blender Worker Pool with crash/corrupt isolation & auto-respawn.
4. SQLite WAL incremental cache (fast stat-hit, mtime-drift SHA-256 fallback, --strict-hash,
   plugin hash invalidation) & composable policy packs (includes DAG, cycle & depth checks).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from blendgate.cli import app
from blendgate.core.batch import run_batch
from blendgate.core.cache import CACHE_DB_NAME, IncrementalCache
from blendgate.core.scanner import scan_asset
from blendgate.core.worker_pool import BlenderWorkerPool, shutdown_shared_worker_pools
from blendgate.discovery import discover_blender
from blendgate.exit_codes import ExitCode
from blendgate.mcp import call_tool
from blendgate.policy import PolicyError, load_policy
from tests.test_gltf_adapter import _build_glb

BLENDER_BIN = discover_blender()


# ---------------------------------------------------------------------------
# Pillar 4B: Composable Policy Packs (`includes` DAG)
# ---------------------------------------------------------------------------


def test_policy_includes_composes_multiple_packs_and_overrides(tmp_path: Path):
    studio_policy = tmp_path / "studio-hero-prop.yaml"
    studio_policy.write_text(
        """
schema_version: 1
includes:
  - unreal-static-prop
  - pack-lightmap-uv2
  - pack-lods-strict
profile:
  id: studio-hero-prop
  name: Studio Hero Prop (Composed)
  target_engine: unreal
rules:
  geometry.triangle_budget:
    max_triangles: 8000
""",
        encoding="utf-8",
    )

    resolved = load_policy(studio_policy, validate=True)
    assert resolved.policy_id == "studio-hero-prop"
    assert len(resolved.included_paths) == 3
    assert "includes" not in resolved.data
    assert "extends" not in resolved.data

    # Merged from unreal-static-prop + child override
    assert resolved.data["rules"]["geometry.triangle_budget"]["max_triangles"] == 8000
    assert resolved.data["rules"]["geometry.triangle_budget"]["severity"] == "error"
    assert resolved.data["rules"]["transform.negative_scale"]["enabled"] is True

    # Merged from pack-lightmap-uv2
    assert resolved.data["rules"]["uv.lightmap_channel"]["enabled"] is True
    assert resolved.data["rules"]["uv.lightmap_channel"]["severity"] == "error"

    # Merged from pack-lods-strict
    assert resolved.data["rules"]["export.expected_lods"]["enabled"] is True
    assert resolved.data["rules"]["export.expected_lods"]["levels"] == ["LOD0", "LOD1"]
    assert resolved.data["regression"]["fail_on_lod_or_collision_loss"] is True

    # CLI profile explain exposes included_paths
    runner = CliRunner()
    cli_res = runner.invoke(app, ["profile", "explain", str(studio_policy), "--format", "json"])
    assert cli_res.exit_code == 0
    payload = json.loads(cli_res.stdout)
    assert len(payload["included_paths"]) == 3


def test_policy_includes_diamond_dag_allowed(tmp_path: Path):
    base = tmp_path / "base.yaml"
    base.write_text(
        "schema_version: 1\nprofile:\n  id: base\n  name: Base\nrules:\n  geometry.empty_mesh:\n    enabled: true\n",
        encoding="utf-8",
    )
    left = tmp_path / "left.yaml"
    left.write_text(
        "schema_version: 1\nincludes: [./base.yaml]\nprofile:\n  id: left\n  name: Left\nrules:\n  uv.active_layer:\n    enabled: true\n",
        encoding="utf-8",
    )
    right = tmp_path / "right.yaml"
    right.write_text(
        "schema_version: 1\nincludes: [./base.yaml]\nprofile:\n  id: right\n  name: Right\nrules:\n  transform.negative_scale:\n    enabled: true\n",
        encoding="utf-8",
    )
    top = tmp_path / "top.yaml"
    top.write_text(
        "schema_version: 1\nincludes: [./left.yaml, ./right.yaml]\nprofile:\n  id: top\n  name: Top\nrules: {}\n",
        encoding="utf-8",
    )

    resolved = load_policy(top, validate=True)
    assert "geometry.empty_mesh" in resolved.data["rules"]
    assert "uv.active_layer" in resolved.data["rules"]
    assert "transform.negative_scale" in resolved.data["rules"]


def test_policy_includes_cycle_and_max_depth_rejected(tmp_path: Path):
    a = tmp_path / "a.yaml"
    b = tmp_path / "b.yaml"
    a.write_text("schema_version: 1\nincludes: [./b.yaml]\nprofile:\n  id: a\n  name: A\nrules: {}\n", encoding="utf-8")
    b.write_text("schema_version: 1\nincludes: [./a.yaml]\nprofile:\n  id: b\n  name: B\nrules: {}\n", encoding="utf-8")
    with pytest.raises(PolicyError, match="Circular policy include detected"):
        load_policy(a)

    # Depth 5 chain (> MAX_INCLUDE_DEPTH == 4)
    for i in range(6):
        p = tmp_path / f"d{i}.yaml"
        inc = f"includes: [./d{i + 1}.yaml]\n" if i < 5 else ""
        p.write_text(
            f"schema_version: 1\n{inc}profile:\n  id: d{i}\n  name: D{i}\nrules: {{}}\n",
            encoding="utf-8",
        )
    with pytest.raises(PolicyError, match="Maximum policy include depth"):
        load_policy(tmp_path / "d0.yaml")


# ---------------------------------------------------------------------------
# Pillar 4A: SQLite WAL Incremental Cache
# ---------------------------------------------------------------------------


def test_sqlite_wal_cache_fast_stat_mtime_drift_and_strict_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    asset = _build_glb(tmp_path / "SM_Cached.glb", node_name="SM_Cached", uvs=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)])
    sample_result = scan_asset(asset, "unreal-static-prop")

    with IncrementalCache(tmp_path) as cache:
        assert cache.cache_file.name == CACHE_DB_NAME
        assert cache.cache_file.is_file()

        cache.store(
            asset,
            sample_result,
            policy_hash=sample_result["policy_hash"],
            blender_version="5.3.0",
            render_thumbs=False,
        )
        assert cache.count() == 1

        # 1. Fast stat-hit mode MUST NOT call compute_file_sha256 when (size, mtime_ns) match
        def _forbid_hash(*_args, **_kwargs):
            raise AssertionError("compute_file_sha256 should not be called on fast stat-hit!")

        monkeypatch.setattr("blendgate.core.cache.compute_file_sha256", _forbid_hash)
        hit = cache.lookup(
            asset,
            policy_hash=sample_result["policy_hash"],
            blender_version="5.3.0",
            render_thumbs=False,
            strict_hash=False,
        )
        assert hit is not None
        assert hit["from_cache"] is True

        # 2. strict_hash=True MUST call compute_file_sha256
        with pytest.raises(AssertionError, match="compute_file_sha256"):
            cache.lookup(
                asset,
                policy_hash=sample_result["policy_hash"],
                blender_version="5.3.0",
                render_thumbs=False,
                strict_hash=True,
            )

        # 3. mtime-drift recovery (e.g. Perforce/NAS sync touches mtime without changing bytes)
        monkeypatch.undo()
        st = asset.stat()
        os.utime(asset, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        hit_after_touch = cache.lookup(
            asset,
            policy_hash=sample_result["policy_hash"],
            blender_version="5.3.0",
            render_thumbs=False,
            strict_hash=False,
        )
        assert hit_after_touch is not None
        assert hit_after_touch["from_cache"] is True

        # After recovery, mtime_ns was updated so fast stat-hit works again without hashing!
        monkeypatch.setattr("blendgate.core.cache.compute_file_sha256", _forbid_hash)
        hit_fast_again = cache.lookup(
            asset,
            policy_hash=sample_result["policy_hash"],
            blender_version="5.3.0",
            render_thumbs=False,
            strict_hash=False,
        )
        assert hit_fast_again is not None


def test_sqlite_wal_cache_recovers_from_corrupt_database(tmp_path: Path):
    cache_dir = tmp_path / ".blendgate-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / CACHE_DB_NAME).write_bytes(b"CORRUPT_SQLITE_GARBAGE_BYTES_NOT_A_DB")

    asset = _build_glb(tmp_path / "SM_Heal.glb", node_name="SM_Heal", uvs=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)])
    res = scan_asset(asset, "unreal-static-prop")

    with IncrementalCache(tmp_path) as cache:
        assert cache.recovered_from_corruption is True
        assert cache.count() == 0
        cache.store(asset, res, policy_hash=res["policy_hash"], blender_version="5.3.0", render_thumbs=False)
        cache.save()
        assert cache.count() == 1
        hit = cache.lookup(asset, policy_hash=res["policy_hash"], blender_version="5.3.0", render_thumbs=False)
        assert hit is not None


def test_buggy_custom_plugin_isolated_without_blinding_builtin_rules(tmp_path: Path):
    rules_dir = tmp_path / "buggy_rules"
    rules_dir.mkdir()
    (rules_dir / "crashing_rule.py").write_text(
        '''from blendgate.engine import register_rule

@register_rule("studio.crash_test", scope="object", default_enabled=True, default_severity="error")
def bad_rule(obj, scene, cfg):
    raise ZeroDivisionError("intentional studio plugin bug")
''',
        encoding="utf-8",
    )
    flawed_glb = _build_glb(tmp_path / "bad.glb", node_name="badName", uvs=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)])
    res = scan_asset(flawed_glb, "unreal-static-prop", rules_dirs=[rules_dir])

    # Built-in rules STILL caught the naming defect!
    assert any(f["rule_id"] == "naming.object_regex" and f["status"] == "fail" for f in res["findings"])
    # Crashing plugin was isolated into a structured not_checked finding instead of crashing the scan!
    crash_findings = [f for f in res["findings"] if f["rule_id"] == "studio.crash_test"]
    assert len(crash_findings) == 1
    assert crash_findings[0]["status"] == "not_checked"
    assert "ZeroDivisionError" in crash_findings[0]["summary"]


# ---------------------------------------------------------------------------
# Pillar 1: Custom Studio Rule Plugins (`--rules-dir`) across GLB & CLI
# ---------------------------------------------------------------------------


def _write_studio_rules_dir(rules_dir: Path) -> Path:
    rules_dir.mkdir(parents=True, exist_ok=True)
    plugin_py = rules_dir / "studio_custom_rules.py"
    plugin_py.write_text(
        '''"""Example studio custom BlendGate rule plugin."""

from blendgate.engine import ObjectIR, SceneIR, make_finding, register_rule


@register_rule(
    "studio.require_min_height",
    scope="object",
    default_enabled=True,
    default_severity="error",
)
def check_min_height(obj: ObjectIR, scene: SceneIR, cfg: dict) -> list[dict]:
    min_z = float(cfg.get("min_height", 0.5))
    height = float(obj.dimensions[2]) if len(obj.dimensions) == 3 else 0.0
    if height < min_z:
        return [
            make_finding(
                rule_id="studio.require_min_height",
                severity=cfg.get("severity", "error"),
                asset=scene.asset_name,
                object_path=obj.object_path,
                summary=f"Object '{obj.name}' height ({height:.3f}m) is below studio minimum ({min_z:.3f}m).",
                observed=height,
                expected={"min_height": min_z},
                unit="m",
            )
        ]
    return []
''',
        encoding="utf-8",
    )
    return rules_dir


def test_custom_studio_rule_plugin_runs_on_glb_cli_and_invalidates_cache(tmp_path: Path):
    rules_dir = _write_studio_rules_dir(tmp_path / "studio_rules")

    # 1. `blendgate rules list --rules-dir ...` discovers custom plugin
    runner = CliRunner()
    list_res = runner.invoke(app, ["rules", "list", "--rules-dir", str(rules_dir), "--json"])
    assert list_res.exit_code == 0
    catalog = json.loads(list_res.stdout)
    ids = {r["rule_id"] for r in catalog["rules"]}
    assert "studio.require_min_height" in ids
    assert "geometry.triangle_budget" in ids

    # 2. Build a flat triangle GLB (height Z == 0.0 < 0.5m)
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    flat_glb = _build_glb(assets_dir / "SM_FlatTile.glb", node_name="SM_FlatTile", uvs=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)])

    # Without custom rules -> PASS
    clean_res = scan_asset(flat_glb, "unreal-static-prop")
    assert clean_res["status"] == "pass"

    # With --rules-dir -> custom rule triggers FAIL!
    custom_res = scan_asset(flat_glb, "unreal-static-prop", rules_dirs=[rules_dir])
    assert custom_res["status"] == "fail"
    assert custom_res["engine_meta"]["custom_plugin_rules"] == 1
    assert any(f["rule_id"] == "studio.require_min_height" for f in custom_res["findings"])

    # CLI `blendgate scan --rules-dir` also fails with ExitCode.FAIL
    cli_scan = runner.invoke(
        app,
        ["scan", str(flat_glb), "--profile", "unreal-static-prop", "--rules-dir", str(rules_dir)],
    )
    assert cli_scan.exit_code == int(ExitCode.FAIL)
    assert "studio.require_min_height" in cli_scan.stdout

    # 3. Batch incremental cache invalidates automatically when studio rule plugin code changes
    b1 = run_batch(assets_dir, "unreal-static-prop", incremental=True, rules_dirs=[rules_dir])
    assert b1["summary"]["cached_assets"] == 0
    assert b1["status"] == "fail"

    b2 = run_batch(assets_dir, "unreal-static-prop", incremental=True, rules_dirs=[rules_dir])
    assert b2["summary"]["cached_assets"] == 1

    # Edit rule plugin to lower threshold to 0.0 -> cache MUST miss and now PASS!
    plugin_file = rules_dir / "studio_custom_rules.py"
    plugin_file.write_text(
        plugin_file.read_text(encoding="utf-8").replace("min_z = float(cfg.get(\"min_height\", 0.5))", "min_z = -1.0"),
        encoding="utf-8",
    )
    b3 = run_batch(assets_dir, "unreal-static-prop", incremental=True, rules_dirs=[rules_dir])
    assert b3["summary"]["cached_assets"] == 0
    assert b3["status"] == "pass"


# ---------------------------------------------------------------------------
# Pillars 1, 2, 3 (Real Blender 5.3+): Custom Rules + NumPy 100k+ High-Poly + Warm Pool
# ---------------------------------------------------------------------------


def _generate_blender_test_assets(out_dir: Path) -> dict[str, Path]:
    """Generate small valid, flawed, flat, and 100k+ triangle high-poly .blend files in one Blender call."""
    assert BLENDER_BIN is not None
    out_dir.mkdir(parents=True, exist_ok=True)
    script = out_dir / "_gen_industrial_assets.py"
    script.write_text(
        '''import sys
from pathlib import Path
import bpy

out_dir = Path(sys.argv[sys.argv.index("--") + 1])

def save_clean_cube(name: str, obj_name: str, scale=(1.0, 1.0, 1.0), scale_z_dim=1.0):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.scene.unit_settings.system = "METRIC"
    bpy.context.scene.unit_settings.scale_length = 1.0
    exp_col = bpy.data.collections.new("EXPORT")
    bpy.context.scene.collection.children.link(exp_col)
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    obj = bpy.context.active_object
    obj.name = obj_name
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    exp_col.objects.link(obj)
    if scale_z_dim != 1.0:
        for v in obj.data.vertices:
            v.co.z *= scale_z_dim
        obj.data.update()
    obj.scale = scale
    mat = bpy.data.materials.new("M_Clean")
    obj.data.materials.append(mat)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / name))

save_clean_cube("01_valid.blend", "SM_ValidA")
save_clean_cube("02_valid_b.blend", "SM_ValidB")
save_clean_cube("03_bad_scale.blend", "SM_BadScale", scale=(2.0, 2.0, 2.0))
save_clean_cube("04_flat.blend", "SM_FlatProp", scale_z_dim=0.1)

# High-poly 100,000+ triangle clean UV-mapped mesh (UV sphere 256 x 200 -> ~101,888 triangles!)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.system = "METRIC"
bpy.context.scene.unit_settings.scale_length = 1.0
exp_col = bpy.data.collections.new("EXPORT")
bpy.context.scene.collection.children.link(exp_col)
bpy.ops.mesh.primitive_uv_sphere_add(segments=256, ring_count=200, radius=1.0)
hp = bpy.context.active_object
hp.name = "SM_HighPoly100k"
for c in list(hp.users_collection):
    c.objects.unlink(hp)
exp_col.objects.link(hp)
mat = bpy.data.materials.new("M_HighPoly")
hp.data.materials.append(mat)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "05_highpoly_100k.blend"))

# Multi-shell >50k poly mesh: 60k-face outward sphere + tiny inverted-normal cube merged into one object!
import bmesh
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.system = "METRIC"
bpy.context.scene.unit_settings.scale_length = 1.0
exp_col = bpy.data.collections.new("EXPORT")
bpy.context.scene.collection.children.link(exp_col)
bpy.ops.mesh.primitive_uv_sphere_add(segments=260, ring_count=235, radius=2.0, location=(0, 0, 0))
s1 = bpy.context.active_object
s1.name = "SM_MultiShell60k"
bpy.ops.mesh.primitive_cube_add(size=0.5, location=(5, 0, 0))
s2 = bpy.context.active_object
bm = bmesh.new()
bm.from_mesh(s2.data)
bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
bm.to_mesh(s2.data)
bm.free()
bpy.ops.object.select_all(action='DESELECT')
s1.select_set(True)
s2.select_set(True)
bpy.context.view_layer.objects.active = s1
bpy.ops.object.join()
for c in list(s1.users_collection):
    c.objects.unlink(s1)
exp_col.objects.link(s1)
s1.data.materials.append(bpy.data.materials.new("M_MultiShell"))
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "06_multishell_60k_inverted.blend"))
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
            str(script),
            "--",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"Asset generation failed:\n{proc.stdout}\n{proc.stderr}"
    return {
        "valid_a": out_dir / "01_valid.blend",
        "valid_b": out_dir / "02_valid_b.blend",
        "bad_scale": out_dir / "03_bad_scale.blend",
        "flat": out_dir / "04_flat.blend",
        "highpoly": out_dir / "05_highpoly_100k.blend",
        "multishell_inv": out_dir / "06_multishell_60k_inverted.blend",
    }


@pytest.mark.blender
def test_real_blender_warm_pool_corrupt_respawn_custom_plugin_and_100k_numpy(tmp_path: Path):
    if BLENDER_BIN is None:
        pytest.skip("Blender executable not found on host.")

    assets = _generate_blender_test_assets(tmp_path / "gen")
    rules_dir = _write_studio_rules_dir(tmp_path / "studio_rules")

    # 1. Warm Worker Pool: Batch with valid + flawed + CORRUPT .blend + valid-after-corrupt
    batch_dir = tmp_path / "batch_assets"
    batch_dir.mkdir()
    (batch_dir / "01_valid.blend").write_bytes(assets["valid_a"].read_bytes())
    (batch_dir / "02_corrupt.blend").write_bytes(b"NOT_A_VALID_BLENDER_FILE_12345")
    (batch_dir / "03_bad_scale.blend").write_bytes(assets["bad_scale"].read_bytes())
    (batch_dir / "04_valid_after_corrupt.blend").write_bytes(assets["valid_b"].read_bytes())

    report = run_batch(
        batch_dir,
        "unreal-static-prop",
        workers=1,
        isolate_per_file=False,
        blender_bin=BLENDER_BIN,
    )
    assert report["worker_mode"] == "warm"
    assert report["worker_pool_stats"]["spawned_workers"] == 1
    assert report["summary"]["total_assets"] == 4
    assert report["summary"]["passed_assets"] == 2
    assert report["summary"]["failed_assets"] == 1
    assert report["summary"]["error_assets"] == 1

    by_name = {Path(a["asset_path"]).name: a for a in report["assets"]}
    assert by_name["01_valid.blend"]["status"] == "pass"
    assert by_name["02_corrupt.blend"]["status"] == "error"
    assert by_name["03_bad_scale.blend"]["status"] == "fail"
    assert by_name["04_valid_after_corrupt.blend"]["status"] == "pass"
    assert by_name["04_valid_after_corrupt.blend"]["runner_meta"]["worker_mode"] == "warm"
    assert by_name["04_valid_after_corrupt.blend"]["runner_meta"]["warm_hit"] is True

    # 2. Hard process kill recovery test (simulating C-level segfault inside Blender)
    with BlenderWorkerPool(BLENDER_BIN, max_workers=1) as pool:
        r1 = scan_asset(assets["valid_a"], "unreal-static-prop", worker_pool=pool)
        assert r1["status"] == "pass"
        pid1 = r1["runner_meta"]["worker_pid"]

        # Simulate fatal C segfault by hard-killing the live Blender worker process
        worker_obj = pool._all_workers[0]
        assert worker_obj._proc is not None
        worker_obj._proc.kill()
        worker_obj._proc.wait(timeout=5)

        # Next job MUST automatically respawn a clean Blender worker and succeed!
        r2 = scan_asset(assets["valid_b"], "unreal-static-prop", worker_pool=pool)
        assert r2["status"] == "pass"
        pid2 = r2["runner_meta"]["worker_pid"]
        assert pid2 != pid1
        assert pool.stats()["total_spawns"] == 2

        # 3. Same custom `--rules-dir` plugin executes on real `.blend` too!
        r_flat = scan_asset(assets["flat"], "unreal-static-prop", rules_dirs=[rules_dir], worker_pool=pool)
        assert r_flat["status"] == "fail"
        assert any(f["rule_id"] == "studio.require_min_height" for f in r_flat["findings"])

        # 4. High-Poly 100,000+ triangle NumPy-vectorized stress test!
        hp_policy = tmp_path / "highpoly-policy.yaml"
        hp_policy.write_text(
            """
schema_version: 1
extends: unreal-static-prop
profile:
  id: highpoly-nanite
  name: High-Poly Nanite Stress
rules:
  geometry.triangle_budget:
    max_triangles: 250000
  geometry.inverted_normals:
    enabled: true
    severity: error
""",
            encoding="utf-8",
        )
        r_hp = scan_asset(assets["highpoly"], hp_policy, worker_pool=pool)
        assert r_hp["status"] == "pass", f"Unexpected findings on clean 100k sphere: {r_hp['findings']}"
        assert r_hp["inventory"][0]["triangles"] >= 100_000
        assert r_hp["engine_meta"]["vectorized_numpy"] is True
        assert r_hp["duration_ms"] < 2500.0

        # 5. Multi-shell >50k poly inverted-normal adversarial test (Shiloach-Vishkin exactness!)
        r_ms = scan_asset(assets["multishell_inv"], hp_policy, worker_pool=pool)
        assert r_ms["inventory"][0]["faces"] > 50_000
        inv_findings = [f for f in r_ms["findings"] if f["rule_id"] == "geometry.inverted_normals"]
        assert len(inv_findings) == 1, f"Expected inverted_normals on 60k multi-shell mesh: {r_ms['findings']}"
        assert inv_findings[0]["observed"]["inverted_closed_shells"] == 1

    # 6. Worker memory-recycle test (max_jobs_per_worker=2)
    with BlenderWorkerPool(BLENDER_BIN, max_workers=1, max_jobs_per_worker=2) as recycle_pool:
        p1 = scan_asset(assets["valid_a"], "unreal-static-prop", worker_pool=recycle_pool)["runner_meta"]["worker_pid"]
        p2 = scan_asset(assets["valid_b"], "unreal-static-prop", worker_pool=recycle_pool)["runner_meta"]["worker_pid"]
        p3 = scan_asset(assets["valid_a"], "unreal-static-prop", worker_pool=recycle_pool)["runner_meta"]["worker_pid"]
        assert p1 == p2
        assert p3 != p1
        assert recycle_pool.stats()["total_spawns"] == 2

    # 7. Parallel 2-worker warm pool produces 100% identical findings to 1-worker run
    report_2w = run_batch(batch_dir, "unreal-static-prop", workers=2, isolate_per_file=False, blender_bin=BLENDER_BIN)
    assert report_2w["summary"]["passed_assets"] == report["summary"]["passed_assets"]
    assert report_2w["summary"]["failed_assets"] == report["summary"]["failed_assets"]
    assert report_2w["summary"]["error_assets"] == report["summary"]["error_assets"]

    # 8. MCP bg_scan_asset + bg_repair_plan reuse shared warm pool cleanly
    try:
        m1 = call_tool("bg_scan_asset", {"asset_path": str(assets["valid_a"]), "profile": "unreal-static-prop"})
        m2 = call_tool("bg_scan_asset", {"asset_path": str(assets["valid_b"]), "profile": "unreal-static-prop"})
        rp = call_tool("bg_repair_plan", {"asset_path": str(assets["bad_scale"]), "profile": "unreal-static-prop"})
        assert m1["status"] == "pass"
        assert m2["status"] == "pass"
        assert m2["runner_meta"]["worker_mode"] == "warm"
        assert m2["runner_meta"]["warm_hit"] is True
        assert rp["auto_fixable_count"] >= 1
    finally:
        shutdown_shared_worker_pools()

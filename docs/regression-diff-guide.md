# Baseline & Regression Diff Guide (版本回归对比指南)

When AI agents or artists revise an already-approved asset (`v1` -> `v2`), BlendGate detects hidden structural regressions (triangle spikes, pivot shifts, 2K->4K texture upsizes, colorspace drift, lost UV layers, or removed collision proxies) without false-failing on benign re-saves that only change the file hash.

## 1. Snapshot an Approved Baseline (`v1`)

```bash
blendgate baseline create ./SM_SciFiCrate_v1.blend \
  --profile unreal-static-prop \
  --output ./baselines/SM_SciFiCrate.baseline.json
```

> **Pro Tip:** Add an optional custom property `bg_uid` on key Blender objects so BlendGate maintains 100% deterministic object tracking even if objects are renamed across revisions.

## 2. Compare a Revised Asset (`v2`)

```bash
blendgate compare ./SM_SciFiCrate_v2.blend \
  --against ./baselines/SM_SciFiCrate.baseline.json \
  --format json,html \
  --out ./diff_report/
```

Exit code `5` (`REGRESSION_FAIL`) is returned whenever a configured regression threshold in `regression:` is exceeded.

## 3. Three-Tier Object Matching Strategy

1. **Tier 1 (`bg_uid`, confidence 1.0)**: Matches persistent custom property `bg_uid`.
2. **Tier 2 (`explicit_map` / `path_topology` / `topology_signature`, confidence 0.90–1.0)**: Matches optional `--map rename.json`, hierarchy path + type + topology signature, or exact renamed topology.
3. **Tier 3 (`heuristic_match`, explicit confidence score)**: Geometric bounding-box IoU + center proximity + dimensions similarity for renamed & edited meshes, clearly labeled in JSON and HTML reports.

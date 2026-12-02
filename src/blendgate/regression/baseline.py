"""Approved asset baseline creation and loading."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from blendgate.core.scanner import scan_asset
from blendgate.policy import ResolvedPolicy, load_policy


def build_baseline_from_scan(scan_result: dict[str, Any]) -> dict[str, Any]:
    """Extract a canonical structural baseline snapshot from a completed scan result."""
    if scan_result.get("status") == "error":
        raise RuntimeError(f"Cannot create baseline from failed scan: {scan_result.get('error')}")

    inventory = list(scan_result.get("inventory", []) or [])
    asset_path = str(scan_result.get("asset_path", ""))
    asset_name = Path(asset_path).name if asset_path else "unknown"

    totals = {
        "objects": len(inventory),
        "vertices": sum(int(o.get("vertices", 0)) for o in inventory),
        "edges": sum(int(o.get("edges", 0)) for o in inventory),
        "faces": sum(int(o.get("faces", 0)) for o in inventory),
        "triangles": sum(int(o.get("triangles", 0)) for o in inventory),
        "evaluated_triangles": sum(
            max(int(o.get("triangles", 0)), int(o.get("evaluated_triangles", 0))) for o in inventory
        ),
    }

    baseline: dict[str, Any] = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "blender_version": str(scan_result.get("blender_version", "unknown")),
        "asset_name": asset_name,
        "asset_path": asset_path,
        "asset_format": str(scan_result.get("asset_format", "")),
        "source_sha256": str(scan_result.get("source_sha256", "")),
        "source_bytes": int(scan_result.get("source_bytes", 0)),
        "policy_id": str(scan_result.get("policy_id", "unknown")),
        "policy_hash": str(scan_result.get("policy_hash", "")),
        "resolved_policy": scan_result.get("resolved_policy", {}),
        "scene_meta": scan_result.get("scene_meta", {}),
        "totals": totals,
        "thumbnails": list(scan_result.get("thumbnails", []) or []),
        "objects": inventory,
    }
    return baseline


def create_baseline(
    asset_path: str | Path,
    profile: str | Path | ResolvedPolicy = "generic-static-prop",
    output_path: str | Path | None = None,
    *,
    blender_bin: Path | None = None,
    render_thumbs: bool = False,
    timeout_sec: int = 120,
    worker_pool: Any | None = None,
) -> dict[str, Any]:
    """Scan an approved asset and write its structural baseline JSON snapshot."""
    resolved_policy = profile if isinstance(profile, ResolvedPolicy) else load_policy(profile)
    scan_res = scan_asset(
        asset_path,
        resolved_policy,
        blender_bin=blender_bin,
        timeout_sec=timeout_sec,
        render_thumbs=render_thumbs,
        always_thumbs=render_thumbs,
        embed_thumbs_base64=True,
        include_resolved_policy=True,
        worker_pool=worker_pool,
    )
    baseline = build_baseline_from_scan(scan_res)

    if output_path is not None:
        out = Path(output_path).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(baseline, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        baseline["output_path"] = str(out)

    return baseline


def load_baseline(baseline_path: str | Path) -> dict[str, Any]:
    """Load and validate an existing BlendGate baseline JSON file."""
    path = Path(baseline_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Baseline file not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("objects"), list):
        raise ValueError(f"Invalid BlendGate baseline file format: {path}")
    return data

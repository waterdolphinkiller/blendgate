"""Read-only repair planner categorizing deterministic R2 auto-repairs vs manual R3 fixes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from blendgate.core.scanner import scan_asset
from blendgate.policy import ResolvedPolicy, load_policy

SUPPORTED_R2_ACTIONS = {
    "apply_scale",
    "remove_empty_material_slots",
    "clean_loose_elements",
    "recalculate_normals",
    "fix_texture_colorspace",
    "triangulate_ngons",
    "normalize_skin_weights",
    "limit_bone_influences",
}


def plan_from_scan(scan_result: dict[str, Any]) -> dict[str, Any]:
    """Build a strictly read-only repair proposal plan from an existing scan result."""
    asset_path = str(scan_result.get("asset_path", ""))
    is_blend = Path(asset_path).suffix.lower() == ".blend"

    actions: list[dict[str, Any]] = []
    manual_items: list[dict[str, Any]] = []

    for finding in scan_result.get("findings", []) or []:
        if finding.get("status") != "fail":
            continue
        fix = finding.get("fix") or {}
        action_name = str(fix.get("action") or "")
        risk = str(fix.get("risk_level") or "R3")

        if is_blend and fix.get("available") and risk == "R2" and action_name in SUPPORTED_R2_ACTIONS:
            params: dict[str, Any] = {}
            if action_name == "fix_texture_colorspace":
                obs = finding.get("observed") or {}
                exp = finding.get("expected") or {}
                params = {
                    "image": obs.get("image", ""),
                    "expected_colorspace": exp.get("colorspace", ""),
                }
            elif action_name == "limit_bone_influences":
                exp = finding.get("expected") or {}
                params = {"max_influences": int(exp.get("max_influences", 4))}
            actions.append(
                {
                    "rule_id": finding.get("rule_id"),
                    "object_path": finding.get("object_path"),
                    "action": action_name,
                    "risk_level": "R2",
                    "description": finding.get("summary"),
                    "params": params,
                }
            )
        else:
            manual_items.append(
                {
                    "rule_id": finding.get("rule_id"),
                    "object_path": finding.get("object_path"),
                    "severity": finding.get("severity"),
                    "risk_level": "R3",
                    "summary": finding.get("summary"),
                    "hint": fix.get("hint", "Requires manual artist review and correction."),
                }
            )

    return {
        "schema_version": 1,
        "dry_run": True,
        "source_untouched": True,
        "asset_path": asset_path,
        "policy_id": scan_result.get("policy_id", "unknown"),
        "policy_hash": scan_result.get("policy_hash", ""),
        "auto_fixable_count": len(actions),
        "manual_count": len(manual_items),
        "actions": actions,
        "manual_items": manual_items,
        "before_summary": scan_result.get("summary", {}),
    }


def build_repair_plan(
    asset_path: str | Path,
    profile: str | Path | ResolvedPolicy = "generic-static-prop",
    *,
    blender_bin: Path | None = None,
    timeout_sec: int = 120,
    worker_pool: Any | None = None,
) -> dict[str, Any]:
    """Scan an asset read-only and produce a safe dry-run repair plan."""
    resolved_policy = profile if isinstance(profile, ResolvedPolicy) else load_policy(profile)
    scan_res = scan_asset(
        asset_path,
        resolved_policy,
        blender_bin=blender_bin,
        timeout_sec=timeout_sec,
        include_resolved_policy=False,
        worker_pool=worker_pool,
    )
    if scan_res.get("status") == "error":
        return {
            "schema_version": 1,
            "dry_run": True,
            "source_untouched": True,
            "asset_path": str(Path(asset_path).resolve()),
            "error": scan_res.get("error", "Scan failed."),
            "auto_fixable_count": 0,
            "manual_count": 0,
            "actions": [],
            "manual_items": [],
        }
    return plan_from_scan(scan_res)

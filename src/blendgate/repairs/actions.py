"""Explicit opt-in R2 repair execution with mandatory backup and post-repair re-scan."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from blendgate.core.runner import run_blender_repair
from blendgate.core.scanner import scan_asset
from blendgate.discovery import discover_blender
from blendgate.policy import ResolvedPolicy, load_policy
from blendgate.repairs.planner import build_repair_plan


def apply_with_rescan(
    asset_path: str | Path,
    profile: str | Path | ResolvedPolicy = "generic-static-prop",
    *,
    approved: bool = False,
    backup_dir: str | Path | None = None,
    blender_bin: Path | None = None,
    timeout_sec: int = 120,
    worker_pool: Any | None = None,
) -> dict[str, Any]:
    """Apply approved R2 repairs to a `.blend` file after creating a backup, then re-scan."""
    if not approved:
        raise PermissionError("Refusing to modify asset without explicit approval (approved=True / --yes).")

    target = Path(asset_path).expanduser().resolve()
    if not target.is_file():
        raise FileNotFoundError(f"Asset not found: {target}")
    if target.suffix.lower() != ".blend":
        raise ValueError(f"Auto-repair only supports source .blend files, got '{target.suffix}'.")

    resolved_blender = discover_blender(blender_bin)
    if resolved_blender is None:
        raise RuntimeError("Blender executable not found; required for applying repairs.")

    resolved_policy = profile if isinstance(profile, ResolvedPolicy) else load_policy(profile)
    plan = build_repair_plan(
        target,
        resolved_policy,
        blender_bin=resolved_blender,
        timeout_sec=timeout_sec,
        worker_pool=worker_pool,
    )

    if plan.get("error"):
        return {
            "schema_version": 1,
            "status": "error",
            "error": plan["error"],
            "asset_path": str(target),
        }

    if plan["auto_fixable_count"] == 0:
        return {
            "schema_version": 1,
            "status": "no_op",
            "asset_path": str(target),
            "message": "No supported low-risk (R2) auto-repairs applicable; source file untouched.",
            "plan": plan,
            "backup_path": None,
            "applied": [],
            "skipped": [],
        }

    # Mandatory backup before mutating anything
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    b_dir = Path(backup_dir).expanduser().resolve() if backup_dir else (target.parent / ".blendgate-backups")
    b_dir.mkdir(parents=True, exist_ok=True)
    backup_path = b_dir / f"{target.stem}.backup_{ts}{target.suffix}"
    shutil.copy2(target, backup_path)

    worker_res = run_blender_repair(
        blender_bin=resolved_blender,
        blend_path=target,
        plan=plan,
        timeout_sec=timeout_sec,
    )
    if worker_res.get("status") != "ok":
        # Restore backup automatically if repair worker crashed mid-flight
        shutil.copy2(backup_path, target)
        return {
            "schema_version": 1,
            "status": "error",
            "asset_path": str(target),
            "backup_path": str(backup_path),
            "restored_from_backup": True,
            "error": worker_res.get("error", "Repair worker failed."),
        }

    # Mandatory post-repair verification re-scan
    post_scan = scan_asset(
        target,
        resolved_policy,
        blender_bin=resolved_blender,
        timeout_sec=timeout_sec,
        include_resolved_policy=False,
        worker_pool=worker_pool,
    )

    return {
        "schema_version": 1,
        "status": post_scan.get("status", "unknown"),
        "exit_code": post_scan.get("exit_code", 0),
        "asset_path": str(target),
        "backup_path": str(backup_path),
        "saved": bool(worker_res.get("saved", False)),
        "applied": worker_res.get("applied", []),
        "skipped": worker_res.get("skipped", []),
        "before_summary": plan.get("before_summary", {}),
        "after_summary": post_scan.get("summary", {}),
        "post_scan": post_scan,
    }

"""Public Core Scanner API — single-asset read-only quality gate evaluation."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from blendgate.adapters import DEFAULT_REGISTRY, AdapterRegistry
from blendgate.core.git_diff import is_git_lfs_pointer
from blendgate.discovery import discover_blender
from blendgate.engine import RuleRegistry, SceneIR, build_rule_registry, evaluate_scene_ir
from blendgate.exit_codes import ExitCode
from blendgate.policy import ResolvedPolicy, apply_waivers, load_policy


def _estimate_inventory_resource_metrics(result: dict[str, Any]) -> tuple[float, int, float]:
    """Estimate GPU VRAM MB (compressed 1.0 BPP * 1.333 mipmaps), total material slots, and file size MB."""
    inv = result.get("inventory") or []
    seen_tex: set[tuple[str, str, int, int]] = set()
    vram_bytes = 0.0
    total_slots = 0
    for obj in inv:
        slots = obj.get("material_slots") or []
        total_slots += len(slots)
        for tex in obj.get("textures") or []:
            w = int(tex.get("width", 0))
            h = int(tex.get("height", 0))
            if w <= 0 or h <= 0:
                continue
            key = (str(tex.get("name", "")), str(tex.get("filepath", "")), w, h)
            if key in seen_tex:
                continue
            seen_tex.add(key)
            vram_bytes += float(w) * float(h) * 1.0 * 1.3333
    est_vram_mb = round(vram_bytes / (1024.0 * 1024.0), 3)
    for obj in inv:
        sp = obj.get("splat_metrics")
        if isinstance(sp, dict) and sp.get("estimated_vram_mb"):
            est_vram_mb = round(est_vram_mb + float(sp["estimated_vram_mb"]), 3)
    src_bytes = int(result.get("source_bytes", 0) or 0)
    file_size_mb = round(src_bytes / (1024.0 * 1024.0), 3)
    return (est_vram_mb, total_slots, file_size_mb)


def compute_quality_score(
    *,
    errors: int,
    warnings: int,
    waived: int,
    incomplete_required: bool,
    status_error: bool = False,
) -> tuple[float, str]:
    """Compute a deterministic 0–100 asset quality health score and letter grade (A–F)."""
    if status_error:
        return (0.0, "F")
    score = 100.0 - (errors * 20.0) - (warnings * 5.0) - (waived * 1.0) - (10.0 if incomplete_required else 0.0)
    score = round(max(0.0, min(100.0, score)), 1)
    if score >= 90.0 and errors == 0 and not incomplete_required:
        grade = "A"
    elif score >= 75.0 and errors == 0:
        grade = "B"
    elif score >= 60.0:
        grade = "C"
    elif score >= 40.0:
        grade = "D"
    else:
        grade = "F"
    return (score, grade)


def evaluate_gate(
    result: dict[str, Any],
    policy: dict[str, Any],
    *,
    fail_on_override: str | None = None,
) -> tuple[str, ExitCode]:
    """Compute final deterministic status, quality score, resource telemetry, and ExitCode."""
    est_vram_mb, total_slots, file_size_mb = _estimate_inventory_resource_metrics(result)
    if result.get("status") == "error" or result.get("error"):
        summary = result.setdefault("summary", {})
        summary["waived"] = 0
        summary["quality_score"] = 0.0
        summary["quality_grade"] = "F"
        summary["estimated_vram_mb"] = est_vram_mb
        summary["total_material_slots"] = total_slots
        summary["file_size_mb"] = file_size_mb
        return ("error", ExitCode.BLENDER_ERROR)

    findings = result.get("findings", []) or []
    gate_cfg = policy.get("gate", {}) or {}
    fail_on = fail_on_override or str(gate_cfg.get("fail_on", "error"))
    fail_on_incomplete = bool(gate_cfg.get("fail_on_incomplete_required_checks", True))

    errors = sum(1 for f in findings if f.get("status") == "fail" and f.get("severity") == "error")
    warnings = sum(1 for f in findings if f.get("status") == "fail" and f.get("severity") == "warning")
    infos = sum(1 for f in findings if f.get("status") == "fail" and f.get("severity") == "info")
    not_checked = sum(1 for f in findings if f.get("status") == "not_checked")
    waived = sum(1 for f in findings if f.get("status") == "waived")
    incomplete_required = any(
        f.get("status") == "not_checked" and bool(f.get("required", False))
        for f in findings
    )

    score, grade = compute_quality_score(
        errors=errors,
        warnings=warnings,
        waived=waived,
        incomplete_required=incomplete_required,
    )

    summary = result.setdefault("summary", {})
    summary["total_findings"] = len(findings)
    summary["errors"] = errors
    summary["warnings"] = warnings
    summary["infos"] = infos
    summary["not_checked"] = not_checked
    summary["waived"] = waived
    summary["quality_score"] = score
    summary["quality_grade"] = grade
    summary["estimated_vram_mb"] = est_vram_mb
    summary["total_material_slots"] = total_slots
    summary["file_size_mb"] = file_size_mb

    if errors > 0 or (fail_on == "warning" and warnings > 0):
        return ("fail", ExitCode.FAIL)
    if incomplete_required and fail_on_incomplete:
        return ("incomplete", ExitCode.INCOMPLETE)
    return ("pass", ExitCode.PASS)


def scan_asset(
    asset_path: str | Path,
    profile: str | Path | ResolvedPolicy,
    *,
    fail_on: str | None = None,
    blender_bin: Path | None = None,
    timeout_sec: int = 120,
    render_thumbs: bool = False,
    always_thumbs: bool = False,
    thumb_out_dir: Path | None = None,
    embed_thumbs_base64: bool = True,
    include_resolved_policy: bool = True,
    registry: AdapterRegistry | None = None,
    rules_dirs: Sequence[str | Path] | None = None,
    rule_registry: RuleRegistry | None = None,
    worker_pool: Any | None = None,
    extra_waivers: Sequence[dict[str, Any]] | None = None,
    waiver_today: date | None = None,
) -> dict[str, Any]:
    """Run a deterministic, read-only quality gate scan on a single 3D asset.

    Powers CLI (`blendgate scan`), Batch orchestrator, Baseline creation, Blender addon, and MCP server.
    """
    resolved_asset = Path(asset_path).expanduser().resolve()
    resolved_policy = profile if isinstance(profile, ResolvedPolicy) else load_policy(profile)

    reg = registry or DEFAULT_REGISTRY
    adapter = reg.get_for_path(resolved_asset)
    if adapter is None:
        raise ValueError(
            f"Unsupported asset format '{resolved_asset.suffix}'. "
            f"Supported formats: {', '.join(reg.supported_extensions)}"
        )

    if not resolved_asset.is_file():
        raise FileNotFoundError(f"Asset file not found: {resolved_asset}")

    if is_git_lfs_pointer(resolved_asset):
        lfs_res = {
            "schema_version": 1,
            "adapter": adapter.name,
            "blender_version": "n/a",
            "asset_path": str(resolved_asset),
            "asset_format": resolved_asset.suffix.lower().lstrip("."),
            "policy_id": resolved_policy.policy_id,
            "policy_hash": resolved_policy.policy_hash,
            "resolved_policy": resolved_policy.data if include_resolved_policy else {},
            "scanned_at": datetime.now(timezone.utc).isoformat(),
            "status": "error",
            "exit_code": int(ExitCode.BLENDER_ERROR),
            "duration_ms": 0.0,
            "source_bytes": resolved_asset.stat().st_size,
            "error": (
                f"Git LFS pointer file detected instead of binary 3D asset ({resolved_asset.name}). "
                "Run 'git lfs pull' before auditing."
            ),
            "summary": {
                "inspected_objects": 0,
                "uninspected_objects": 0,
                "total_findings": 0,
                "errors": 0,
                "warnings": 0,
                "infos": 0,
                "not_checked": 0,
                "waived": 0,
                "quality_score": 0.0,
                "quality_grade": "F",
                "estimated_vram_mb": 0.0,
                "total_material_slots": 0,
                "file_size_mb": 0.0,
            },
            "thumbnails": [],
            "inventory": [],
            "findings": [],
        }
        return lfs_res

    resolved_blender: Path | None = None
    if adapter.requires_blender:
        resolved_blender = discover_blender(blender_bin)
        if resolved_blender is None and worker_pool is None:
            return {
                "schema_version": 1,
                "adapter": adapter.name,
                "blender_version": "unknown",
                "asset_path": str(resolved_asset),
                "asset_format": resolved_asset.suffix.lower().lstrip("."),
                "policy_id": resolved_policy.policy_id,
                "policy_hash": resolved_policy.policy_hash,
                "resolved_policy": resolved_policy.data if include_resolved_policy else {},
                "scanned_at": datetime.now(timezone.utc).isoformat(),
                "status": "error",
                "exit_code": int(ExitCode.BLENDER_ERROR),
                "duration_ms": 0.0,
                "error": "Blender executable not found. Set BLENDER_EXECUTABLE or pass --blender.",
                "summary": {
                    "inspected_objects": 0,
                    "uninspected_objects": 0,
                    "total_findings": 0,
                    "errors": 0,
                    "warnings": 0,
                    "infos": 0,
                    "not_checked": 0,
                },
                "thumbnails": [],
                "inventory": [],
                "findings": [],
            }

    active_rules = rule_registry or build_rule_registry(
        rules_dirs=rules_dirs,
        load_entry_points=True,
    )

    result = adapter.inspect(
        resolved_asset,
        resolved_policy.data,
        blender_bin=resolved_blender,
        timeout_sec=timeout_sec,
        render_thumbs=render_thumbs,
        always_thumbs=always_thumbs,
        thumb_out_dir=thumb_out_dir,
        embed_thumbs_base64=embed_thumbs_base64,
        worker_pool=worker_pool,
        extract_only=True,
    )

    # Evaluate unified built-in + custom plugin rules over canonical SceneIR on Host
    raw_ir = result.pop("scene_ir", None)
    if isinstance(raw_ir, dict) and result.get("status") != "error" and not result.get("error"):
        scene_ir = SceneIR.from_dict(raw_ir)
        unified_findings = evaluate_scene_ir(scene_ir, resolved_policy.data, registry=active_rules)
        registered_ids = set(active_rules.rule_ids())
        adapter_extra = [
            f for f in (result.get("findings") or []) if f.get("rule_id") not in registered_ids
        ]
        result["findings"] = unified_findings + adapter_extra
        custom_count = sum(1 for spec in active_rules.list_specs() if spec.plugin_source != "builtin")
        engine_meta = result.setdefault("engine_meta", {})
        engine_meta["unified_ir"] = True
        engine_meta["registered_rules"] = len(active_rules.rule_ids())
        engine_meta["custom_plugin_rules"] = custom_count

    result["policy_id"] = resolved_policy.policy_id
    result["policy_hash"] = resolved_policy.policy_hash
    if include_resolved_policy:
        result["resolved_policy"] = resolved_policy.data
    result["scanned_at"] = datetime.now(timezone.utc).isoformat()

    # Apply auditable time-bound waivers (policy-level + optional project-level waivers)
    combined_waivers = list(resolved_policy.data.get("waivers") or [])
    if extra_waivers:
        combined_waivers.extend(extra_waivers)
    if combined_waivers and result.get("status") != "error" and not result.get("error"):
        updated_findings, _waived_cnt = apply_waivers(
            list(result.get("findings") or []),
            combined_waivers,
            asset_name=resolved_asset.name,
            asset_path=resolved_asset,
            today=waiver_today,
        )
        result["findings"] = updated_findings

    status, exit_code = evaluate_gate(result, resolved_policy.data, fail_on_override=fail_on)
    result["status"] = status
    result["exit_code"] = int(exit_code)
    return result

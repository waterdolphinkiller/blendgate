"""Batch asset directory auditor with warm Blender worker pool, SQLite WAL cache, and custom rules."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from blendgate.adapters import DEFAULT_REGISTRY, AdapterRegistry
from blendgate.core.cache import CACHE_DIR_NAME, IncrementalCache
from blendgate.core.git_diff import discover_git_changed_assets
from blendgate.core.project import ProjectConfig
from blendgate.core.scanner import evaluate_gate, scan_asset
from blendgate.core.worker_pool import BlenderWorkerPool
from blendgate.discovery import discover_blender, probe_blender_version
from blendgate.engine import RuleRegistry, build_rule_registry
from blendgate.exit_codes import ExitCode
from blendgate.policy import ResolvedPolicy, load_policy
from blendgate.reports import write_badge_svg, write_html_report, write_json_report, write_sarif_report

DEFAULT_SKIP_DIRS = {CACHE_DIR_NAME, ".git", "__pycache__", ".venv", "venv", "node_modules"}


def _collect_gltf_sidecars(asset_path: Path) -> list[Path]:
    """Return existing external buffer/image sidecar files safely inside a `.gltf` directory."""
    if asset_path.suffix.lower() != ".gltf":
        return []
    try:
        doc = json.loads(asset_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []
    if not isinstance(doc, dict):
        return []
    base_dir = asset_path.parent.resolve()
    sidecars: list[Path] = []
    seen: set[Path] = set()
    for section in ("buffers", "images"):
        items = doc.get(section)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            uri = item.get("uri")
            if not isinstance(uri, str) or not uri.strip() or uri.startswith("data:"):
                continue
            if "://" in uri:
                continue
            try:
                candidate = (base_dir / uri).resolve()
                if candidate.is_relative_to(base_dir) and candidate.is_file() and candidate not in seen:
                    seen.add(candidate)
                    sidecars.append(candidate)
            except OSError:
                continue
    sidecars.sort()
    return sidecars


def _effective_cache_policy_hash(
    policy_hash: str,
    rules_dirs: Sequence[str | Path] | None,
    extra_waivers: Sequence[dict[str, Any]] | None = None,
    *,
    policy_waivers: Sequence[dict[str, Any]] | None = None,
    asset_path: Path | None = None,
    strict_hash: bool = False,
) -> str:
    """Fold custom rules, waiver expiry state, and external sidecars into cache key."""
    all_waivers = [*(policy_waivers or ()), *(extra_waivers or ())]
    has_expiring_waiver = any(
        isinstance(w, dict) and w.get("expires") is not None and str(w.get("expires")).strip() != ""
        for w in all_waivers
    )
    sidecars = _collect_gltf_sidecars(asset_path) if asset_path is not None else []
    if not rules_dirs and not extra_waivers and not has_expiring_waiver and not sidecars:
        return policy_hash

    h = hashlib.sha256(policy_hash.encode("utf-8"))
    if has_expiring_waiver:
        h.update(b"waiver_utc_date:")
        h.update(datetime.now(timezone.utc).date().isoformat().encode("utf-8"))
    if extra_waivers:
        h.update(
            json.dumps(list(extra_waivers), sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        )
    for raw_dir in rules_dirs or ():
        d = Path(raw_dir).expanduser().resolve()
        if not d.is_dir():
            continue
        for py_file in sorted(d.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            try:
                rel_name = py_file.relative_to(d).as_posix()
                h.update(rel_name.encode("utf-8"))
                h.update(py_file.read_bytes())
            except OSError:
                continue
    for dep in sidecars:
        try:
            st = dep.stat()
            h.update(b"sidecar:")
            h.update(dep.name.encode("utf-8"))
            if strict_hash:
                h.update(dep.read_bytes())
            else:
                h.update(f"{st.st_size}:{st.st_mtime_ns}".encode("ascii"))
        except OSError:
            continue
    return h.hexdigest()


def discover_assets(
    directory: Path,
    *,
    extensions: tuple[str, ...] | None = None,
    exclude_dirs: set[Path] | None = None,
) -> list[Path]:
    """Recursively discover supported 3D asset files in deterministic sorted order."""
    root = directory.resolve()
    exts = {e.lower() for e in (extensions or DEFAULT_REGISTRY.supported_extensions)}
    resolved_excl = {d.resolve() for d in (exclude_dirs or set())}

    found: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in exts:
            continue
        if any(part in DEFAULT_SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if any(path.resolve().is_relative_to(ex) for ex in resolved_excl):
            continue
        found.append(path.resolve())
    return found


def run_batch(
    directory: str | Path,
    profile: str | Path | ResolvedPolicy | None = None,
    *,
    report_dir: str | Path | None = None,
    incremental: bool = False,
    strict_hash: bool = False,
    fail_fast: bool = False,
    fail_on: str | None = None,
    render_thumbs: bool = False,
    blender_bin: Path | None = None,
    workers: int = 1,
    timeout_sec: int = 120,
    formats: tuple[str, ...] = ("json", "html"),
    lang: str | None = None,
    cache_dir: Path | None = None,
    registry: AdapterRegistry | None = None,
    rules_dirs: Sequence[str | Path] | None = None,
    rule_registry: RuleRegistry | None = None,
    isolate_per_file: bool = False,
    worker_pool: BlenderWorkerPool | None = None,
    project_config: ProjectConfig | None = None,
    use_path_profiles: bool = False,
    extra_waivers: Sequence[dict[str, Any]] | None = None,
    changed_since: str | None = None,
    staged: bool = False,
) -> dict[str, Any]:
    """Audit all (or Git-changed) supported 3D assets in `directory` and produce acceptance reports."""
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Directory not found: {root}")

    default_profile_ref: str | Path | ResolvedPolicy = (
        profile
        if profile is not None
        else (
            project_config.resolve_profile_ref(project_config.default_profile)
            if project_config is not None
            else "generic-static-prop"
        )
    )
    resolved_policy = (
        default_profile_ref
        if isinstance(default_profile_ref, ResolvedPolicy)
        else load_policy(default_profile_ref)
    )
    reg = registry or DEFAULT_REGISTRY
    out_dir = Path(report_dir).expanduser().resolve() if report_dir is not None else None
    thumb_dir = (out_dir / "thumbs") if (out_dir is not None and render_thumbs) else None

    exclude_dirs = {out_dir} if out_dir is not None else set()
    if staged or changed_since:
        assets = discover_git_changed_assets(
            root,
            changed_since=changed_since,
            staged=staged,
            extensions=reg.supported_extensions,
        )
    else:
        assets = discover_assets(root, extensions=reg.supported_extensions, exclude_dirs=exclude_dirs)

    combined_rules_dirs: list[str | Path] = list(rules_dirs or ())
    if project_config is not None:
        for rd in project_config.rules_dirs:
            if rd not in combined_rules_dirs:
                combined_rules_dirs.append(rd)

    combined_waivers: list[dict[str, Any]] = []
    if project_config is not None and project_config.waivers:
        combined_waivers.extend(project_config.waivers)
    if extra_waivers:
        combined_waivers.extend(extra_waivers)

    resolved_blender = discover_blender(blender_bin)
    cache = IncrementalCache(root, cache_dir=cache_dir) if incremental else None

    blender_ver = "not_found"
    if resolved_blender is not None:
        cached_ver = cache.get_cached_blender_version(resolved_blender) if cache is not None else None
        if cached_ver is not None:
            blender_ver = cached_ver
        else:
            try:
                blender_ver = probe_blender_version(resolved_blender)
                if cache is not None:
                    cache.store_cached_blender_version(resolved_blender, blender_ver)
            except Exception:  # noqa: BLE001
                blender_ver = "error"

    active_rules = rule_registry or build_rule_registry(
        rules_dirs=combined_rules_dirs or None,
        load_entry_points=True,
    )

    # Resolve per-asset policy (supporting .blendgate.yaml path_profiles glob routing!)
    policy_cache: dict[str, ResolvedPolicy] = {resolved_policy.policy_id: resolved_policy}
    asset_policies: dict[Path, ResolvedPolicy] = {}
    asset_cache_hashes: dict[Path, str] = {}
    routing_active = bool(project_config is not None and project_config.path_profiles and (use_path_profiles or profile is None))

    for asset in assets:
        if routing_active and project_config is not None:
            routed_ref = project_config.resolve_profile_for_asset(asset)
            if routed_ref not in policy_cache:
                policy_cache[routed_ref] = load_policy(routed_ref)
            pol = policy_cache[routed_ref]
        else:
            pol = resolved_policy
        asset_policies[asset] = pol
        asset_cache_hashes[asset] = _effective_cache_policy_hash(
            pol.policy_hash,
            combined_rules_dirs or None,
            combined_waivers or None,
            policy_waivers=pol.data.get("waivers") or None,
            asset_path=asset,
            strict_hash=strict_hash,
        )

    start_ts = time.perf_counter()
    results_by_path: dict[Path, dict[str, Any]] = {}
    to_scan: list[Path] = []

    owned_pool: BlenderWorkerPool | None = None
    active_pool: BlenderWorkerPool | None = worker_pool
    pool_stats: dict[str, int] | None = None
    aborted_early = False

    try:
        for asset in assets:
            pol = asset_policies[asset]
            c_hash = asset_cache_hashes[asset]
            if cache is not None:
                cached = cache.lookup(
                    asset,
                    policy_hash=c_hash,
                    blender_version=blender_ver,
                    render_thumbs=render_thumbs,
                    strict_hash=strict_hash,
                )
                if cached is not None:
                    st, ec = evaluate_gate(cached, pol.data, fail_on_override=fail_on)
                    cached["status"] = st
                    cached["exit_code"] = int(ec)
                    results_by_path[asset] = cached
                    continue
            to_scan.append(asset)

        needs_blender = any(
            (ad := reg.get_for_path(p)) is not None and ad.requires_blender
            for p in to_scan
        )
        if active_pool is None and not isolate_per_file and needs_blender and resolved_blender is not None:
            owned_pool = BlenderWorkerPool(
                resolved_blender,
                max_workers=max(1, int(workers)),
                timeout_sec=timeout_sec,
            )
            active_pool = owned_pool

        def _scan_one(path: Path) -> dict[str, Any]:
            pol = asset_policies[path]
            try:
                return scan_asset(
                    path,
                    pol,
                    fail_on=fail_on,
                    blender_bin=resolved_blender,
                    timeout_sec=timeout_sec,
                    render_thumbs=render_thumbs,
                    thumb_out_dir=thumb_dir,
                    embed_thumbs_base64=True,
                    include_resolved_policy=False,
                    registry=reg,
                    rule_registry=active_rules,
                    worker_pool=active_pool,
                    extra_waivers=combined_waivers or None,
                )
            except Exception as exc:  # noqa: BLE001
                return {
                    "schema_version": 1,
                    "adapter": path.suffix.lower().lstrip("."),
                    "blender_version": blender_ver,
                    "asset_path": str(path),
                    "asset_format": path.suffix.lower().lstrip("."),
                    "policy_id": pol.policy_id,
                    "policy_hash": pol.policy_hash,
                    "status": "error",
                    "exit_code": int(ExitCode.BLENDER_ERROR),
                    "duration_ms": 0.0,
                    "error": str(exc),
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

        if fail_fast or workers <= 1:
            for path in to_scan:
                res = _scan_one(path)
                results_by_path[path] = res
                if cache is not None:
                    cache.store(
                        path,
                        res,
                        policy_hash=asset_cache_hashes[path],
                        blender_version=blender_ver,
                        render_thumbs=render_thumbs,
                    )
                if fail_fast and res.get("status") in {"fail", "error", "incomplete"}:
                    aborted_early = True
                    break
        else:
            with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
                future_map = {pool.submit(_scan_one, p): p for p in to_scan}
                for fut in as_completed(future_map):
                    path = future_map[fut]
                    res = fut.result()
                    results_by_path[path] = res
                    if cache is not None:
                        cache.store(
                            path,
                            res,
                            policy_hash=asset_cache_hashes[path],
                            blender_version=blender_ver,
                            render_thumbs=render_thumbs,
                        )

        if active_pool is not None:
            pool_stats = active_pool.stats()

        if cache is not None:
            cache.save()
    finally:
        if owned_pool is not None:
            owned_pool.close()
        if cache is not None:
            cache.close()

    ordered_results = [results_by_path[p] for p in assets if p in results_by_path]
    total_assets = len(ordered_results)
    passed_assets = sum(1 for r in ordered_results if r.get("status") == "pass")
    failed_assets = sum(1 for r in ordered_results if r.get("status") == "fail")
    error_assets = sum(1 for r in ordered_results if r.get("status") == "error")
    incomplete_assets = sum(1 for r in ordered_results if r.get("status") == "incomplete")
    cached_assets = sum(1 for r in ordered_results if r.get("from_cache"))

    total_errors = sum(int((r.get("summary") or {}).get("errors", 0)) for r in ordered_results)
    total_warnings = sum(int((r.get("summary") or {}).get("warnings", 0)) for r in ordered_results)
    total_not_checked = sum(int((r.get("summary") or {}).get("not_checked", 0)) for r in ordered_results)
    total_waived = sum(int((r.get("summary") or {}).get("waived", 0)) for r in ordered_results)
    scores = [float((r.get("summary") or {}).get("quality_score", 100.0)) for r in ordered_results]
    avg_score = round(sum(scores) / len(scores), 1) if scores else 100.0
    total_vram_mb = round(
        sum(float((r.get("summary") or {}).get("estimated_vram_mb", 0.0)) for r in ordered_results),
        3,
    )
    pass_rate = round((passed_assets / total_assets) * 100.0, 2) if total_assets > 0 else 100.0

    if failed_assets > 0:
        overall_status = "fail"
        exit_code = ExitCode.FAIL
    elif error_assets > 0:
        overall_status = "error"
        exit_code = ExitCode.BLENDER_ERROR
    elif incomplete_assets > 0:
        overall_status = "incomplete"
        exit_code = ExitCode.INCOMPLETE
    else:
        overall_status = "pass"
        exit_code = ExitCode.PASS

    batch_report: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "blender_version": blender_ver,
        "root_directory": str(root),
        "policy_id": resolved_policy.policy_id,
        "policy_hash": resolved_policy.policy_hash,
        "resolved_policy": resolved_policy.data,
        "incremental": incremental,
        "strict_hash": strict_hash,
        "worker_mode": "isolated" if isolate_per_file else "warm",
        "git_diff_mode": "staged" if staged else (changed_since or "full"),
        "path_profiles_active": routing_active,
        "fail_fast": fail_fast,
        "aborted_early": aborted_early,
        "status": overall_status,
        "exit_code": int(exit_code),
        "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
        "summary": {
            "total_assets": total_assets,
            "passed_assets": passed_assets,
            "failed_assets": failed_assets,
            "error_assets": error_assets,
            "incomplete_assets": incomplete_assets,
            "cached_assets": cached_assets,
            "pass_rate_pct": pass_rate,
            "total_errors": total_errors,
            "total_warnings": total_warnings,
            "total_not_checked": total_not_checked,
            "total_waived": total_waived,
            "average_quality_score": avg_score,
            "total_estimated_vram_mb": total_vram_mb,
        },
        "assets": ordered_results,
    }
    if pool_stats is not None:
        batch_report["worker_pool_stats"] = pool_stats

    written_reports: dict[str, str] = {}
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        norm_formats = {f.strip().lower() for f in formats}
        if "json" in norm_formats:
            p = write_json_report(batch_report, out_dir / "blendgate-report.json")
            written_reports["json"] = str(p)
        if "html" in norm_formats:
            p = write_html_report(batch_report, out_dir / "blendgate-report.html", kind="batch", lang=lang)
            written_reports["html"] = str(p)
        if "sarif" in norm_formats:
            p = write_sarif_report(batch_report, out_dir / "blendgate-report.sarif")
            written_reports["sarif"] = str(p)
        if "badge" in norm_formats:
            p = write_badge_svg(batch_report, out_dir / "blendgate-badge.svg")
            written_reports["badge"] = str(p)
        batch_report["written_reports"] = written_reports

    return batch_report

"""Zero-dependency polling folder / NAS watcher with persistent warm Blender pool & SQLite cache."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from blendgate.core.batch import discover_assets, run_batch
from blendgate.core.project import ProjectConfig
from blendgate.core.worker_pool import BlenderWorkerPool
from blendgate.discovery import discover_blender
from blendgate.policy import ResolvedPolicy, load_policy


def _snapshot_directory(directory: Path, exclude_dirs: set[Path]) -> dict[Path, tuple[int, int]]:
    snap: dict[Path, tuple[int, int]] = {}
    for path in discover_assets(directory, exclude_dirs=exclude_dirs):
        try:
            st = path.stat()
            snap[path] = (st.st_size, st.st_mtime_ns)
        except OSError:
            continue
    return snap


def watch_directory(
    directory: str | Path,
    profile: str | Path | ResolvedPolicy | None = None,
    *,
    report_dir: str | Path = "./blendgate-report",
    interval_sec: float = 3.0,
    render_thumbs: bool = False,
    fail_on: str | None = None,
    blender_bin: Path | None = None,
    workers: int = 1,
    max_cycles: int | None = None,
    on_audit: Callable[[dict[str, Any]], None] | None = None,
    rules_dirs: Sequence[str | Path] | None = None,
    isolate_per_file: bool = False,
    strict_hash: bool = False,
    project_config: ProjectConfig | None = None,
    use_path_profiles: bool = False,
) -> list[dict[str, Any]]:
    """Watch a local or NAS drop folder and run incremental BlendGate batch audits on changes.

    Reuses a persistent warm Blender worker pool across poll cycles for near-instant
    re-audits whenever an artist drops a revised asset into the folder.
    """
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Watch directory not found: {root}")

    resolved_policy: ResolvedPolicy | None
    if profile is None:
        resolved_policy = None
    elif isinstance(profile, ResolvedPolicy):
        resolved_policy = profile
    else:
        resolved_policy = load_policy(profile)
    out_dir = Path(report_dir).expanduser().resolve()
    exclude_dirs = {out_dir}

    resolved_blender = discover_blender(blender_bin)
    warm_pool: BlenderWorkerPool | None = None
    if not isolate_per_file and resolved_blender is not None:
        warm_pool = BlenderWorkerPool(resolved_blender, max_workers=max(1, int(workers)))

    previous_snap: dict[Path, tuple[int, int]] | None = None
    reports: list[dict[str, Any]] = []
    cycles = 0

    try:
        while True:
            current_snap = _snapshot_directory(root, exclude_dirs)
            if previous_snap is None or current_snap != previous_snap:
                report = run_batch(
                    root,
                    resolved_policy,
                    report_dir=out_dir,
                    incremental=True,
                    strict_hash=strict_hash,
                    fail_on=fail_on,
                    render_thumbs=render_thumbs,
                    blender_bin=resolved_blender,
                    workers=workers,
                    rules_dirs=rules_dirs,
                    isolate_per_file=isolate_per_file,
                    worker_pool=warm_pool,
                    project_config=project_config,
                    use_path_profiles=use_path_profiles,
                )
                reports.append(report)
                if on_audit is not None:
                    on_audit(report)
                previous_snap = current_snap

            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            time.sleep(max(0.1, float(interval_sec)))
    finally:
        if warm_pool is not None:
            warm_pool.close()

    return reports

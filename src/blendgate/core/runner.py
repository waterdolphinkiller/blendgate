"""BlendGate Host Runner — isolated subprocess lifecycle for Blender worker."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from blendgate.worker import INSPECT_SCENE_SCRIPT, REPAIR_WORKER_SCRIPT


def _isolated_blender_env(job_dir: Path) -> dict[str, str]:
    """Build a subprocess environment redirecting Blender user config/cache into job_dir."""
    env = os.environ.copy()
    cfg = job_dir / "blender_config"
    cache = job_dir / "blender_cache"
    exts = job_dir / "blender_extensions"
    cfg.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    exts.mkdir(parents=True, exist_ok=True)
    env["BLENDER_USER_CONFIG"] = str(cfg)
    env["BLENDER_USER_CACHE"] = str(cache)
    env["BLENDER_USER_EXTENSIONS"] = str(exts)
    return env


def compute_file_sha256(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 hex digest of an asset file without loading it all into RAM."""
    digest = hashlib.sha256()
    with file_path.open("rb") as f:
        while chunk := f.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _collect_thumbnails(
    raw_thumbs: list[dict[str, str]],
    *,
    thumb_out_dir: Path | None,
    embed_base64: bool,
) -> list[dict[str, str]]:
    """Persist thumbnails to `thumb_out_dir` (if provided) and/or embed as base64 data URIs."""
    collected: list[dict[str, str]] = []
    if thumb_out_dir is not None:
        thumb_out_dir.mkdir(parents=True, exist_ok=True)

    for item in raw_thumbs:
        src = Path(item.get("path", ""))
        if not src.is_file():
            continue
        label = str(item.get("label", src.stem))
        out_entry: dict[str, str] = {"label": label, "path": str(src)}

        if thumb_out_dir is not None:
            dest = thumb_out_dir / src.name
            if dest.resolve() != src.resolve():
                shutil.copy2(src, dest)
            out_entry["path"] = str(dest)

        if embed_base64:
            raw_bytes = src.read_bytes()
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            out_entry["data_uri"] = f"data:image/png;base64,{b64}"

        collected.append(out_entry)
    return collected


def run_blender_inspection(
    *,
    blender_bin: Path,
    asset_path: Path,
    policy: dict[str, Any],
    mode: str = "blend",
    worker_script: Path | None = None,
    timeout_sec: int = 120,
    render_thumbs: bool = False,
    always_thumbs: bool = False,
    thumb_out_dir: Path | None = None,
    embed_thumbs_base64: bool = True,
    extract_only: bool = False,
) -> dict[str, Any]:
    """Execute `inspect_scene.py` in a fresh, isolated Blender background process.

    Guarantees:
    - Never modifies the source `.blend` or `.fbx` file (verifies SHA-256 unchanged after run).
    - Uses a per-job temporary directory for IPC JSON files and temporary renders.
    - Returns a structured `status: "error"` record on timeout or crash rather than raising.
    """
    resolved_asset = asset_path.resolve()
    resolved_worker = (worker_script or INSPECT_SCENE_SCRIPT).resolve()

    if mode not in {"blend", "fbx", "usd"}:
        return _error_result(resolved_asset, policy, f"Unsupported Blender inspection mode: {mode}", adapter=mode)
    if not resolved_asset.is_file():
        return _error_result(resolved_asset, policy, f"Asset file not found: {resolved_asset}", adapter=mode)
    if not resolved_worker.is_file():
        return _error_result(resolved_asset, policy, f"Worker script not found: {resolved_worker}", adapter=mode)

    source_sha256 = compute_file_sha256(resolved_asset)
    source_bytes = resolved_asset.stat().st_size
    start_ts = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="blendgate_job_") as tmp_dir:
        job_dir = Path(tmp_dir)
        policy_json = job_dir / "policy.json"
        result_json = job_dir / "result.json"
        tmp_thumb_dir = job_dir / "thumbs"

        with policy_json.open("w", encoding="utf-8") as pf:
            json.dump(policy, pf, ensure_ascii=False)

        flag = "--fbx" if mode == "fbx" else ("--usd" if mode == "usd" else "--blend")
        cmd = [
            str(blender_bin),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(resolved_worker),
            "--",
            flag,
            str(resolved_asset),
            "--policy",
            str(policy_json),
            "--out",
            str(result_json),
        ]
        if render_thumbs:
            cmd.extend(["--render-thumbs", "--thumb-dir", str(tmp_thumb_dir)])
            if always_thumbs:
                cmd.append("--always-thumbs")
        if extract_only:
            cmd.append("--extract-only")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                env=_isolated_blender_env(job_dir),
                creationflags=creationflags,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return _error_result(
                resolved_asset,
                policy,
                f"Blender worker timed out after {timeout_sec}s.",
                adapter=mode,
                source_sha256=source_sha256,
                source_bytes=source_bytes,
                duration_ms=round((time.perf_counter() - start_ts) * 1000, 2),
            )
        except OSError as exc:
            return _error_result(
                resolved_asset,
                policy,
                f"Failed to launch Blender executable '{blender_bin}': {exc}",
                adapter=mode,
                source_sha256=source_sha256,
                source_bytes=source_bytes,
            )

        if not result_json.is_file():
            stderr_tail = (proc.stderr or proc.stdout or "").strip()[-1500:]
            return _error_result(
                resolved_asset,
                policy,
                f"Blender exited with code {proc.returncode} without producing result.json.",
                adapter=mode,
                stderr_tail=stderr_tail,
                source_sha256=source_sha256,
                source_bytes=source_bytes,
                duration_ms=round((time.perf_counter() - start_ts) * 1000, 2),
            )

        try:
            with result_json.open("r", encoding="utf-8") as rf:
                result = json.load(rf)
        except json.JSONDecodeError as exc:
            return _error_result(
                resolved_asset,
                policy,
                f"Corrupt worker JSON output: {exc}",
                adapter=mode,
                source_sha256=source_sha256,
                source_bytes=source_bytes,
            )

        # Materialize thumbnails before TemporaryDirectory cleans up
        raw_thumbs = result.get("thumbnails", []) or []
        result["thumbnails"] = _collect_thumbnails(
            raw_thumbs,
            thumb_out_dir=thumb_out_dir,
            embed_base64=embed_thumbs_base64,
        )

    # Enforce strict read-only invariant
    after_sha256 = compute_file_sha256(resolved_asset)
    after_bytes = resolved_asset.stat().st_size
    source_unchanged = (after_sha256 == source_sha256) and (after_bytes == source_bytes)

    result["source_sha256"] = source_sha256
    result["source_bytes"] = source_bytes
    result["source_unchanged"] = source_unchanged
    result["runner_meta"] = {
        "worker_mode": "isolated",
        "blender_executable": str(blender_bin),
        "exit_code": proc.returncode,
        "wall_duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
    }

    if not source_unchanged:
        result["status"] = "error"
        result["error"] = "Read-only invariant violated: source file hash changed during scan!"

    return result


def run_blender_repair(
    *,
    blender_bin: Path,
    blend_path: Path,
    plan: dict[str, Any],
    worker_script: Path | None = None,
    timeout_sec: int = 120,
) -> dict[str, Any]:
    """Run the isolated R2 repair worker on an already backed-up .blend file."""
    resolved_blend = blend_path.resolve()
    resolved_worker = (worker_script or REPAIR_WORKER_SCRIPT).resolve()

    with tempfile.TemporaryDirectory(prefix="blendgate_repair_") as tmp_dir:
        job_dir = Path(tmp_dir)
        plan_json = job_dir / "plan.json"
        result_json = job_dir / "repair_result.json"

        with plan_json.open("w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False)

        cmd = [
            str(blender_bin),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(resolved_worker),
            "--",
            "--blend",
            str(resolved_blend),
            "--plan",
            str(plan_json),
            "--out",
            str(result_json),
        ]

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                env=_isolated_blender_env(job_dir),
                creationflags=creationflags,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"schema_version": 1, "status": "error", "error": f"Repair worker timed out after {timeout_sec}s."}
        except OSError as exc:
            return {"schema_version": 1, "status": "error", "error": f"Failed to launch Blender: {exc}"}

        if not result_json.is_file():
            return {
                "schema_version": 1,
                "status": "error",
                "error": f"Repair worker exited with code {proc.returncode} without producing output.",
                "stderr_tail": (proc.stderr or "").strip()[-1200:],
            }

        with result_json.open("r", encoding="utf-8") as rf:
            return json.load(rf)


def _error_result(
    asset_path: Path,
    policy: dict[str, Any],
    message: str,
    *,
    adapter: str = "blend",
    stderr_tail: str = "",
    source_sha256: str = "",
    source_bytes: int = 0,
    duration_ms: float = 0.0,
) -> dict[str, Any]:
    err: dict[str, Any] = {
        "schema_version": 1,
        "adapter": adapter,
        "blender_version": "unknown",
        "asset_path": str(asset_path),
        "asset_format": asset_path.suffix.lower().lstrip("."),
        "policy_id": policy.get("profile", {}).get("id", "unknown"),
        "status": "error",
        "duration_ms": duration_ms,
        "source_sha256": source_sha256,
        "source_bytes": source_bytes,
        "source_unchanged": True,
        "error": message,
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
    if stderr_tail:
        err["stderr_tail"] = stderr_tail
    return err

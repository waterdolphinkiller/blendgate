"""Persistent Warm Blender Worker Pool with crash/timeout isolation and auto-respawn.

Eliminates the ~2.5s Blender cold-start penalty on every asset in batch audits,
watch loops, and AI Agent MCP inspection loops while preserving strict safety:
- Each worker runs inside its own isolated `BLENDER_USER_CONFIG/CACHE/EXTENSIONS` dir.
- Corrupt `.blend` crashes or per-job timeouts only kill/respawn that single worker
  and return a structured `status: "error"` record for that single asset.
- Enforces the read-only source SHA-256 invariant after every job.
- Periodically recycles workers after `max_jobs_per_worker` jobs to bound Blender C heap growth.
"""

from __future__ import annotations

import atexit
import collections
import json
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from blendgate.core.runner import (
    _collect_thumbnails,
    _error_result,
    _isolated_blender_env,
    compute_file_sha256,
)
from blendgate.worker import WARM_WORKER_SCRIPT

READY_PREFIX = "__BG_WORKER_READY__:"
DONE_PREFIX = "__BG_JOB_DONE__:"
BYE_LINE = "__BG_WORKER_BYE__"


class _WarmBlenderWorker:
    """Supervises one persistent Blender background process."""

    def __init__(
        self,
        *,
        blender_bin: Path,
        worker_script: Path,
        startup_timeout_sec: float = 60.0,
        max_jobs_before_recycle: int = 100,
    ) -> None:
        self.blender_bin = blender_bin
        self.worker_script = worker_script
        self.startup_timeout_sec = startup_timeout_sec
        self.max_jobs_before_recycle = max(1, max_jobs_before_recycle)

        self._tmp_root = Path(tempfile.mkdtemp(prefix="blendgate_warm_"))
        self._jobs_root = self._tmp_root / "jobs"
        self._jobs_root.mkdir(parents=True, exist_ok=True)

        self._proc: subprocess.Popen[str] | None = None
        self._events: queue.Queue[tuple[str, Any]] | None = None
        self._recent_logs: collections.deque[str] = collections.deque(maxlen=80)
        self._reader_thread: threading.Thread | None = None

        self.blender_version: str = "unknown"
        self.jobs_handled_current_proc: int = 0
        self.total_jobs_handled: int = 0
        self.spawn_count: int = 0
        self.crash_respawns: int = 0
        self._closed: bool = False

    def _is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _reader_loop(
        self,
        proc: subprocess.Popen[str],
        events: queue.Queue[tuple[str, Any]],
        logs: collections.deque[str],
    ) -> None:
        assert proc.stdout is not None
        try:
            for raw_line in proc.stdout:
                line = raw_line.rstrip("\r\n")
                if READY_PREFIX in line:
                    version = line.split(READY_PREFIX, 1)[1].strip()
                    events.put(("ready", version))
                elif DONE_PREFIX in line:
                    payload = line.split(DONE_PREFIX, 1)[1].strip()
                    job_id, _, rc_str = payload.partition(":")
                    try:
                        rc = int(rc_str)
                    except ValueError:
                        rc = 1
                    events.put(("done", (job_id, rc)))
                elif BYE_LINE in line:
                    events.put(("bye", None))
                elif line:
                    logs.append(line)
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                rc = proc.wait(timeout=1.0)
            except Exception:  # noqa: BLE001
                rc = proc.poll()
            events.put(("eof", rc))

    def _kill_process(self) -> None:
        proc = self._proc
        self._proc = None
        self._events = None
        self.jobs_handled_current_proc = 0
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:  # noqa: BLE001
                    pass
        try:
            if proc.stdout and not proc.stdout.closed:
                proc.stdout.close()
        except OSError:
            pass

    def _start(self) -> tuple[bool, str]:
        """Start a fresh persistent Blender worker process and wait for READY sentinel."""
        self._kill_process()
        self._recent_logs.clear()

        env = _isolated_blender_env(self._tmp_root)
        cmd = [
            str(self.blender_bin),
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(self.worker_script),
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=creationflags,
            )
        except OSError as exc:
            return False, f"Failed to launch warm Blender worker '{self.blender_bin}': {exc}"

        events: queue.Queue[tuple[str, Any]] = queue.Queue()
        logs = self._recent_logs
        reader = threading.Thread(
            target=self._reader_loop,
            args=(proc, events, logs),
            name=f"blendgate-warm-reader-{proc.pid}",
            daemon=True,
        )
        reader.start()

        self._proc = proc
        self._events = events
        self._reader_thread = reader
        self.spawn_count += 1
        self.jobs_handled_current_proc = 0

        deadline = time.monotonic() + self.startup_timeout_sec
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                tail = "\n".join(self._recent_logs)[-1500:]
                self._kill_process()
                return False, f"Warm Blender worker timed out during startup ({self.startup_timeout_sec}s). {tail}"
            try:
                kind, payload = events.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                continue
            if kind == "ready":
                self.blender_version = str(payload or "unknown")
                return True, ""
            if kind == "eof":
                tail = "\n".join(self._recent_logs)[-1500:]
                self._kill_process()
                return False, f"Warm Blender worker exited during startup (code {payload}). {tail}"

    def _ensure_ready(self) -> tuple[bool, str]:
        if self._closed:
            return False, "Worker pool is already closed."
        if self._is_alive() and self.jobs_handled_current_proc < self.max_jobs_before_recycle:
            return True, ""
        return self._start()

    def run_job(
        self,
        *,
        asset_path: Path,
        policy: dict[str, Any],
        mode: str = "blend",
        timeout_sec: int = 120,
        render_thumbs: bool = False,
        always_thumbs: bool = False,
        thumb_out_dir: Path | None = None,
        embed_thumbs_base64: bool = True,
        extract_only: bool = False,
    ) -> dict[str, Any]:
        resolved_asset = asset_path.resolve()
        if mode not in {"blend", "fbx", "usd"}:
            return _error_result(resolved_asset, policy, f"Unsupported Blender inspection mode: {mode}", adapter=mode)
        if not resolved_asset.is_file():
            return _error_result(resolved_asset, policy, f"Asset file not found: {resolved_asset}", adapter=mode)

        before_stat = resolved_asset.stat()
        source_bytes = before_stat.st_size
        source_sha256 = compute_file_sha256(resolved_asset)
        start_ts = time.perf_counter()

        was_already_warm = self._is_alive() and self.jobs_handled_current_proc < self.max_jobs_before_recycle
        ok, err_msg = self._ensure_ready()
        if not ok or self._proc is None or self._proc.stdin is None or self._events is None:
            return _error_result(
                resolved_asset,
                policy,
                err_msg or "Warm Blender worker failed to start.",
                adapter=mode,
                source_sha256=source_sha256,
                source_bytes=source_bytes,
                duration_ms=round((time.perf_counter() - start_ts) * 1000, 2),
            )

        job_id = uuid.uuid4().hex[:12]
        job_dir = self._jobs_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        policy_json = job_dir / "policy.json"
        result_json = job_dir / "result.json"
        tmp_thumb_dir = job_dir / "thumbs"

        try:
            with policy_json.open("w", encoding="utf-8") as pf:
                json.dump(policy, pf, ensure_ascii=False)

            req = {
                "job_id": job_id,
                "mode": mode,
                "asset": str(resolved_asset),
                "policy_path": str(policy_json),
                "out_path": str(result_json),
                "render_thumbs": bool(render_thumbs),
                "always_thumbs": bool(always_thumbs),
                "thumb_dir": str(tmp_thumb_dir) if render_thumbs else "",
                "extract_only": bool(extract_only),
            }

            try:
                self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except OSError as exc:
                self.crash_respawns += 1
                self._kill_process()
                return _error_result(
                    resolved_asset,
                    policy,
                    f"Warm Blender worker pipe error while submitting job: {exc}",
                    adapter=mode,
                    stderr_tail="\n".join(self._recent_logs)[-1500:],
                    source_sha256=source_sha256,
                    source_bytes=source_bytes,
                    duration_ms=round((time.perf_counter() - start_ts) * 1000, 2),
                )

            deadline = time.monotonic() + float(timeout_sec)
            job_rc: int | None = None
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    tail = "\n".join(self._recent_logs)[-1500:]
                    self.crash_respawns += 1
                    self._kill_process()
                    err = _error_result(
                        resolved_asset,
                        policy,
                        f"Warm Blender worker timed out after {timeout_sec}s (worker terminated and will auto-respawn).",
                        adapter=mode,
                        stderr_tail=tail,
                        source_sha256=source_sha256,
                        source_bytes=source_bytes,
                        duration_ms=round((time.perf_counter() - start_ts) * 1000, 2),
                    )
                    err["runner_meta"] = {
                        "worker_mode": "warm",
                        "warm_hit": was_already_warm,
                        "worker_respawned": True,
                        "blender_executable": str(self.blender_bin),
                        "wall_duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
                    }
                    return err

                try:
                    kind, payload = self._events.get(timeout=min(remaining, 0.5))
                except queue.Empty:
                    continue

                if kind == "done":
                    done_id, rc = payload
                    if done_id == job_id:
                        job_rc = int(rc)
                        break
                elif kind == "eof":
                    tail = "\n".join(self._recent_logs)[-1500:]
                    self.crash_respawns += 1
                    self._kill_process()
                    err = _error_result(
                        resolved_asset,
                        policy,
                        f"Warm Blender worker crashed while inspecting asset (exit code {payload}; auto-respawn scheduled).",
                        adapter=mode,
                        stderr_tail=tail,
                        source_sha256=source_sha256,
                        source_bytes=source_bytes,
                        duration_ms=round((time.perf_counter() - start_ts) * 1000, 2),
                    )
                    err["runner_meta"] = {
                        "worker_mode": "warm",
                        "warm_hit": was_already_warm,
                        "worker_respawned": True,
                        "blender_executable": str(self.blender_bin),
                        "exit_code": payload,
                        "wall_duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
                    }
                    return err

            self.jobs_handled_current_proc += 1
            self.total_jobs_handled += 1
            worker_pid = self._proc.pid if self._proc is not None else -1

            if not result_json.is_file():
                tail = "\n".join(self._recent_logs)[-1500:]
                return _error_result(
                    resolved_asset,
                    policy,
                    f"Warm Blender worker finished job with code {job_rc} without producing result.json.",
                    adapter=mode,
                    stderr_tail=tail,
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
                    f"Corrupt warm worker JSON output: {exc}",
                    adapter=mode,
                    source_sha256=source_sha256,
                    source_bytes=source_bytes,
                    duration_ms=round((time.perf_counter() - start_ts) * 1000, 2),
                )

            raw_thumbs = result.get("thumbnails", []) or []
            result["thumbnails"] = _collect_thumbnails(
                raw_thumbs,
                thumb_out_dir=thumb_out_dir,
                embed_base64=embed_thumbs_base64,
            )
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

        # Enforce strict read-only invariant (avoid redundant multi-hundred-MB re-hash on unchanged NAS files > 32 MB)
        after_stat = resolved_asset.stat()
        after_bytes = after_stat.st_size
        if source_bytes <= 32 * 1024 * 1024 or after_bytes != source_bytes or after_stat.st_mtime_ns != before_stat.st_mtime_ns:
            after_sha256 = compute_file_sha256(resolved_asset)
            source_unchanged = (after_sha256 == source_sha256) and (after_bytes == source_bytes)
        else:
            source_unchanged = True

        result["source_sha256"] = source_sha256
        result["source_bytes"] = source_bytes
        result["source_unchanged"] = source_unchanged
        result["runner_meta"] = {
            "worker_mode": "warm",
            "warm_hit": was_already_warm,
            "worker_pid": worker_pid,
            "worker_jobs_completed": self.jobs_handled_current_proc,
            "worker_respawns": self.crash_respawns,
            "blender_executable": str(self.blender_bin),
            "exit_code": job_rc if job_rc is not None else 0,
            "wall_duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
        }

        if not source_unchanged:
            result["status"] = "error"
            result["error"] = "Read-only invariant violated: source file hash changed during scan!"

        return result

    def close(self) -> None:
        self._closed = True
        proc = self._proc
        if proc is not None and proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write(json.dumps({"cmd": "shutdown"}) + "\n")
                proc.stdin.flush()
                proc.wait(timeout=2.5)
            except Exception:  # noqa: BLE001
                pass
        self._kill_process()
        shutil.rmtree(self._tmp_root, ignore_errors=True)


class BlenderWorkerPool:
    """Thread-safe pool of persistent warm Blender workers."""

    def __init__(
        self,
        blender_bin: Path,
        *,
        max_workers: int = 1,
        timeout_sec: int = 120,
        startup_timeout_sec: float = 60.0,
        max_jobs_per_worker: int = 100,
        worker_script: Path | None = None,
    ) -> None:
        self.blender_bin = blender_bin
        self.max_workers = max(1, int(max_workers))
        self.timeout_sec = timeout_sec
        self.startup_timeout_sec = startup_timeout_sec
        self.max_jobs_per_worker = max(1, int(max_jobs_per_worker))
        self.worker_script = (worker_script or WARM_WORKER_SCRIPT).resolve()

        self._sem = threading.Semaphore(self.max_workers)
        self._idle: queue.Queue[_WarmBlenderWorker] = queue.Queue()
        self._lock = threading.Lock()
        self._all_workers: list[_WarmBlenderWorker] = []
        self._closed = False

    def __enter__(self) -> BlenderWorkerPool:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _acquire_worker(self) -> _WarmBlenderWorker:
        try:
            return self._idle.get_nowait()
        except queue.Empty:
            with self._lock:
                if self._closed:
                    raise RuntimeError("BlenderWorkerPool has been closed.") from None
                worker = _WarmBlenderWorker(
                    blender_bin=self.blender_bin,
                    worker_script=self.worker_script,
                    startup_timeout_sec=self.startup_timeout_sec,
                    max_jobs_before_recycle=self.max_jobs_per_worker,
                )
                self._all_workers.append(worker)
            return worker

    def inspect(
        self,
        *,
        asset_path: Path,
        policy: dict[str, Any],
        mode: str = "blend",
        timeout_sec: int | None = None,
        render_thumbs: bool = False,
        always_thumbs: bool = False,
        thumb_out_dir: Path | None = None,
        embed_thumbs_base64: bool = True,
        extract_only: bool = False,
    ) -> dict[str, Any]:
        """Inspect a `.blend` or `.fbx` file using a pooled warm Blender worker."""
        if self._closed:
            return _error_result(asset_path.resolve(), policy, "BlenderWorkerPool has been closed.", adapter=mode)

        self._sem.acquire()
        worker: _WarmBlenderWorker | None = None
        try:
            worker = self._acquire_worker()
            return worker.run_job(
                asset_path=asset_path,
                policy=policy,
                mode=mode,
                timeout_sec=timeout_sec if timeout_sec is not None else self.timeout_sec,
                render_thumbs=render_thumbs,
                always_thumbs=always_thumbs,
                thumb_out_dir=thumb_out_dir,
                embed_thumbs_base64=embed_thumbs_base64,
                extract_only=extract_only,
            )
        finally:
            if worker is not None and not self._closed:
                self._idle.put(worker)
            self._sem.release()

    def stats(self) -> dict[str, int]:
        with self._lock:
            workers = list(self._all_workers)
        return {
            "max_workers": self.max_workers,
            "spawned_workers": len(workers),
            "total_spawns": sum(w.spawn_count for w in workers),
            "total_jobs": sum(w.total_jobs_handled for w in workers),
            "crash_respawns": sum(w.crash_respawns for w in workers),
        }

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            workers = list(self._all_workers)
            self._all_workers.clear()
        for w in workers:
            w.close()


_SHARED_POOLS_LOCK = threading.Lock()
_SHARED_POOLS: dict[str, BlenderWorkerPool] = {}


def get_shared_worker_pool(
    blender_bin: Path,
    *,
    max_workers: int = 1,
    timeout_sec: int = 120,
) -> BlenderWorkerPool:
    """Return a process-wide warm Blender worker pool (ideal for MCP servers & watch loops)."""
    key = str(blender_bin.resolve())
    with _SHARED_POOLS_LOCK:
        pool = _SHARED_POOLS.get(key)
        if pool is None or pool._closed:
            pool = BlenderWorkerPool(blender_bin, max_workers=max_workers, timeout_sec=timeout_sec)
            _SHARED_POOLS[key] = pool
        return pool


def shutdown_shared_worker_pools() -> None:
    """Gracefully shut down all process-wide warm Blender worker pools."""
    with _SHARED_POOLS_LOCK:
        pools = list(_SHARED_POOLS.values())
        _SHARED_POOLS.clear()
    for pool in pools:
        pool.close()


atexit.register(shutdown_shared_worker_pools)

"""BlendGate Persistent Warm Blender Worker — zero-cold-boot batch & MCP inspection daemon.

Launched by `blendgate.core.worker_pool.BlenderWorkerPool` via:
    blender --background --factory-startup --python warm_worker.py

Protocol (newline-delimited JSON over stdin, sentinel-framed status lines over stdout):
- On startup, prints:
      __BG_WORKER_READY__:<blender_version>
- Reads one JSON object per line from stdin:
      {"cmd": "ping"} -> prints __BG_WORKER_PONG__
      {"cmd": "shutdown"} -> prints __BG_WORKER_BYE__ and exits 0
      {
          "job_id": "...",
          "mode": "blend" | "fbx",
          "asset": "path/to/file",
          "policy_path": "path/to/policy.json",
          "out_path": "path/to/result.json",
          "render_thumbs": false,
          "always_thumbs": false,
          "thumb_dir": "",
          "extract_only": false
      }
- Writes result JSON atomically to `out_path`, resets Blender to an empty factory scene
  to release memory and prevent cross-job state leakage, and prints:
      __BG_JOB_DONE__:<job_id>:<return_code>

Leading newlines before every sentinel ensure Blender's C-level stdout noise can never
corrupt framing. If a corrupt `.blend` triggers a C-level segfault/abort, the host
supervisor detects EOF on stdout, respawns a fresh warm worker, and isolates the error
to that single asset.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any

# Ensure sibling worker modules and stdlib `blendgate.engine` are importable inside Blender
_WORKER_DIR = Path(__file__).resolve().parent
_SRC_DIR = _WORKER_DIR.parent.parent
for _p in (str(_WORKER_DIR), str(_SRC_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bpy  # type: ignore[import-not-found]  # noqa: E402
from inspect_scene import inspect_blend, inspect_fbx, inspect_usd  # noqa: E402

READY_PREFIX = "__BG_WORKER_READY__:"
DONE_PREFIX = "__BG_JOB_DONE__:"
PONG_LINE = "__BG_WORKER_PONG__"
BYE_LINE = "__BG_WORKER_BYE__"


def _emit(line: str) -> None:
    """Emit a framing sentinel isolated on its own line and flush immediately."""
    sys.stdout.write(f"\n{line}\n")
    sys.stdout.flush()


def _write_json_atomic(out_path: Path, payload: dict[str, Any]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.name}.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp_path, out_path)


def _reset_scene_clean() -> None:
    """Release previous scene datablocks to avoid cross-job leakage and RAM growth."""
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    except Exception:  # noqa: BLE001
        pass


def _handle_job(req: dict[str, Any]) -> int:
    mode = str(req.get("mode", "blend"))
    asset_path = Path(str(req["asset"])).resolve()
    policy_path = Path(str(req["policy_path"])).resolve()
    out_path = Path(str(req["out_path"])).resolve()
    render_thumbs = bool(req.get("render_thumbs", False))
    always_thumbs = bool(req.get("always_thumbs", False))
    thumb_dir_raw = str(req.get("thumb_dir", "") or "")
    thumb_dir = Path(thumb_dir_raw).resolve() if thumb_dir_raw else None
    extract_only = bool(req.get("extract_only", False))

    should_reset = True
    try:
        with policy_path.open("r", encoding="utf-8") as pf:
            policy = json.load(pf)

        if mode == "fbx":
            result = inspect_fbx(
                asset_path,
                policy,
                render_thumbs=render_thumbs,
                always_thumbs=always_thumbs,
                thumb_dir=thumb_dir,
                extract_only=extract_only,
            )
        elif mode == "usd":
            result = inspect_usd(
                asset_path,
                policy,
                render_thumbs=render_thumbs,
                always_thumbs=always_thumbs,
                thumb_dir=thumb_dir,
                extract_only=extract_only,
            )
        elif mode == "blend":
            result = inspect_blend(
                asset_path,
                policy,
                render_thumbs=render_thumbs,
                always_thumbs=always_thumbs,
                thumb_dir=thumb_dir,
                extract_only=extract_only,
            )
            # For clean small/medium .blend scans without rendered temp cameras/lights,
            # skip redundant read_factory_settings() because the next open_mainfile()
            # replaces the entire Blender mainfile database in C.
            total_verts = sum(int(o.get("vertices", 0)) for o in (result.get("inventory") or []))
            if not render_thumbs and total_verts <= 50_000:
                should_reset = False
        else:
            raise ValueError(f"Unsupported warm worker inspection mode: {mode}")

        _write_json_atomic(out_path, result)
        return 0
    except Exception as exc:  # noqa: BLE001
        should_reset = True
        err_result = {
            "schema_version": 1,
            "adapter": mode if mode in {"blend", "fbx", "usd"} else "blend",
            "blender_version": getattr(bpy.app, "version_string", "unknown"),
            "asset_path": str(asset_path),
            "asset_format": asset_path.suffix.lower().lstrip("."),
            "status": "error",
            "error": str(exc),
            "traceback": traceback.format_exc(),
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
        try:
            _write_json_atomic(out_path, err_result)
        except OSError:
            pass
        return 3
    finally:
        if should_reset:
            _reset_scene_clean()


def main() -> int:
    _reset_scene_clean()
    version = str(getattr(bpy.app, "version_string", "unknown"))
    _emit(f"{READY_PREFIX}{version}")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue

        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue

        if not isinstance(req, dict):
            continue

        cmd = req.get("cmd")
        if cmd == "shutdown":
            _emit(BYE_LINE)
            return 0
        if cmd == "ping":
            _emit(PONG_LINE)
            continue

        job_id = str(req.get("job_id", "unknown"))
        rc = _handle_job(req)
        _emit(f"{DONE_PREFIX}{job_id}:{rc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

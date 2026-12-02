"""BlendGate isolated Blender worker scripts (zero third-party dependencies)."""

from __future__ import annotations

from pathlib import Path

WORKER_DIR = Path(__file__).resolve().parent
INSPECT_SCENE_SCRIPT = WORKER_DIR / "inspect_scene.py"
REPAIR_WORKER_SCRIPT = WORKER_DIR / "repair_worker.py"
WARM_WORKER_SCRIPT = WORKER_DIR / "warm_worker.py"

__all__ = ["INSPECT_SCENE_SCRIPT", "REPAIR_WORKER_SCRIPT", "WARM_WORKER_SCRIPT", "WORKER_DIR"]

#!/usr/bin/env python3
"""Perforce (Helix Core) Pre-Submit Trigger template powered by BlendGate.

Install in Perforce Triggers table (`p4 triggers`):
    blendgate_qa change-content //depot/Game/Assets/... "python3 /opt/triggers/p4-submit-trigger.py %changelist% /opt/policies/unreal-static-prop.yaml"

Extracts modified .blend/.glb/.gltf/.fbx files from the pending changelist into a temporary
directory, runs `blendgate batch`, and rejects the submit with a crisp summary if exit code != 0.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SUPPORTED_EXTS = {".blend", ".glb", ".gltf", ".fbx"}


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("Usage: p4-submit-trigger.py <changelist> <policy_yaml>", file=sys.stderr)
        return 1

    changelist = argv[1]
    policy_path = argv[2]

    desc = subprocess.run(["p4", "describe", "-s", changelist], capture_output=True, text=True, check=False)
    if desc.returncode != 0:
        print(f"BlendGate trigger: unable to describe changelist {changelist}: {desc.stderr}", file=sys.stderr)
        return 1

    depot_files: list[str] = []
    for line in desc.stdout.splitlines():
        if line.startswith("... //") and "#" in line:
            depot_spec = line.split()[1]
            depot_path = depot_spec.split("#", 1)[0]
            if Path(depot_path).suffix.lower() in SUPPORTED_EXTS and not line.endswith(" delete"):
                depot_files.append(depot_path)

    if not depot_files:
        return 0

    with tempfile.TemporaryDirectory(prefix=f"p4_blendgate_{changelist}_") as tmp:
        stage = Path(tmp) / "assets"
        report_dir = Path(tmp) / "report"
        stage.mkdir(parents=True, exist_ok=True)

        for depot_path in depot_files:
            rel = depot_path.lstrip("/").replace(":", "_")
            local_target = stage / rel
            local_target.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["p4", "print", "-q", "-o", str(local_target), f"{depot_path}@={changelist}"],
                check=True,
            )

        cli = shutil.which("blendgate") or "blendgate"
        res = subprocess.run(
            [cli, "batch", str(stage), "--profile", policy_path, "--report-dir", str(report_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            print("BlendGate Quality Gate REJECTED submit:", file=sys.stderr)
            print(res.stdout, file=sys.stderr)
            print(res.stderr, file=sys.stderr)
            return res.returncode

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

#!/usr/bin/env python3
"""Perforce (P4) `change-content` / `shelve-commit` trigger for BlendGate 3D asset QA.

Zero third-party dependencies (Python 3.10+ stdlib + `blendgate` CLI + `p4` CLI).

Install in `p4 triggers`:
    blendgate_check change-content //depot/Game/Art/... "python3 /opt/p4/triggers/p4_blendgate_trigger.py %changelist% %serverport% %user%"

Optional environment variables:
    BLENDGATE_BIN          Path to `blendgate` executable (default: "blendgate")
    BLENDGATE_P4_BIN       Path to `p4` executable (default: "p4")
    BLENDGATE_PROFILE      Policy slug or YAML path (default: auto-discover or "unreal-static-prop")
    BLENDGATE_FAIL_ON      "error" (default) or "warning"
    BLENDGATE_TIMEOUT_SEC  Total batch timeout in seconds (default: 180)
    BLENDGATE_BYPASS_TAG   Changelist description tag allowed to bypass (empty = bypass disabled)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

SUPPORTED_3D_EXTS = {
    ".blend",
    ".fbx",
    ".glb",
    ".gltf",
    ".usd",
    ".usda",
    ".usdc",
    ".usdz",
    ".ply",
    ".spz",
}

# Matches lines inside `p4 describe -s <cl>`:
#   ... //depot/Game/Art/Props/SM_Crate.blend#3 edit
_DEPOT_FILE_RE = re.compile(r"^\.\.\.\s+(//[^\r\n#]+)#\d+\s+(\S+)\s*$")
_SKIP_ACTIONS = {"delete", "move/delete", "purge", "archive"}


def parse_p4_describe(describe_output: str) -> tuple[str, list[str]]:
    """Extract (description_text, active_3d_depot_paths) from `p4 describe -s <cl>` output."""
    desc_lines: list[str] = []
    depot_files: list[str] = []
    in_affected = False

    for raw_line in describe_output.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("Affected files"):
            in_affected = True
            continue
        if not in_affected:
            desc_lines.append(raw_line)
            continue
        m = _DEPOT_FILE_RE.match(stripped)
        if not m:
            continue
        depot_path, action = m.group(1).strip(), m.group(2).strip().lower()
        if action in _SKIP_ACTIONS:
            continue
        if Path(depot_path).suffix.lower() in SUPPORTED_3D_EXTS:
            depot_files.append(depot_path)

    return "\n".join(desc_lines), depot_files


def format_p4_rejection_message(report: dict[str, Any], changelist: str) -> str:
    """Format a compact, artist-readable rejection summary for the P4V submit dialog."""
    lines = [
        f"BlendGate 3D Quality Gate REJECTED changelist {changelist}:",
        "",
    ]
    for asset in report.get("assets") or []:
        if asset.get("status") not in {"fail", "error", "incomplete"}:
            continue
        name = Path(str(asset.get("asset_path", ""))).name
        if asset.get("error"):
            lines.append(f"  [ERROR] {name}: {asset['error']}")
            continue
        s = asset.get("summary") or {}
        score = s.get("quality_score")
        score_str = f" (score {float(score):.0f}/100)" if score is not None else ""
        lines.append(f"  [{str(asset.get('status', 'fail')).upper()}] {name}{score_str}:")
        shown = 0
        for f in asset.get("findings") or []:
            if f.get("status") != "fail":
                continue
            hint = (f.get("fix") or {}).get("hint") or ""
            lines.append(f"    - {f.get('rule_id')} [{f.get('severity')}] on {f.get('object_path')}: {f.get('summary')}")
            if hint:
                lines.append(f"      Fix: {hint}")
            shown += 1
            if shown >= 5:
                break
    lines.extend(
        [
            "",
            "Fix locally in Blender (or run `blendgate ui` / `blendgate repair plan <file.blend>`) and resubmit.",
        ]
    )
    return "\n".join(lines)


def _depot_to_relpath(depot_path: str) -> Path:
    parts = [seg for seg in depot_path.lstrip("/").split("/") if seg and seg not in {".", ".."}]
    return Path(*parts) if parts else Path("asset.glb")


def run_trigger(changelist: str, p4port: str = "", p4user: str = "") -> int:
    p4_bin = os.environ.get("BLENDGATE_P4_BIN", "p4")
    bg_bin = os.environ.get("BLENDGATE_BIN", "blendgate")
    profile = os.environ.get("BLENDGATE_PROFILE", "unreal-static-prop").strip()
    fail_on = os.environ.get("BLENDGATE_FAIL_ON", "").strip()
    timeout_sec = int(os.environ.get("BLENDGATE_TIMEOUT_SEC", "180"))
    bypass_tag = os.environ.get("BLENDGATE_BYPASS_TAG", "").strip()

    p4_base = [p4_bin]
    if p4port:
        p4_base.extend(["-p", p4port])
    if p4user:
        p4_base.extend(["-u", p4user])

    desc_proc = subprocess.run(
        [*p4_base, "describe", "-s", changelist],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    if desc_proc.returncode != 0:
        print(f"BlendGate trigger: failed to describe changelist {changelist}: {desc_proc.stderr.strip()}", file=sys.stderr)
        return 1

    description, depot_files = parse_p4_describe(desc_proc.stdout)
    if bypass_tag and bypass_tag in description:
        print(f"BlendGate trigger: bypassed via '{bypass_tag}' in changelist {changelist}.")
        return 0
    if not depot_files:
        return 0

    tmp_root = Path(tempfile.mkdtemp(prefix=f"blendgate_p4_{changelist}_"))
    try:
        stage_dir = tmp_root / "assets"
        report_dir = tmp_root / "report"
        stage_dir.mkdir(parents=True, exist_ok=True)
        report_dir.mkdir(parents=True, exist_ok=True)

        for depot_path in depot_files:
            dest = stage_dir / _depot_to_relpath(depot_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            print_proc = subprocess.run(
                [*p4_base, "print", "-q", "-o", str(dest), f"{depot_path}@={changelist}"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
            if print_proc.returncode != 0 or not dest.is_file():
                print(
                    f"BlendGate trigger: failed to export {depot_path}@={changelist}: {print_proc.stderr.strip()}",
                    file=sys.stderr,
                )
                return 1

        cmd = [
            bg_bin,
            "batch",
            str(stage_dir),
            "--format",
            "json",
            "--report-dir",
            str(report_dir),
        ]
        if profile:
            cmd.extend(["--profile", profile])
        if fail_on in {"error", "warning"}:
            cmd.extend(["--fail-on", fail_on])

        bg_proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        if bg_proc.returncode == 0:
            return 0

        report_json = report_dir / "blendgate-report.json"
        if report_json.is_file():
            try:
                data = json.loads(report_json.read_text(encoding="utf-8"))
                print(format_p4_rejection_message(data, changelist), file=sys.stderr)
                return 1
            except Exception:  # noqa: BLE001
                pass

        err_msg = (bg_proc.stderr or bg_proc.stdout or f"BlendGate exited with code {bg_proc.returncode}").strip()
        print(f"BlendGate trigger blocked changelist {changelist}:\n{err_msg}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("Usage: p4_blendgate_trigger.py <changelist> [p4port] [p4user]", file=sys.stderr)
        return 2
    cl = args[0]
    p4port = args[1] if len(args) > 1 else ""
    p4user = args[2] if len(args) > 2 else ""
    return run_trigger(cl, p4port=p4port, p4user=p4user)


if __name__ == "__main__":
    raise SystemExit(main())

"""Unreal Engine Data Validation bridge — CLI runner, log parser, and report merger.

BlendGate complements (never replaces) Unreal Engine's native `DataValidation` commandlet:
    UnrealEditor-Cmd.exe <Project>.uproject -run=DataValidation -unattended -nop4 -nosplash -stdout
This module invokes the commandlet (or ingests its log output) and merges Unreal findings
into a unified BlendGate JSON / HTML / SARIF acceptance report.
"""

from __future__ import annotations

import copy
import re
import subprocess
from pathlib import Path
from typing import Any

from blendgate.core.scanner import evaluate_gate
from blendgate.exit_codes import ExitCode

# Common Unreal Engine DataValidation / AssetCheck / MapCheck log line patterns
_UE_LOG_PATTERNS = [
    re.compile(
        r"(?:LogDataValidation|AssetCheck|LogAssetValidation|MapCheck):\s*(Error|Warning|Display):\s*(.+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*\[?(Error|Warning)\]?\s*(/Game/[^\s:]+)\s*[:-]\s*(.+)$",
        re.IGNORECASE,
    ),
]
_GAME_ASSET_PATH_RE = re.compile(r"(/Game/[A-Za-z0-9_/\.-]+)")


def parse_unreal_validation_log(
    log_text: str,
    *,
    source_label: str = "UnrealDataValidation",
) -> list[dict[str, Any]]:
    """Parse Unreal Editor DataValidation stdout/log text into canonical BlendGate findings."""
    findings: list[dict[str, Any]] = []
    seen_lines: set[tuple[str, str, str]] = set()

    for raw_line in log_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for pat in _UE_LOG_PATTERNS:
            m = pat.search(line)
            if not m:
                continue
            groups = m.groups()
            sev_raw = groups[0].lower()
            if sev_raw == "display":
                continue
            severity = "error" if sev_raw == "error" else "warning"

            if len(groups) == 3:
                obj_path = groups[1].strip()
                message = groups[2].strip()
            else:
                message = groups[1].strip()
                asset_match = _GAME_ASSET_PATH_RE.search(message)
                obj_path = asset_match.group(1) if asset_match else "UnrealProject"

            dedup_key = (severity, obj_path, message)
            if dedup_key in seen_lines:
                continue
            seen_lines.add(dedup_key)

            findings.append(
                {
                    "rule_id": "unreal.data_validation",
                    "rule_version": 1,
                    "severity": severity,
                    "status": "fail",
                    "required": True,
                    "asset": source_label,
                    "object_path": obj_path,
                    "summary": message,
                    "observed": message,
                    "expected": "Unreal DataValidation pass",
                    "evidence": [{"type": "engine_log", "key": "unreal_data_validation", "value": line}],
                    "fix": {
                        "available": False,
                        "risk_level": "R3",
                        "hint": "Resolve Unreal DataValidation finding in source Blender asset or Unreal Editor.",
                    },
                }
            )
            break

    return findings


def run_unreal_data_validation(
    uproject_path: str | Path,
    *,
    unreal_editor_cmd: str | Path,
    asset_paths: list[str] | None = None,
    timeout_sec: int = 300,
) -> dict[str, Any]:
    """Invoke `UnrealEditor-Cmd -run=DataValidation` and return structured findings."""
    uproject = Path(uproject_path).expanduser().resolve()
    ue_cmd = Path(unreal_editor_cmd).expanduser().resolve()

    if not uproject.is_file():
        raise FileNotFoundError(f"Unreal project file not found: {uproject}")
    if not ue_cmd.is_file():
        raise FileNotFoundError(f"UnrealEditor-Cmd executable not found: {ue_cmd}")

    cmd = [
        str(ue_cmd),
        str(uproject),
        "-run=DataValidation",
        "-unattended",
        "-nop4",
        "-nosplash",
        "-stdout",
        "-FullStdOutLogOutput",
    ]
    if asset_paths:
        cmd.append(f"-AssetPaths={','.join(asset_paths)}")

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        check=False,
    )
    combined_log = (proc.stdout or "") + "\n" + (proc.stderr or "")
    findings = parse_unreal_validation_log(combined_log, source_label=uproject.name)
    errors = sum(1 for f in findings if f["severity"] == "error")
    warnings = sum(1 for f in findings if f["severity"] == "warning")
    status = "fail" if (errors > 0 or proc.returncode != 0) else "pass"

    return {
        "schema_version": 1,
        "adapter": "unreal_bridge",
        "blender_version": "n/a (Unreal DataValidation)",
        "asset_path": str(uproject),
        "asset_format": "uproject",
        "policy_id": "unreal-data-validation",
        "status": status,
        "exit_code": int(ExitCode.FAIL if status == "fail" else ExitCode.PASS),
        "unreal_exit_code": proc.returncode,
        "summary": {
            "inspected_objects": len({f["object_path"] for f in findings}),
            "uninspected_objects": 0,
            "total_findings": len(findings),
            "errors": errors,
            "warnings": warnings,
            "infos": 0,
            "not_checked": 0,
        },
        "inventory": [],
        "findings": findings,
    }


def merge_unreal_into_report(
    base_report: dict[str, Any],
    unreal_findings: list[dict[str, Any]],
    *,
    unreal_source: str = "UnrealDataValidation",
) -> dict[str, Any]:
    """Merge Unreal Engine DataValidation findings into a BlendGate scan or batch report."""
    merged = copy.deepcopy(base_report)
    ue_errors = sum(1 for f in unreal_findings if f.get("severity") == "error")
    ue_warnings = sum(1 for f in unreal_findings if f.get("severity") == "warning")

    if "assets" in merged and isinstance(merged["assets"], list):
        # Batch report: append an Unreal DataValidation synthetic entry
        ue_entry = {
            "schema_version": 1,
            "adapter": "unreal_bridge",
            "blender_version": "Unreal Engine",
            "asset_path": unreal_source,
            "asset_format": "unreal",
            "policy_id": merged.get("policy_id", "unknown"),
            "status": "fail" if ue_errors > 0 else "pass",
            "exit_code": int(ExitCode.FAIL if ue_errors > 0 else ExitCode.PASS),
            "duration_ms": 0.0,
            "summary": {
                "inspected_objects": len({f.get("object_path", "") for f in unreal_findings}),
                "uninspected_objects": 0,
                "total_findings": len(unreal_findings),
                "errors": ue_errors,
                "warnings": ue_warnings,
                "infos": 0,
                "not_checked": 0,
            },
            "thumbnails": [],
            "inventory": [],
            "findings": list(unreal_findings),
        }
        merged["assets"].append(ue_entry)

        s = merged.setdefault("summary", {})
        s["total_assets"] = len(merged["assets"])
        s["passed_assets"] = sum(1 for a in merged["assets"] if a.get("status") == "pass")
        s["failed_assets"] = sum(1 for a in merged["assets"] if a.get("status") == "fail")
        s["total_errors"] = int(s.get("total_errors", 0)) + ue_errors
        s["total_warnings"] = int(s.get("total_warnings", 0)) + ue_warnings
        s["pass_rate_pct"] = round(s["passed_assets"] / max(1, s["total_assets"]) * 100.0, 2)

        if s["failed_assets"] > 0:
            merged["status"] = "fail"
            merged["exit_code"] = int(ExitCode.FAIL)
        return merged

    # Single-asset report
    merged.setdefault("findings", []).extend(unreal_findings)
    status, exit_code = evaluate_gate(merged, merged.get("resolved_policy") or {})
    merged["status"] = status
    merged["exit_code"] = int(exit_code)
    merged["unreal_validation_merged"] = True
    return merged

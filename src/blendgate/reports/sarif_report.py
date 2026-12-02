"""SARIF 2.1.0 report generator for GitHub Code Scanning and CI/CD pipelines."""

from __future__ import annotations

import urllib.parse
from pathlib import Path
from typing import Any

from blendgate import __version__
from blendgate.reports.json_report import serialize_json

_SEVERITY_TO_SARIF_LEVEL = {
    "error": "error",
    "warning": "warning",
    "info": "note",
}


def _encode_sarif_uri(raw_path: str) -> str:
    posix = raw_path.replace("\\", "/")
    return urllib.parse.quote(posix, safe="/:._-~")


def build_sarif_log(report: dict[str, Any]) -> dict[str, Any]:
    """Convert a single-asset scan, batch audit, or regression diff report to SARIF 2.1.0."""
    rules_index: dict[str, dict[str, Any]] = {}
    sarif_results: list[dict[str, Any]] = []

    if "regressions" in report and isinstance(report.get("regressions"), list):
        cand_raw = str(report.get("candidate_asset", ""))
        cand_uri = _encode_sarif_uri(cand_raw)
        if report.get("status") == "error" and report.get("error"):
            rule_id = "blendgate.execution_error"
            rules_index[rule_id] = {
                "id": rule_id,
                "shortDescription": {"text": "Regression comparison error."},
            }
            sarif_results.append(
                {
                    "ruleId": rule_id,
                    "level": "error",
                    "message": {"text": str(report["error"])},
                    "locations": [{"physicalLocation": {"artifactLocation": {"uri": cand_uri}}}],
                }
            )
        for reg in report.get("regressions") or []:
            dim = str(reg.get("dimension") or "structural")
            rule_id = f"regression.{dim}"
            rules_index.setdefault(
                rule_id,
                {"id": rule_id, "shortDescription": {"text": f"BlendGate regression check ({dim})"}},
            )
            obj_name = str(reg.get("object_name") or "Scene")
            sev = str(reg.get("severity") or "error")
            level = _SEVERITY_TO_SARIF_LEVEL.get(sev, "warning")
            sarif_results.append(
                {
                    "ruleId": rule_id,
                    "level": level,
                    "message": {"text": f"[{obj_name}] {reg.get('summary', '')}"},
                    "locations": [
                        {
                            "physicalLocation": {"artifactLocation": {"uri": cand_uri}},
                            "logicalLocations": [
                                {
                                    "name": obj_name,
                                    "fullyQualifiedName": f"{Path(cand_raw).name}::{obj_name}",
                                    "kind": "object",
                                }
                            ],
                        }
                    ],
                    "properties": {
                        "status": "regression",
                        "severity": sev,
                        "baseline": reg.get("baseline"),
                        "candidate": reg.get("candidate"),
                    },
                }
            )
        return {
            "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {
                        "driver": {
                            "name": "BlendGate",
                            "version": __version__,
                            "informationUri": "https://github.com/blendgate/blendgate",
                            "rules": list(rules_index.values()),
                        }
                    },
                    "results": sarif_results,
                }
            ],
        }

    assets: list[dict[str, Any]]
    if "assets" in report and isinstance(report["assets"], list):
        assets = report["assets"]
    else:
        assets = [report]

    for asset_res in assets:
        raw_asset_path = str(asset_res.get("asset_path", ""))
        asset_uri = _encode_sarif_uri(raw_asset_path)

        if asset_res.get("status") == "error" and asset_res.get("error"):
            rule_id = "blendgate.execution_error"
            rules_index.setdefault(
                rule_id,
                {
                    "id": rule_id,
                    "shortDescription": {"text": "Asset inspection error (corrupt file, crash, or timeout)."},
                },
            )
            sarif_results.append(
                {
                    "ruleId": rule_id,
                    "level": "error",
                    "message": {"text": str(asset_res["error"])},
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": asset_uri},
                            }
                        }
                    ],
                }
            )

        for finding in asset_res.get("findings", []) or []:
            rule_id = str(finding.get("rule_id", "blendgate.unknown"))
            status = str(finding.get("status", "fail"))
            if status == "pass":
                continue

            if status in {"not_checked", "waived"}:
                level = "note"
            else:
                level = _SEVERITY_TO_SARIF_LEVEL.get(str(finding.get("severity", "warning")), "warning")

            if rule_id not in rules_index:
                rule_entry: dict[str, Any] = {
                    "id": rule_id,
                    "shortDescription": {"text": f"BlendGate rule {rule_id}"},
                }
                hint = (finding.get("fix") or {}).get("hint")
                if hint:
                    rule_entry["help"] = {"text": str(hint)}
                rules_index[rule_id] = rule_entry

            obj_path = str(finding.get("object_path", "Scene"))
            summary = str(finding.get("summary", ""))
            hint = (finding.get("fix") or {}).get("hint", "")
            msg_text = f"[{obj_path}] {summary}"
            if hint:
                msg_text += f" Fix: {hint}"

            result_entry: dict[str, Any] = {
                "ruleId": rule_id,
                "level": level,
                "message": {"text": msg_text},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": asset_uri},
                        },
                        "logicalLocations": [
                            {
                                "name": obj_path,
                                "fullyQualifiedName": f"{Path(raw_asset_path).name}::{obj_path}",
                                "kind": "object",
                            }
                        ],
                    }
                ],
                "properties": {
                    "status": status,
                    "severity": finding.get("severity"),
                    "observed": finding.get("observed"),
                    "expected": finding.get("expected"),
                },
            }
            if status == "waived":
                waiver_info = finding.get("waiver") or {}
                just_bits = [str(waiver_info.get("reason") or "Approved studio waiver")]
                if waiver_info.get("approved_by"):
                    just_bits.append(f"approved_by={waiver_info['approved_by']}")
                if waiver_info.get("expires"):
                    just_bits.append(f"expires={waiver_info['expires']}")
                result_entry["suppressions"] = [
                    {
                        "kind": "external",
                        "status": "accepted",
                        "justification": " | ".join(just_bits),
                    }
                ]
            sarif_results.append(result_entry)

    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "BlendGate",
                        "version": __version__,
                        "informationUri": "https://github.com/blendgate/blendgate",
                        "rules": list(rules_index.values()),
                    }
                },
                "results": sarif_results,
            }
        ],
    }


def write_sarif_report(report: dict[str, Any], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sarif = build_sarif_log(report)
    out_path.write_text(serialize_json(sarif), encoding="utf-8")
    return out_path

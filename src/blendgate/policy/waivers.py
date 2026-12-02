"""Auditable time-bound finding waivers & exception governance for BlendGate.

Waived findings are NEVER silently deleted: active waivers transition matching findings
to `status: "waived"` with audit trail metadata (`reason`, `approved_by`, `expires`),
while expired waivers fail open back to the original violation AND emit a
`policy.expired_waiver` warning so studios never accumulate silent tech debt.
"""

from __future__ import annotations

import copy
import fnmatch
import re
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from blendgate.engine.ir import make_finding

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_waiver_expiry(raw: Any) -> tuple[date | None, bool]:
    """Parse waiver expiry date strictly.

    Returns `(parsed_date, is_invalid)`:
    - `(None, False)`: no expiry set (empty / None)
    - `(date, False)`: valid ISO date (including unquoted YAML `datetime.date`)
    - `(None, True)`: malformed expiry value (must fail closed)
    """
    if raw is None:
        return (None, False)
    if isinstance(raw, bool):
        return (None, True)
    if isinstance(raw, datetime):
        return (raw.date(), False)
    if isinstance(raw, date):
        return (raw, False)
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return (None, False)
        if _ISO_DATE_RE.match(s):
            try:
                return (date.fromisoformat(s), False)
            except ValueError:
                return (None, True)
        if "T" in s or " " in s:
            try:
                return (datetime.fromisoformat(s.replace("Z", "+00:00")).date(), False)
            except ValueError:
                return (None, True)
        return (None, True)
    return (None, True)


def _parse_iso_date(raw: Any) -> date | None:
    parsed, _ = parse_waiver_expiry(raw)
    return parsed


def _matches_asset(asset_glob: str | None, asset_name: str, asset_rel_posix: str) -> bool:
    if not asset_glob:
        return True
    pat = asset_glob.replace("\\", "/").strip()
    if not pat:
        return True
    if "/" not in pat:
        return fnmatch.fnmatch(asset_name, pat) or fnmatch.fnmatch(asset_rel_posix, pat)
    rel_clean = asset_rel_posix.lstrip("/")
    p = PurePosixPath(rel_clean)
    if hasattr(p, "full_match"):
        try:
            if p.full_match(pat) or p.full_match(f"**/{pat.lstrip('/')}"):
                return True
        except ValueError:
            pass
    for candidate in (pat, f"**/{pat.lstrip('/')}"):
        if _glob_match_posix(rel_clean, candidate):
            return True
    return fnmatch.fnmatch(asset_rel_posix, pat) or fnmatch.fnmatch(asset_rel_posix, f"*/{pat.lstrip('/')}")


def _glob_match_posix(path_str: str, pat: str) -> bool:
    raw_segs = pat.strip("/").split("/")
    rx = "^"
    for i, seg in enumerate(raw_segs):
        is_last = i == len(raw_segs) - 1
        if seg == "**":
            rx += ".*" if is_last else "(?:.+/)?"
        else:
            rx += re.escape(seg).replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
            if not is_last:
                rx += "/"
    rx += "$"
    return re.match(rx, path_str.strip("/")) is not None


def _matches_rule(waiver_rule: str, finding_rule: str) -> bool:
    return fnmatch.fnmatch(finding_rule, waiver_rule)


def _matches_object(object_pattern: str | None, object_path: str) -> bool:
    if not object_pattern:
        return True
    try:
        return re.search(object_pattern, object_path) is not None
    except re.error:
        return False


def apply_waivers(
    findings: list[dict[str, Any]],
    waivers: list[dict[str, Any]] | None,
    *,
    asset_name: str,
    asset_path: str | Path = "",
    today: date | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Apply auditable waivers to findings. Returns `(updated_findings, waived_count)`."""
    if not waivers:
        return (list(findings), 0)

    ref_date = today or datetime.now(timezone.utc).date()
    asset_rel_posix = str(asset_path).replace("\\", "/") if asset_path else asset_name

    out: list[dict[str, Any]] = []
    waived_count = 0
    expired_alerts_seen: set[tuple[str, str, str]] = set()
    expired_findings: list[dict[str, Any]] = []

    for finding in findings:
        f_copy = copy.deepcopy(finding)
        if f_copy.get("status") != "fail":
            out.append(f_copy)
            continue

        f_rule = str(f_copy.get("rule_id", ""))
        f_obj = str(f_copy.get("object_path", ""))
        f_asset = str(f_copy.get("asset") or asset_name)

        matched_active: dict[str, Any] | None = None
        matched_expired: dict[str, Any] | None = None
        matched_invalid: dict[str, Any] | None = None

        for w in waivers:
            if not isinstance(w, dict):
                continue
            w_rule = str(w.get("rule_id") or "").strip()
            if not w_rule or not _matches_rule(w_rule, f_rule):
                continue
            if not _matches_asset(w.get("asset_glob"), f_asset, asset_rel_posix):
                continue
            if not _matches_object(w.get("object_pattern"), f_obj):
                continue

            exp, exp_invalid = parse_waiver_expiry(w.get("expires"))
            if exp_invalid:
                if matched_invalid is None:
                    matched_invalid = w
                continue
            if exp is not None and exp < ref_date:
                if matched_expired is None:
                    matched_expired = w
                continue

            matched_active = w
            break

        if matched_active is not None:
            exp_val, _ = parse_waiver_expiry(matched_active.get("expires"))
            f_copy["status"] = "waived"
            f_copy["waiver"] = {
                "rule_id": str(matched_active.get("rule_id", "")),
                "reason": str(matched_active.get("reason", "")),
                "approved_by": str(matched_active.get("approved_by") or "unspecified"),
                "expires": exp_val.isoformat() if exp_val is not None else "",
            }
            waived_count += 1
        elif matched_expired is not None:
            exp_val, _ = parse_waiver_expiry(matched_expired.get("expires"))
            exp_str = exp_val.isoformat() if exp_val is not None else str(matched_expired.get("expires", ""))
            alert_key = (
                str(matched_expired.get("rule_id", "")),
                exp_str,
                f_obj,
            )
            if alert_key not in expired_alerts_seen:
                expired_alerts_seen.add(alert_key)
                expired_findings.append(
                    make_finding(
                        rule_id="policy.expired_waiver",
                        severity="warning",
                        asset=f_asset,
                        object_path=f_obj,
                        summary=(
                            f"Waiver for '{f_rule}' expired on {exp_str} "
                            f"(reason: {matched_expired.get('reason', '')}); violation is active again."
                        ),
                        observed={
                            "expired_on": exp_str,
                            "today": ref_date.isoformat(),
                            "approved_by": str(matched_expired.get("approved_by") or "unspecified"),
                        },
                        expected={"valid_unexpired_waiver_or_fix": True},
                        hint="Fix the underlying asset defect or renew the waiver with a new expiry date and approval.",
                    )
                )
        elif matched_invalid is not None:
            raw_exp = str(matched_invalid.get("expires", ""))
            alert_key = (
                f"invalid:{matched_invalid.get('rule_id', '')}",
                raw_exp,
                f_obj,
            )
            if alert_key not in expired_alerts_seen:
                expired_alerts_seen.add(alert_key)
                expired_findings.append(
                    make_finding(
                        rule_id="policy.invalid_waiver",
                        severity="warning",
                        asset=f_asset,
                        object_path=f_obj,
                        summary=(
                            f"Waiver for '{f_rule}' ignored because expires={raw_exp!r} is not a valid ISO date (YYYY-MM-DD)."
                        ),
                        observed={"expires": raw_exp},
                        expected={"expires_format": "YYYY-MM-DD"},
                        hint="Fix the waiver's expires field to a valid ISO date such as '2027-06-30'.",
                    )
                )

        out.append(f_copy)

    if expired_findings:
        out.extend(expired_findings)
    return (out, waived_count)

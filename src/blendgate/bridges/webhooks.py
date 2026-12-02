"""PR/MR Markdown comment generator & Slack / Discord / Feishu (飞书) / WeCom (企业微信) webhooks.

Zero third-party dependencies (stdlib `json` + `urllib.request`). Works uniformly on
BlendGate single-asset scan reports, batch audit reports, and v1/v2 regression diff reports.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any

SUPPORTED_PROVIDERS = ("slack", "discord", "feishu", "wecom")


def _detect_report_kind(report: dict[str, Any]) -> str:
    if "assets" in report and isinstance(report.get("assets"), list):
        return "batch"
    if "regressions" in report and isinstance(report.get("regressions"), list):
        return "regression"
    return "scan"


def _extract_highlights(report: dict[str, Any]) -> dict[str, Any]:
    kind = _detect_report_kind(report)
    status = str(report.get("status", "unknown")).lower()
    policy_id = str(report.get("policy_id", "unknown"))
    summary = report.get("summary") or {}

    if kind == "batch":
        total = int(summary.get("total_assets", 0))
        passed = int(summary.get("passed_assets", 0))
        failed = int(summary.get("failed_assets", 0))
        errors = int(summary.get("error_assets", 0))
        pass_rate = float(summary.get("pass_rate_pct", 100.0))
        avg_score = summary.get("average_quality_score")
        waived_cnt = int(summary.get("total_waived", 0))
        vram_mb = summary.get("total_estimated_vram_mb")
        title = f"BlendGate Batch Audit — {status.upper()}"
        extra_bits: list[str] = []
        if avg_score is not None:
            extra_bits.append(f"score {float(avg_score):.1f}/100")
        if waived_cnt > 0:
            extra_bits.append(f"{waived_cnt} waived")
        if vram_mb is not None and float(vram_mb) > 0:
            extra_bits.append(f"est. VRAM {float(vram_mb):.2f} MB")
        extra_str = f" | {', '.join(extra_bits)}" if extra_bits else ""
        headline = f"{passed}/{total} passed ({pass_rate:.1f}%), {failed} failed, {errors} error(s){extra_str}"
        top_issues: list[str] = []
        for asset in report.get("assets", []) or []:
            if asset.get("status") in {"fail", "error", "incomplete"}:
                aname = Path(str(asset.get("asset_path", ""))).name
                if asset.get("error"):
                    top_issues.append(f"`{aname}`: ERROR — {asset['error']}")
                else:
                    fail_rules = [
                        f"`{f.get('rule_id')}`"
                        for f in (asset.get("findings") or [])
                        if f.get("status") == "fail"
                    ][:4]
                    top_issues.append(f"`{aname}` ({asset.get('status')}): {', '.join(fail_rules) or 'check findings'}")
            if len(top_issues) >= 10:
                break
    elif kind == "regression":
        regs = list(report.get("regressions") or [])
        cand_name = Path(str(report.get("candidate_asset", ""))).name
        title = f"BlendGate Regression Diff ({cand_name}) — {status.upper()}"
        tri_delta_pct = float(summary.get("total_triangle_delta_pct") or 0.0)
        headline = (
            f"{len(regs)} regression(s) | "
            f"Tris: {int(summary.get('baseline_triangles') or 0):,} -> {int(summary.get('candidate_triangles') or 0):,} "
            f"({tri_delta_pct:+.1f}%)"
        )
        top_issues = []
        if report.get("error"):
            top_issues.append(f"`{cand_name}`: ERROR — {report['error']}")
        top_issues.extend(
            f"`{r.get('object_name')}` [{r.get('dimension')}]: {r.get('summary')}"
            for r in regs[:10]
        )
    else:
        aname = Path(str(report.get("asset_path", ""))).name
        err_cnt = int(summary.get("errors", 0))
        warn_cnt = int(summary.get("warnings", 0))
        waived_cnt = int(summary.get("waived", 0))
        q_score = summary.get("quality_score")
        q_grade = summary.get("quality_grade")
        vram_mb = summary.get("estimated_vram_mb")
        title = f"BlendGate Asset Gate ({aname}) — {status.upper()}"
        bits = [f"{err_cnt} error(s)", f"{warn_cnt} warning(s)", f"{summary.get('not_checked', 0)} not_checked"]
        if waived_cnt > 0:
            bits.append(f"{waived_cnt} waived")
        if q_score is not None:
            grade_part = f" ({q_grade})" if q_grade else ""
            bits.append(f"score {float(q_score):.1f}/100{grade_part}")
        if vram_mb is not None and float(vram_mb) > 0:
            bits.append(f"est. VRAM {float(vram_mb):.2f} MB")
        vlm_rev = report.get("vlm_review")
        if isinstance(vlm_rev, dict) and vlm_rev.get("overall_score") is not None:
            bits.append(f"VLM {vlm_rev.get('overall_score')}/100 ({vlm_rev.get('overall_verdict')})")
        headline = ", ".join(bits)
        top_issues = []
        if report.get("error"):
            top_issues.append(f"`{aname}`: ERROR — {report['error']}")
        top_issues.extend(
            f"`{f.get('rule_id')}` [{f.get('severity')}] on `{f.get('object_path')}`: {f.get('summary')}"
            for f in (report.get("findings") or [])
            if f.get("status") == "fail"
        )
        top_issues = top_issues[:10]

    return {
        "kind": kind,
        "status": status,
        "is_pass": status == "pass",
        "policy_id": policy_id,
        "title": title,
        "headline": headline,
        "top_issues": top_issues,
    }


def format_pr_comment_markdown(
    report: dict[str, Any],
    *,
    report_url: str = "",
    lang: str = "en",
) -> str:
    """Format a concise, executive GitHub PR / GitLab MR Markdown comment."""
    h = _extract_highlights(report)
    badge = "✅ PASS" if h["is_pass"] else "❌ FAIL"
    is_zh = lang.lower().startswith("zh")

    lines = [
        f"### {badge} — {h['title']}",
        "",
        f"- **{'策略' if is_zh else 'Policy'}:** `{h['policy_id']}`",
        f"- **{'摘要' if is_zh else 'Summary'}:** {h['headline']}",
    ]
    if report_url:
        label = "查看完整 HTML 验收报告" if is_zh else "View Full HTML Acceptance Report"
        lines.append(f"- **{'报告链接' if is_zh else 'Report'}:** [{label}]({report_url})")

    if h["top_issues"]:
        lines.extend(["", f"#### {'关键缺陷列表' if is_zh else 'Top Findings / Regressions'}", ""])
        for item in h["top_issues"]:
            lines.append(f"- {item}")

    lines.extend(["", "<sub>Generated by BlendGate deterministic 3D asset QA gate</sub>"])
    return "\n".join(lines) + "\n"


def build_webhook_payload(
    report: dict[str, Any],
    provider: str,
    *,
    report_url: str = "",
    lang: str = "en",
) -> dict[str, Any]:
    """Build native JSON webhook payload for Slack, Discord, Feishu (飞书), or WeCom (企业微信)."""
    prov = provider.strip().lower()
    if prov not in SUPPORTED_PROVIDERS:
        raise ValueError(f"Unsupported webhook provider '{provider}'. Choose from: {', '.join(SUPPORTED_PROVIDERS)}")

    h = _extract_highlights(report)
    md_body = format_pr_comment_markdown(report, report_url=report_url, lang=lang)
    color_hex = 0x22C55E if h["is_pass"] else 0xEF4444
    feishu_template = "green" if h["is_pass"] else "red"

    if prov == "slack":
        blocks: list[dict[str, Any]] = [
            {"type": "header", "text": {"type": "plain_text", "text": h["title"][:150]}},
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Policy:* `{h['policy_id']}`\n*Summary:* {h['headline']}"
                    + (f"\n<{report_url}|Open HTML Report>" if report_url else ""),
                },
            },
        ]
        if h["top_issues"]:
            issue_text = "\n".join(f"• {x}" for x in h["top_issues"][:8])
            blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": issue_text[:2800]}})
        return {"text": f"{h['title']}: {h['headline']}", "blocks": blocks}

    if prov == "discord":
        desc = f"**Policy:** `{h['policy_id']}`\n**Summary:** {h['headline']}"
        if h["top_issues"]:
            desc += "\n\n" + "\n".join(f"- {x}" for x in h["top_issues"][:8])
        embed: dict[str, Any] = {
            "title": h["title"][:256],
            "description": desc[:3800],
            "color": color_hex,
        }
        if report_url:
            embed["url"] = report_url
        return {"embeds": [embed]}

    if prov == "feishu":
        elements: list[dict[str, Any]] = [
            {
                "tag": "markdown",
                "content": f"**Policy:** `{h['policy_id']}`\n**Summary:** {h['headline']}"
                + (
                    "\n\n" + "\n".join(f"- {x}" for x in h["top_issues"][:8])
                    if h["top_issues"]
                    else ""
                )
                + (f"\n\n[查看完整报告]({report_url})" if report_url else ""),
            }
        ]
        return {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": h["title"][:120]},
                    "template": feishu_template,
                },
                "elements": elements,
            },
        }

    # WeCom (企业微信)
    return {
        "msg_type": "markdown",
        "msgtype": "markdown",
        "markdown": {"content": md_body[:3800]},
    }


def send_webhook_notification(
    report: dict[str, Any],
    *,
    provider: str,
    webhook_url: str,
    report_url: str = "",
    lang: str = "en",
    timeout_sec: int = 15,
) -> dict[str, Any]:
    """POST a formatted BlendGate report notification to a team webhook URL."""
    url = webhook_url.strip()
    if not (url.startswith("https://") or url.startswith("http://")):
        raise ValueError("Webhook URL must start with https:// or http://")

    payload = build_webhook_payload(report, provider, report_url=report_url, lang=lang)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:  # noqa: S310
        body = resp.read().decode("utf-8", errors="replace")
        return {"status_code": int(resp.status), "response_body": body[:500], "provider": provider}

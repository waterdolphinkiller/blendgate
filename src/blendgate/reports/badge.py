"""Matte industrial SVG Quality Gate badge generator for README, PRs, Fab, and Asset Store listings."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

_STATUS_COLORS = {
    "pass": "#1f6f3c",
    "warning": "#8a6116",
    "fail": "#9e2a2b",
    "regression_fail": "#9e2a2b",
    "error": "#9e2a2b",
    "incomplete": "#305680",
}


def _estimate_text_width(text: str) -> int:
    # Conservative crisp monospace/sans width estimate (px) so text never clips across OS fonts
    return max(44, int(len(text) * 6.8) + 18)


def _badge_label_and_value(report: dict[str, Any], *, label: str | None = None) -> tuple[str, str, str]:
    """Derive `(left_label, right_value, hex_color)` from any BlendGate scan, batch, or diff report."""
    status = str(report.get("status", "unknown")).lower()
    summary = report.get("summary") or {}

    if "assets" in report and isinstance(report.get("assets"), list):
        left = label or "BlendGate Batch"
        total = int(summary.get("total_assets", 0))
        rate = float(summary.get("pass_rate_pct", 100.0))
        fails = int(summary.get("failed_assets", 0)) + int(summary.get("error_assets", 0))
        if status == "pass":
            val = f"{rate:.0f}% PASS · {total} assets"
            color = _STATUS_COLORS["pass"]
        else:
            val = f"{rate:.0f}% PASS · {fails} failed"
            color = _STATUS_COLORS.get(status, "#9e2a2b")
        return (left, val, color)

    if "regressions" in report and isinstance(report.get("regressions"), list):
        left = label or "BlendGate Diff"
        regs = len(report.get("regressions") or [])
        if status == "pass":
            return (left, "PASS · 0 regressions", _STATUS_COLORS["pass"])
        return (left, f"REGRESSION · {regs} found", _STATUS_COLORS["regression_fail"])

    left = label or "BlendGate"
    score = summary.get("quality_score")
    grade = str(summary.get("quality_grade") or "").strip()
    errs = int(summary.get("errors", 0))
    warns = int(summary.get("warnings", 0))
    if report.get("error"):
        return (left, "ERROR · inspect failed", _STATUS_COLORS["error"])
    if status == "pass":
        if score is not None:
            grade_bit = f" {grade}" if grade else ""
            warn_bit = f" · {warns} warn" if warns > 0 else ""
            val = f"PASS {float(score):.0f}/100{grade_bit}{warn_bit}"
        else:
            val = "PASS"
        return (left, val, _STATUS_COLORS["pass"] if warns == 0 else _STATUS_COLORS["warning"])
    if status == "incomplete":
        return (left, f"INCOMPLETE · {summary.get('not_checked', 0)} unchecked", _STATUS_COLORS["incomplete"])
    val = f"FAIL · {errs} error{'s' if errs != 1 else ''}" if errs > 0 else f"FAIL · {warns} warning{'s' if warns != 1 else ''}"
    return (left, val, _STATUS_COLORS.get(status, "#9e2a2b"))


def render_badge_svg(report: dict[str, Any], *, label: str | None = None) -> str:
    """Render a crisp matte flat SVG quality badge (zero gradients, zero external fonts)."""
    left, right, right_bg = _badge_label_and_value(report, label=label)
    left_w = _estimate_text_width(left)
    right_w = _estimate_text_width(right)
    total_w = left_w + right_w
    height = 24

    left_x = left_w / 2.0
    right_x = left_w + (right_w / 2.0)
    aria = html.escape(f"{left}: {right}", quote=True)
    left_esc = html.escape(left)
    right_esc = html.escape(right)

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{height}" '
        f'viewBox="0 0 {total_w} {height}" role="img" aria-label="{aria}">'
        f"<title>{aria}</title>"
        f'<rect width="{total_w}" height="{height}" rx="3" fill="#181c21"/>'
        f'<path d="M{left_w} 0h{right_w - 3}a3 3 0 0 1 3 3v{height - 6}a3 3 0 0 1-3 3h-{right_w - 3}z" fill="{right_bg}"/>'
        f'<rect x="0.5" y="0.5" width="{total_w - 1}" height="{height - 1}" rx="2.5" fill="none" stroke="#2d3540"/>'
        f'<g fill="#e6edf3" text-anchor="middle" font-family="ui-monospace,SFMono-Regular,Consolas,monospace" font-size="11" font-weight="600">'
        f'<text x="{left_x:.1f}" y="15.5">{left_esc}</text>'
        f'<text x="{right_x:.1f}" y="15.5">{right_esc}</text>'
        f"</g></svg>\n"
    )


def write_badge_svg(report: dict[str, Any], out_path: Path, *, label: str | None = None) -> Path:
    """Write a BlendGate SVG quality badge to disk."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_badge_svg(report, label=label), encoding="utf-8")
    return out_path

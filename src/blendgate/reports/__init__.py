"""BlendGate report engines (JSON, single-file HTML, SARIF 2.1.0, matte SVG quality badge)."""

from __future__ import annotations

from blendgate.reports.badge import render_badge_svg, write_badge_svg
from blendgate.reports.html_report import (
    render_batch_html,
    render_regression_html,
    render_scan_html,
    write_html_report,
)
from blendgate.reports.json_report import serialize_json, write_json_report
from blendgate.reports.sarif_report import build_sarif_log, write_sarif_report

__all__ = [
    "build_sarif_log",
    "render_badge_svg",
    "render_batch_html",
    "render_regression_html",
    "render_scan_html",
    "serialize_json",
    "write_badge_svg",
    "write_html_report",
    "write_json_report",
    "write_sarif_report",
]

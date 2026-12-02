"""BlendGate Baseline & Regression Diff Engine (Module B)."""

from __future__ import annotations

from blendgate.regression.baseline import build_baseline_from_scan, create_baseline, load_baseline
from blendgate.regression.diff import compare_against_baseline, compare_snapshots
from blendgate.regression.matcher import ObjectMatch, match_objects

__all__ = [
    "ObjectMatch",
    "build_baseline_from_scan",
    "compare_against_baseline",
    "compare_snapshots",
    "create_baseline",
    "load_baseline",
    "match_objects",
]

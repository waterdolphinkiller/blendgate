"""Safe dry-run repair planning and explicit opt-in R2 repair execution."""

from __future__ import annotations

from blendgate.repairs.actions import apply_with_rescan
from blendgate.repairs.planner import SUPPORTED_R2_ACTIONS, build_repair_plan, plan_from_scan

__all__ = ["SUPPORTED_R2_ACTIONS", "apply_with_rescan", "build_repair_plan", "plan_from_scan"]

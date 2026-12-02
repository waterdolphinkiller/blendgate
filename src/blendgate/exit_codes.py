"""Stable CI/CD exit codes defined by BlendGate v3.0."""

from __future__ import annotations

from enum import IntEnum


class ExitCode(IntEnum):
    """Deterministic exit codes for CLI, CI/CD, and Agent integration.

    0 - PASS: Quality gate passed (warnings allowed unless --fail-on=warning).
    1 - FAIL: One or more blocking rule failures triggered.
    2 - CONFIG_ERROR: Invalid CLI arguments, missing files, or invalid policy profile.
    3 - BLENDER_ERROR: Blender executable not found, crashed, or timed out.
    4 - INCOMPLETE: Required checks returned `not_checked` and policy blocks incomplete runs.
    5 - REGRESSION_FAIL: Baseline comparison detected a blocking regression.
    """

    PASS = 0
    FAIL = 1
    CONFIG_ERROR = 2
    BLENDER_ERROR = 3
    INCOMPLETE = 4
    REGRESSION_FAIL = 5

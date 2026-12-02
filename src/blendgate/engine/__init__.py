"""BlendGate Core Rule Engine — typed AssetIR + pluggable RuleRegistry + built-in rules."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

# Importing builtin_rules registers all built-in rules into DEFAULT_RULE_REGISTRY
from blendgate.engine import builtin_rules as _builtin_rules  # noqa: F401
from blendgate.engine.ir import Finding, ModifierIR, ObjectIR, SceneIR, TextureIR, make_finding
from blendgate.engine.registry import (
    DEFAULT_RULE_REGISTRY,
    RuleRegistry,
    RuleSpec,
    is_name_excluded,
    register_rule,
)


def build_rule_registry(
    *,
    rules_dirs: Sequence[str | Path] | None = None,
    load_entry_points: bool = True,
) -> RuleRegistry:
    """Create a ready-to-use RuleRegistry containing built-in, entry-point, and custom `--rules-dir` plugins."""
    reg = DEFAULT_RULE_REGISTRY.clone()
    if load_entry_points:
        reg.load_entry_points()
    for d in rules_dirs or []:
        reg.load_rules_dir(d)
    return reg


def evaluate_scene_ir(
    scene_ir: SceneIR,
    policy: dict[str, Any],
    *,
    registry: RuleRegistry | None = None,
    rules_dirs: list[str | Path] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate all applicable rules (built-in + studio plugins) on a canonical SceneIR."""
    reg = registry or build_rule_registry(rules_dirs=rules_dirs)
    return reg.evaluate(scene_ir, policy)


__all__ = [
    "DEFAULT_RULE_REGISTRY",
    "Finding",
    "ModifierIR",
    "ObjectIR",
    "RuleRegistry",
    "RuleSpec",
    "SceneIR",
    "TextureIR",
    "build_rule_registry",
    "evaluate_scene_ir",
    "is_name_excluded",
    "make_finding",
    "register_rule",
]

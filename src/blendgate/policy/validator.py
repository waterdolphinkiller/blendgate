"""Policy profile schema and semantic validation."""

from __future__ import annotations

import math
import re
from typing import Any

from blendgate.policy.waivers import parse_waiver_expiry
from blendgate.schemas import validate_against_schema

VALID_SEVERITIES = {"error", "warning", "info"}
VALID_FAIL_ON = {"error", "warning"}


def _check_regex(pattern: Any, location: str, errors: list[str]) -> None:
    if not isinstance(pattern, str):
        errors.append(f"{location}: regex pattern must be a string, got {type(pattern).__name__}")
        return
    try:
        re.compile(pattern)
    except re.error as exc:
        errors.append(f"{location}: invalid regular expression '{pattern}': {exc}")


def validate_policy(policy: dict[str, Any]) -> list[str]:
    """Validate a resolved BlendGate policy dict. Returns a list of error strings."""
    errors: list[str] = []

    if not isinstance(policy, dict):
        return ["Policy root must be a mapping/object."]

    # JSON Schema validation (when optional jsonschema is installed)
    errors.extend(validate_against_schema(policy, "policy-profile.schema.json"))

    # Pure-Python deterministic checks (always active even without jsonschema)
    schema_ver = policy.get("schema_version")
    if schema_ver != 1:
        errors.append(f"schema_version must be 1, got {schema_ver!r}")

    profile = policy.get("profile")
    if not isinstance(profile, dict):
        errors.append("Missing or invalid 'profile' section.")
    else:
        if not isinstance(profile.get("id"), str) or not profile["id"].strip():
            errors.append("profile.id must be a non-empty string.")
        if not isinstance(profile.get("name"), str) or not profile["name"].strip():
            errors.append("profile.name must be a non-empty string.")

    scope = policy.get("scope", {})
    if scope is not None:
        if not isinstance(scope, dict):
            errors.append("'scope' must be a mapping.")
        else:
            exc = scope.get("exclude_objects", {})
            if isinstance(exc, dict):
                for idx, pat in enumerate(exc.get("name_patterns", []) or []):
                    _check_regex(pat, f"scope.exclude_objects.name_patterns[{idx}]", errors)

    rules = policy.get("rules")
    if not isinstance(rules, dict):
        errors.append("Missing or invalid 'rules' mapping.")
    else:
        for rule_id, rule_cfg in rules.items():
            if not isinstance(rule_cfg, dict):
                errors.append(f"rules.{rule_id}: rule config must be a mapping.")
                continue
            sev = rule_cfg.get("severity")
            if sev is not None and sev not in VALID_SEVERITIES:
                errors.append(f"rules.{rule_id}.severity: must be one of {sorted(VALID_SEVERITIES)}, got {sev!r}")
            enabled = rule_cfg.get("enabled")
            if enabled is not None and not isinstance(enabled, bool):
                errors.append(f"rules.{rule_id}.enabled: must be boolean.")

            for regex_key in ("pattern", "bone_name_regex", "name_pattern", "collider_pattern"):
                if regex_key in rule_cfg and rule_cfg[regex_key] is not None:
                    _check_regex(rule_cfg[regex_key], f"rules.{rule_id}.{regex_key}", errors)

            for idx, pat in enumerate(rule_cfg.get("exclude_name_patterns", []) or []):
                _check_regex(pat, f"rules.{rule_id}.exclude_name_patterns[{idx}]", errors)

            if rule_id == "texture.color_space_role":
                sub_rules = rule_cfg.get("rules", [])
                if not isinstance(sub_rules, list):
                    errors.append("rules.texture.color_space_role.rules: must be a list.")
                else:
                    for idx, item in enumerate(sub_rules):
                        if not isinstance(item, dict):
                            errors.append(f"rules.texture.color_space_role.rules[{idx}]: must be a mapping.")
                            continue
                        if "suffix_pattern" in item:
                            _check_regex(
                                item["suffix_pattern"],
                                f"rules.texture.color_space_role.rules[{idx}].suffix_pattern",
                                errors,
                            )

            if rule_id == "geometry.triangle_budget" and "max_triangles" in rule_cfg:
                val = rule_cfg["max_triangles"]
                if not isinstance(val, int) or isinstance(val, bool) or val < 1:
                    errors.append("rules.geometry.triangle_budget.max_triangles: must be a positive integer.")

            if rule_id == "texture.max_dimension" and "max_dimension" in rule_cfg:
                val = rule_cfg["max_dimension"]
                if not isinstance(val, int) or isinstance(val, bool) or val < 1:
                    errors.append("rules.texture.max_dimension.max_dimension: must be a positive integer.")

            if rule_id == "uv.out_of_bounds" and "allowed_range" in rule_cfg:
                rng = rule_cfg["allowed_range"]
                if not (
                    isinstance(rng, list)
                    and len(rng) == 2
                    and all(
                        not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(float(v))
                        for v in rng
                    )
                ):
                    errors.append("rules.uv.out_of_bounds.allowed_range: must be a 2-number finite list [min, max].")
                elif rng[0] >= rng[1]:
                    errors.append("rules.uv.out_of_bounds.allowed_range: min must be strictly less than max.")

    gate = policy.get("gate", {})
    if gate is not None:
        if not isinstance(gate, dict):
            errors.append("'gate' must be a mapping.")
        else:
            fail_on = gate.get("fail_on")
            if fail_on is not None and fail_on not in VALID_FAIL_ON:
                errors.append(f"gate.fail_on: must be one of {sorted(VALID_FAIL_ON)}, got {fail_on!r}")

    waivers = policy.get("waivers")
    if waivers is not None:
        if not isinstance(waivers, list):
            errors.append("'waivers' must be a list of waiver entries.")
        else:
            for idx, item in enumerate(waivers):
                if not isinstance(item, dict):
                    errors.append(f"waivers[{idx}]: must be a mapping.")
                    continue
                if not isinstance(item.get("rule_id"), str) or not item["rule_id"].strip():
                    errors.append(f"waivers[{idx}].rule_id: must be a non-empty string.")
                if not isinstance(item.get("reason"), str) or not item["reason"].strip():
                    errors.append(f"waivers[{idx}].reason: must be a non-empty string.")
                if item.get("object_pattern"):
                    _check_regex(item["object_pattern"], f"waivers[{idx}].object_pattern", errors)
                if item.get("expires") is not None and str(item.get("expires")).strip() != "":
                    _, exp_invalid = parse_waiver_expiry(item.get("expires"))
                    if exp_invalid:
                        errors.append(
                            f"waivers[{idx}].expires: invalid ISO date '{item.get('expires')}' (expected YYYY-MM-DD)."
                        )

    # Deduplicate while preserving order
    seen: set[str] = set()
    unique_errors: list[str] = []
    for err in errors:
        if err not in seen:
            seen.add(err)
            unique_errors.append(err)
    return unique_errors

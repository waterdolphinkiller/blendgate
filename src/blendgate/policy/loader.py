"""Policy profile loading, composable `includes` DAG & `extends` resolution, and canonical hashing."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from blendgate.policy.validator import validate_policy

PROFILES_DIR = Path(__file__).resolve().parent / "profiles"
MAX_INCLUDE_DEPTH = 4


class PolicyError(ValueError):
    """Raised when a policy profile cannot be loaded, composed, inherited, or validated."""


@dataclass(frozen=True)
class ResolvedPolicy:
    """Immutable snapshot of a resolved policy profile plus its canonical SHA-256 hash."""

    data: dict[str, Any]
    policy_id: str
    policy_hash: str
    source_path: str
    parent_path: str | None = None
    included_paths: tuple[str, ...] = ()


def list_builtin_profiles() -> list[dict[str, str]]:
    """List bundled built-in policy profiles and composable packs shipped with BlendGate."""
    items: list[dict[str, str]] = []
    if not PROFILES_DIR.is_dir():
        return items
    for p in sorted(PROFILES_DIR.glob("*.yaml")):
        try:
            with p.open("r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
            prof = raw.get("profile", {}) if isinstance(raw, dict) else {}
            items.append(
                {
                    "id": str(prof.get("id", p.stem)),
                    "name": str(prof.get("name", p.stem)),
                    "target_engine": str(prof.get("target_engine", "generic")),
                    "asset_type": str(prof.get("asset_type", "static_prop")),
                    "path": str(p),
                }
            )
        except Exception:  # noqa: BLE001
            continue
    return items


def resolve_profile_path(profile_ref: str | Path, *, relative_to: Path | None = None) -> Path:
    """Resolve a profile reference (file path or built-in profile slug)."""
    ref_str = str(profile_ref).strip()
    candidate = Path(ref_str).expanduser()

    if relative_to is not None and not candidate.is_absolute():
        rel_candidate = (relative_to / candidate).resolve()
        if rel_candidate.is_file():
            return rel_candidate

    if candidate.is_file():
        return candidate.resolve()

    # Check built-in profiles by stem or filename
    for builtin_name in (ref_str, f"{ref_str}.yaml", f"{ref_str}.yml"):
        builtin_candidate = PROFILES_DIR / builtin_name
        if builtin_candidate.is_file():
            return builtin_candidate.resolve()

    raise PolicyError(f"Policy profile not found: {profile_ref}")


def _read_yaml_or_json(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PolicyError(f"Unable to read policy file {path}: {exc}") from exc

    try:
        if path.suffix.lower() == ".json":
            data = json.loads(text)
        else:
            data = yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise PolicyError(f"Failed to parse policy file {path}: {exc}") from exc

    if data is None:
        return {}
    if not isinstance(data, dict):
        raise PolicyError(f"Invalid policy structure in {path}: expected top-level mapping.")
    return data


def _merge_policy_dicts(parent: dict[str, Any], child: dict[str, Any]) -> dict[str, Any]:
    """Merge child overrides onto parent policy at section and per-rule parameter granularity."""
    merged = copy.deepcopy(parent)

    for key, val in child.items():
        if key in {"extends", "includes"}:
            continue
        if key == "rules" and isinstance(merged.get("rules"), dict) and isinstance(val, dict):
            merged_rules = copy.deepcopy(merged["rules"])
            for rule_id, child_rule_cfg in val.items():
                if isinstance(merged_rules.get(rule_id), dict) and isinstance(child_rule_cfg, dict):
                    merged_rules[rule_id] = {**merged_rules[rule_id], **copy.deepcopy(child_rule_cfg)}
                else:
                    merged_rules[rule_id] = copy.deepcopy(child_rule_cfg)
            merged["rules"] = merged_rules
        elif (
            key in {"profile", "gate", "report", "regression"}
            and isinstance(merged.get(key), dict)
            and isinstance(val, dict)
        ):
            merged[key] = {**merged[key], **copy.deepcopy(val)}
        elif key == "scope" and isinstance(merged.get("scope"), dict) and isinstance(val, dict):
            merged_scope = copy.deepcopy(merged["scope"])
            for s_key, s_val in val.items():
                if isinstance(merged_scope.get(s_key), dict) and isinstance(s_val, dict):
                    merged_scope[s_key] = {**merged_scope[s_key], **copy.deepcopy(s_val)}
                else:
                    merged_scope[s_key] = copy.deepcopy(s_val)
            merged["scope"] = merged_scope
        elif key == "waivers" and isinstance(merged.get("waivers"), list) and isinstance(val, list):
            merged["waivers"] = copy.deepcopy(merged["waivers"]) + copy.deepcopy(val)
        else:
            merged[key] = copy.deepcopy(val)

    merged.pop("extends", None)
    merged.pop("includes", None)
    return merged


def compute_policy_hash(resolved_policy: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hex digest of a resolved policy dictionary."""
    canonical = json.dumps(resolved_policy, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _resolve_graph(
    profile_path: Path,
    *,
    ancestors: tuple[Path, ...],
    depth: int,
    included_accum: list[str],
) -> tuple[dict[str, Any], str | None]:
    """Recursively resolve `extends` (single-level) and composable `includes` DAG (max depth 4)."""
    if depth > MAX_INCLUDE_DEPTH:
        raise PolicyError(
            f"Maximum policy include depth ({MAX_INCLUDE_DEPTH}) exceeded while resolving '{profile_path}'."
        )

    raw_data = _read_yaml_or_json(profile_path)
    next_ancestors = (*ancestors, profile_path)

    accumulated: dict[str, Any] = {}
    parent_path_str: str | None = None

    # 1. Resolve optional single-level `extends` (preserved for backwards compatibility)
    parent_ref = raw_data.get("extends")
    if parent_ref:
        if not isinstance(parent_ref, str):
            raise PolicyError(f"'extends' in {profile_path} must be a string path or built-in profile name.")
        parent_path = resolve_profile_path(parent_ref, relative_to=profile_path.parent)
        if parent_path in next_ancestors:
            raise PolicyError(f"Circular policy inheritance detected: {profile_path} extends {parent_path}.")
        parent_raw = _read_yaml_or_json(parent_path)
        if parent_raw.get("extends"):
            raise PolicyError(
                f"Multi-level policy inheritance is not supported: parent '{parent_path}' also defines 'extends'. "
                "Use composable 'includes: [...]' for multi-pack policy composition."
            )
        parent_resolved, _ = _resolve_graph(
            parent_path,
            ancestors=next_ancestors,
            depth=depth + 1,
            included_accum=included_accum,
        )
        accumulated = _merge_policy_dicts(accumulated, parent_resolved)
        parent_path_str = str(parent_path)

    # 2. Resolve composable `includes: [...]` DAG left-to-right
    includes_ref = raw_data.get("includes")
    if includes_ref is not None:
        if not isinstance(includes_ref, list) or not all(isinstance(x, str) and x.strip() for x in includes_ref):
            raise PolicyError(f"'includes' in {profile_path} must be a list of non-empty profile paths or names.")
        for inc_ref in includes_ref:
            inc_path = resolve_profile_path(inc_ref, relative_to=profile_path.parent)
            if inc_path in next_ancestors:
                raise PolicyError(f"Circular policy include detected: {profile_path} includes {inc_path}.")
            inc_resolved, _ = _resolve_graph(
                inc_path,
                ancestors=next_ancestors,
                depth=depth + 1,
                included_accum=included_accum,
            )
            inc_str = str(inc_path)
            if inc_str not in included_accum:
                included_accum.append(inc_str)
            accumulated = _merge_policy_dicts(accumulated, inc_resolved)

    # 3. Apply this profile's own overrides last
    resolved = _merge_policy_dicts(accumulated, raw_data)
    return resolved, parent_path_str


def load_policy(profile_ref: str | Path, *, validate: bool = True) -> ResolvedPolicy:
    """Load a YAML/JSON policy profile, resolve `extends` + `includes` DAG, validate, and hash."""
    profile_path = resolve_profile_path(profile_ref)
    included_accum: list[str] = []

    resolved, parent_path_str = _resolve_graph(
        profile_path,
        ancestors=(),
        depth=0,
        included_accum=included_accum,
    )

    if validate:
        errors = validate_policy(resolved)
        if errors:
            joined = "\n  - ".join(errors)
            raise PolicyError(f"Policy validation failed for {profile_path}:\n  - {joined}")

    policy_id = str(resolved.get("profile", {}).get("id", profile_path.stem))
    policy_hash = compute_policy_hash(resolved)
    return ResolvedPolicy(
        data=resolved,
        policy_id=policy_id,
        policy_hash=policy_hash,
        source_path=str(profile_path),
        parent_path=parent_path_str,
        included_paths=tuple(included_accum),
    )


def load_policy_with_extends(profile_path: str | Path) -> dict[str, Any]:
    """Convenience wrapper returning the resolved policy dictionary (backwards-compatible API)."""
    return load_policy(profile_path, validate=True).data

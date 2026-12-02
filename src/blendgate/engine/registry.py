"""Declarative Pluggable Rule Registry & Studio Plugin Loader (`--rules-dir` + `entry_points`)."""

from __future__ import annotations

import contextvars
import functools
import hashlib
import importlib.metadata
import importlib.util
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from blendgate.engine.ir import Finding, ObjectIR, SceneIR, make_finding

ObjectRuleFn = Callable[[ObjectIR, SceneIR, dict[str, Any]], list[dict[str, Any] | Finding]]
SceneRuleFn = Callable[[SceneIR, dict[str, Any], dict[str, Any]], list[dict[str, Any] | Finding]]


@functools.lru_cache(maxsize=512)
def compile_regex(pattern: str, flags: int = 0) -> re.Pattern[str]:
    """LRU-cached regex compiler to avoid repeated pattern parsing inside per-object loops."""
    return re.compile(pattern, flags)


@dataclass(frozen=True)
class RuleSpec:
    """Metadata and callable for a registered BlendGate validation rule."""

    rule_id: str
    family: str
    scope: str  # "object" | "scene"
    fn: Callable[..., list[dict[str, Any] | Finding]]
    formats: tuple[str, ...] = ("blend", "fbx", "glb", "gltf", "usd")
    object_types: tuple[str, ...] = ("MESH",)
    default_enabled: bool = True
    default_severity: str = "error"
    version: int = 1
    description: str = ""
    plugin_source: str = "builtin"


def is_name_excluded(obj_name: str, rule_cfg: dict[str, Any]) -> bool:
    patterns = rule_cfg.get("exclude_name_patterns", []) or []
    return any(compile_regex(pat).search(obj_name) for pat in patterns)


def _normalize_findings(items: list[dict[str, Any] | Finding] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items or []:
        if isinstance(item, Finding):
            out.append(item.to_dict())
        elif isinstance(item, dict):
            out.append(item)
    return out


class RuleRegistry:
    """Extensible registry of built-in and third-party studio validation rules."""

    def __init__(self) -> None:
        self._rules: dict[str, RuleSpec] = {}
        self._loaded_dirs: set[Path] = set()
        self._entrypoints_loaded: bool = False

    def register(self, spec: RuleSpec) -> None:
        self._rules[spec.rule_id] = spec

    def rule(
        self,
        rule_id: str,
        *,
        family: str | None = None,
        scope: str = "object",
        formats: tuple[str, ...] = ("blend", "fbx", "glb", "gltf", "usd"),
        object_types: tuple[str, ...] = ("MESH",),
        default_enabled: bool = True,
        default_severity: str = "error",
        description: str = "",
        plugin_source: str = "custom",
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator registering a rule callable on this registry."""
        fam = family or rule_id.split(".", 1)[0]

        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.register(
                RuleSpec(
                    rule_id=rule_id,
                    family=fam,
                    scope=scope,
                    fn=fn,
                    formats=formats,
                    object_types=object_types,
                    default_enabled=default_enabled,
                    default_severity=default_severity,
                    description=description or (fn.__doc__ or "").strip(),
                    plugin_source=plugin_source,
                )
            )
            return fn

        return _decorator

    def clone(self) -> RuleRegistry:
        """Create an isolated copy (useful when loading per-run `--rules-dir` plugins)."""
        copy_reg = RuleRegistry()
        copy_reg._rules = dict(self._rules)
        copy_reg._loaded_dirs = set(self._loaded_dirs)
        copy_reg._entrypoints_loaded = self._entrypoints_loaded
        return copy_reg

    def get(self, rule_id: str) -> RuleSpec | None:
        return self._rules.get(rule_id)

    def list_rules(self) -> list[RuleSpec]:
        return [self._rules[k] for k in sorted(self._rules.keys())]

    def list_specs(self) -> list[RuleSpec]:
        return self.list_rules()

    def rule_ids(self) -> list[str]:
        return sorted(self._rules.keys())

    def load_rules_dir(self, rules_dir: str | Path) -> list[str]:
        """Dynamically load `.py` studio rule plugin modules from a directory.

        Plugins can either use `@register_rule(...)` (bound to the active registry during import)
        or define a `register_rules(registry)` hook function.
        """
        directory = Path(rules_dir).expanduser().resolve()
        if not directory.is_dir():
            raise FileNotFoundError(f"Custom rules directory not found: {directory}")

        with _PLUGIN_LOAD_LOCK:
            if directory in self._loaded_dirs:
                return []

            before = set(self._rules.keys())
            token = _ACTIVE_LOADING_REGISTRY.set(self)
            try:
                for py_file in sorted(directory.glob("*.py")):
                    if py_file.name.startswith("_"):
                        continue
                    file_before = set(self._rules.keys())
                    mod_hash = hashlib.sha1(str(py_file).encode("utf-8")).hexdigest()[:10]
                    mod_name = f"blendgate_plugin_{py_file.stem}_{mod_hash}"
                    spec = importlib.util.spec_from_file_location(mod_name, py_file)
                    if spec is None or spec.loader is None:
                        continue
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[mod_name] = module
                    spec.loader.exec_module(module)
                    hook = getattr(module, "register_rules", None)
                    if callable(hook):
                        hook(self)
                    # Stamp plugin_source with exact file path for traceability
                    for added_id in set(self._rules.keys()) - file_before:
                        existing = self._rules[added_id]
                        if existing.plugin_source == "custom":
                            self._rules[added_id] = replace(existing, plugin_source=str(py_file))
                self._loaded_dirs.add(directory)
            finally:
                _ACTIVE_LOADING_REGISTRY.reset(token)

            after = set(self._rules.keys())
            return sorted(after - before)

    def load_entry_points(self, group: str = "blendgate.rules") -> list[str]:
        """Discover installed third-party Python package rule plugins via `entry_points`."""
        with _PLUGIN_LOAD_LOCK:
            if self._entrypoints_loaded:
                return []
            before = set(self._rules.keys())
            token = _ACTIVE_LOADING_REGISTRY.set(self)
            try:
                eps = importlib.metadata.entry_points()
                selected = eps.select(group=group) if hasattr(eps, "select") else eps.get(group, [])
                for ep in selected:
                    loaded = ep.load()
                    if callable(loaded):
                        loaded(self)
                self._entrypoints_loaded = True
            finally:
                _ACTIVE_LOADING_REGISTRY.reset(token)
            return sorted(set(self._rules.keys()) - before)

    def evaluate(
        self,
        scene_ir: SceneIR,
        policy: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Evaluate all applicable registered rules (scene + per-object) against a SceneIR.

        Fault isolation: unhandled exceptions inside third-party / `--rules-dir` custom plugins
        emit a structured `not_checked` diagnostic finding rather than aborting built-in gates.
        """
        rules_cfg: dict[str, Any] = policy.get("rules", {}) or {}
        active_fmts = {f for f in (scene_ir.adapter, scene_ir.asset_format) if f}
        findings: list[dict[str, Any]] = []

        # Preserve deterministic ordering: scene rules first, then per-object rules
        all_specs = self.list_rules()
        scene_specs = [s for s in all_specs if s.scope == "scene" and bool(active_fmts.intersection(s.formats))]
        obj_specs = [s for s in all_specs if s.scope == "object" and bool(active_fmts.intersection(s.formats))]

        for spec in scene_specs:
            cfg = rules_cfg.get(spec.rule_id)
            if cfg is None:
                if not spec.default_enabled:
                    continue
                effective_cfg: dict[str, Any] = {"enabled": True, "severity": spec.default_severity}
            else:
                if not cfg.get("enabled", spec.default_enabled):
                    continue
                effective_cfg = {"severity": spec.default_severity, **cfg}
            try:
                findings.extend(_normalize_findings(spec.fn(scene_ir, effective_cfg, policy)))
            except Exception as exc:  # noqa: BLE001
                if spec.plugin_source == "builtin":
                    raise
                findings.append(
                    make_finding(
                        rule_id=spec.rule_id,
                        severity="error",
                        status="not_checked",
                        required=bool(effective_cfg.get("required", True)),
                        asset=scene_ir.asset_name,
                        object_path="Scene",
                        summary=f"Custom rule plugin '{spec.rule_id}' raised {type(exc).__name__}: {exc}",
                        observed={"exception": type(exc).__name__, "message": str(exc), "plugin": spec.plugin_source},
                        expected="plugin executes without raising",
                        hint=f"Fix unhandled exception in studio plugin '{spec.plugin_source}'.",
                    )
                )

        for obj in scene_ir.objects:
            for spec in obj_specs:
                if spec.object_types and obj.type not in spec.object_types:
                    continue
                cfg = rules_cfg.get(spec.rule_id)
                if cfg is None:
                    if not spec.default_enabled:
                        continue
                    effective_cfg = {"enabled": True, "severity": spec.default_severity}
                else:
                    if not cfg.get("enabled", spec.default_enabled):
                        continue
                    effective_cfg = {"severity": spec.default_severity, **cfg}
                if is_name_excluded(obj.name, effective_cfg):
                    continue
                try:
                    findings.extend(_normalize_findings(spec.fn(obj, scene_ir, effective_cfg)))
                except Exception as exc:  # noqa: BLE001
                    if spec.plugin_source == "builtin":
                        raise
                    findings.append(
                        make_finding(
                            rule_id=spec.rule_id,
                            severity="error",
                            status="not_checked",
                            required=bool(effective_cfg.get("required", True)),
                            asset=scene_ir.asset_name,
                            object_path=obj.object_path,
                            summary=f"Custom rule plugin '{spec.rule_id}' raised {type(exc).__name__}: {exc}",
                            observed={"exception": type(exc).__name__, "message": str(exc), "plugin": spec.plugin_source},
                            expected="plugin executes without raising",
                            hint=f"Fix unhandled exception in studio plugin '{spec.plugin_source}'.",
                        )
                    )

        return findings


DEFAULT_RULE_REGISTRY = RuleRegistry()
_PLUGIN_LOAD_LOCK = threading.RLock()
_ACTIVE_LOADING_REGISTRY: contextvars.ContextVar[RuleRegistry] = contextvars.ContextVar(
    "_active_loading_registry",
    default=DEFAULT_RULE_REGISTRY,
)


def register_rule(
    rule_id: str,
    *,
    family: str | None = None,
    scope: str = "object",
    formats: tuple[str, ...] = ("blend", "fbx", "glb", "gltf", "usd"),
    object_types: tuple[str, ...] = ("MESH",),
    default_enabled: bool = True,
    default_severity: str = "error",
    description: str = "",
    plugin_source: str = "custom",
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Top-level decorator for built-in and studio custom rule plugins (`@register_rule`)."""
    target_reg = _ACTIVE_LOADING_REGISTRY.get()
    return target_reg.rule(
        rule_id,
        family=family,
        scope=scope,
        formats=formats,
        object_types=object_types,
        default_enabled=default_enabled,
        default_severity=default_severity,
        description=description,
        plugin_source=plugin_source,
    )

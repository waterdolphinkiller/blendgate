"""Zero-config studio project discovery (`.blendgate.yaml`) & glob-based `path_profiles` routing."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from blendgate.policy.waivers import parse_waiver_expiry

CONFIG_FILENAMES = (".blendgate.yaml", ".blendgate.yml", "blendgate.yaml")
SUPPORTED_STARTER_PRESETS = ("unreal", "nanite", "unity", "godot", "ai-3d", "web-spatial", "visionos")


@dataclass(frozen=True)
class PathProfileRule:
    """Routes matching asset paths (POSIX glob) to a specific BlendGate policy profile."""

    glob: str
    profile: str


@dataclass(frozen=True)
class ProjectConfig:
    """Resolved studio repository configuration discovered from `.blendgate.yaml`."""

    root_dir: Path
    config_path: Path
    default_profile: str = "generic-static-prop"
    rules_dirs: tuple[Path, ...] = ()
    path_profiles: tuple[PathProfileRule, ...] = ()
    waivers: tuple[dict[str, Any], ...] = ()
    report_dir: Path | None = None
    lang: str | None = None
    fail_on: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def resolve_profile_for_asset(self, asset_path: Path, fallback: str | None = None) -> str:
        """Select the first matching `path_profiles` rule for `asset_path`, or fallback/default."""
        resolved = asset_path.expanduser().resolve()
        try:
            rel_posix = resolved.relative_to(self.root_dir).as_posix()
        except ValueError:
            rel_posix = resolved.name

        rel_path_obj = PurePosixPath(rel_posix)
        for rule in self.path_profiles:
            pat = rule.glob.replace("\\", "/").strip()
            if not pat:
                continue
            matched = False
            if "/" not in pat:
                matched = fnmatch.fnmatch(resolved.name, pat)
            elif hasattr(rel_path_obj, "full_match"):
                try:
                    matched = rel_path_obj.full_match(pat)
                except ValueError:
                    matched = fnmatch.fnmatch(rel_posix, pat)
            else:
                from blendgate.policy.waivers import _glob_match_posix
                matched = _glob_match_posix(rel_posix, pat)
            if matched:
                return self.resolve_profile_ref(rule.profile)

        return self.resolve_profile_ref(fallback or self.default_profile)

    def resolve_profile_ref(self, ref: str) -> str:
        """Resolve a profile reference relative to the `.blendgate.yaml` root directory."""
        p = Path(ref)
        if not p.is_absolute():
            local = (self.root_dir / p).resolve()
            if local.is_file():
                return str(local)
        return ref

    def _resolve_profile_ref(self, ref: str) -> str:
        return self.resolve_profile_ref(ref)


def load_project_config(config_path: str | Path) -> ProjectConfig:
    """Parse an explicit `.blendgate.yaml` file."""
    p = Path(config_path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"BlendGate project config not found: {p}")

    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid BlendGate config in {p}: expected top-level mapping.")

    root = p.parent
    raw_rules_dirs = raw.get("rules_dirs")
    if raw_rules_dirs is None:
        raw_rules_dirs = []
    elif not isinstance(raw_rules_dirs, list):
        raise ValueError(f"Invalid BlendGate config in {p}: 'rules_dirs' must be a list of directory paths.")
    rules_dirs = tuple(
        (root / str(d)).resolve() if not Path(str(d)).is_absolute() else Path(str(d)).resolve()
        for d in raw_rules_dirs
        if str(d).strip()
    )

    raw_path_profiles = raw.get("path_profiles")
    if raw_path_profiles is None:
        raw_path_profiles = []
    elif not isinstance(raw_path_profiles, list):
        raise ValueError(f"Invalid BlendGate config in {p}: 'path_profiles' must be a list of routing rules.")
    path_rules: list[PathProfileRule] = []
    for idx, item in enumerate(raw_path_profiles):
        if not isinstance(item, dict) or not item.get("glob") or not item.get("profile"):
            raise ValueError(
                f"Invalid BlendGate config in {p}: path_profiles[{idx}] must be a mapping with 'glob' and 'profile'."
            )
        path_rules.append(PathProfileRule(glob=str(item["glob"]), profile=str(item["profile"])))

    raw_waivers_in = raw.get("waivers")
    if raw_waivers_in is None:
        raw_waivers_in = []
    elif not isinstance(raw_waivers_in, list):
        raise ValueError(f"Invalid BlendGate config in {p}: 'waivers' must be a list.")
    raw_waivers: list[dict[str, Any]] = []
    for idx, w in enumerate(raw_waivers_in):
        if not isinstance(w, dict):
            raise ValueError(f"Invalid BlendGate config in {p}: waivers[{idx}] must be a mapping.")
        w_copy = dict(w)
        if not isinstance(w_copy.get("rule_id"), str) or not w_copy["rule_id"].strip():
            raise ValueError(f"Invalid BlendGate config in {p}: waivers[{idx}].rule_id must be a non-empty string.")
        if w_copy.get("object_pattern"):
            try:
                re.compile(str(w_copy["object_pattern"]))
            except re.error as exc:
                raise ValueError(
                    f"Invalid BlendGate config in {p}: waivers[{idx}].object_pattern invalid regex: {exc}"
                ) from exc
        if w_copy.get("expires") is not None and str(w_copy.get("expires")).strip() != "":
            exp_date, exp_invalid = parse_waiver_expiry(w_copy.get("expires"))
            if exp_invalid or exp_date is None:
                raise ValueError(
                    f"Invalid BlendGate config in {p}: waivers[{idx}].expires invalid ISO date "
                    f"{w_copy.get('expires')!r} (expected YYYY-MM-DD)."
                )
            w_copy["expires"] = exp_date.isoformat()
        raw_waivers.append(w_copy)

    rep_dir_raw = raw.get("report_dir")
    rep_dir = (root / str(rep_dir_raw)).resolve() if rep_dir_raw else None

    lang_raw = raw.get("lang")
    if lang_raw is not None and lang_raw not in {"en", "zh"}:
        raise ValueError(f"Invalid BlendGate config in {p}: 'lang' must be 'en' or 'zh', got {lang_raw!r}.")
    fail_on_raw = raw.get("fail_on")
    if fail_on_raw is not None and fail_on_raw not in {"error", "warning"}:
        raise ValueError(f"Invalid BlendGate config in {p}: 'fail_on' must be 'error' or 'warning', got {fail_on_raw!r}.")

    return ProjectConfig(
        root_dir=root,
        config_path=p,
        default_profile=str(raw.get("default_profile") or "generic-static-prop"),
        rules_dirs=rules_dirs,
        path_profiles=tuple(path_rules),
        waivers=tuple(raw_waivers),
        report_dir=rep_dir,
        lang=str(lang_raw) if lang_raw is not None else None,
        fail_on=str(fail_on_raw) if fail_on_raw is not None else None,
        raw=raw,
    )


def discover_project_config(start_path: str | Path) -> ProjectConfig | None:
    """Walk up from `start_path` to find the nearest `.blendgate.yaml` (stops at `.git` root)."""
    cur = Path(start_path).expanduser().resolve()
    if cur.is_file():
        cur = cur.parent

    for directory in (cur, *cur.parents):
        for fname in CONFIG_FILENAMES:
            candidate = directory / fname
            if candidate.is_file():
                return load_project_config(candidate)
        if (directory / ".git").exists():
            break
    return None


def render_starter_config(preset: str = "unreal") -> str:
    """Generate a clean starter `.blendgate.yaml` tailored to a studio pipeline preset."""
    preset_norm = preset.strip().lower()
    default_map = {
        "unreal": "unreal-static-prop",
        "nanite": "unreal-nanite-asset",
        "unity": "unity-static-prop",
        "godot": "godot-static-prop",
        "ai-3d": "ai-3d-intake",
        "web-spatial": "web-mobile-glb",
        "visionos": "spatial-visionos",
    }
    if preset_norm not in default_map:
        valid = ", ".join(sorted(default_map))
        raise ValueError(f"Unknown preset '{preset}'. Expected one of: {valid}")
    default_prof = default_map[preset_norm]
    return f"""# BlendGate Studio Project Configuration (.blendgate.yaml)
# Auto-discovered by `blendgate scan` and `blendgate batch` from any subdirectory.
schema_version: 1
default_profile: {default_prof}
report_dir: ./blendgate-report
lang: en

# Optional directories containing custom studio Python @register_rule plugins:
# rules_dirs:
#   - ./qa_rules

# Glob-based per-directory policy routing (first match wins):
path_profiles:
  - glob: "characters/**"
    profile: unreal-skeletal-mesh
  - glob: "ai_raw/**"
    profile: ai-3d-intake
  - glob: "nanite/**"
    profile: unreal-nanite-asset
  - glob: "web/**"
    profile: web-mobile-glb
  - glob: "spatial/**"
    profile: spatial-visionos
  - glob: "splats/**"
    profile: gaussian-splat-3dgs

# Auditable time-bound waivers (never silently hidden; expired waivers re-activate automatically):
waivers: []
  # - rule_id: "geometry.triangle_budget"
  #   asset_glob: "*HeroStatue*"
  #   object_pattern: "^SM_Hero"
  #   reason: "Approved cinematic hero prop exception (#ART-101)"
  #   approved_by: "lead-ta@studio.com"
  #   expires: "2027-06-30"
"""

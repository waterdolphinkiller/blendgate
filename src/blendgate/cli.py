"""BlendGate CLI — deterministic 3D asset quality gate, regression diff & delivery reports."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

import typer
import yaml

from blendgate import __version__
from blendgate.bridges import (
    build_webhook_payload,
    format_pr_comment_markdown,
    merge_unreal_into_report,
    merge_vlm_into_report,
    parse_unreal_validation_log,
    run_unreal_data_validation,
    run_vlm_visual_judge,
    send_webhook_notification,
)
from blendgate.core.batch import run_batch
from blendgate.core.git_diff import install_git_pre_commit_hook
from blendgate.core.project import discover_project_config, load_project_config, render_starter_config
from blendgate.core.scanner import scan_asset
from blendgate.core.watcher import watch_directory
from blendgate.discovery import diagnose_environment
from blendgate.engine import build_rule_registry
from blendgate.exit_codes import ExitCode
from blendgate.policy import PolicyError, list_builtin_profiles, load_policy
from blendgate.regression import compare_against_baseline, create_baseline, load_baseline
from blendgate.repairs import apply_with_rescan, build_repair_plan
from blendgate.reports import (
    serialize_json,
    write_badge_svg,
    write_html_report,
    write_json_report,
    write_sarif_report,
)
from blendgate.site import build_static_site


def _configure_utf8_stdio() -> None:
    """Prevent Windows cp1252/charmap UnicodeEncodeError when echoing UTF-8 JSON/paths."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


_configure_utf8_stdio()


def _validate_fail_on(fail_on: str | None) -> None:
    if fail_on is not None and fail_on not in {"error", "warning"}:
        typer.secho("--fail-on must be 'error' or 'warning'.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)


def _parse_formats(fmt: str, allowed: set[str]) -> list[str]:
    formats = [f.strip().lower() for f in fmt.split(",") if f.strip()]
    if not formats:
        allowed_str = ", ".join(sorted(allowed))
        typer.secho(f"--format cannot be empty. Choose from: {allowed_str}.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)
    invalid = [f for f in formats if f not in allowed]
    if invalid:
        allowed_str = ", ".join(sorted(allowed))
        typer.secho(f"Unsupported format(s): {invalid}. Choose from: {allowed_str}.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)
    # Preserve order while deduplicating
    return list(dict.fromkeys(formats))

app = typer.Typer(
    name="blendgate",
    help="Deterministic asset quality gate, regression diff, and delivery report engine for Blender.",
    no_args_is_help=True,
    add_completion=False,
)

profile_app = typer.Typer(help="List, validate, and explain YAML/JSON policy profiles.")
rules_app = typer.Typer(help="Inspect built-in and custom studio rule plugins.")
baseline_app = typer.Typer(help="Create and inspect approved asset structural baselines.")
repair_app = typer.Typer(help="Preview or apply explicitly approved low-risk (R2) repairs.")
bridge_app = typer.Typer(help="Engine integration bridges (Unreal Engine DataValidation).")
hook_app = typer.Typer(help="Install Git pre-commit hooks for local 3D asset linting.")
mcp_app = typer.Typer(help="Model Context Protocol (MCP) read-only server for AI Agents.")

app.add_typer(profile_app, name="profile")
app.add_typer(rules_app, name="rules")
app.add_typer(baseline_app, name="baseline")
app.add_typer(repair_app, name="repair")
app.add_typer(bridge_app, name="bridge")
app.add_typer(hook_app, name="hook")
app.add_typer(mcp_app, name="mcp")


@app.command()
def version() -> None:
    """Print BlendGate version."""
    typer.echo(f"blendgate {__version__}")


@app.command()
def doctor(
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit machine-readable JSON diagnostics.")] = False,
) -> None:
    """Detect Blender 5.2 LTS / 5.3+ executable and verify local runtime readiness."""
    info = diagnose_environment(blender)
    payload = {"blendgate_version": __version__, **info.to_dict()}

    if as_json:
        typer.echo(serialize_json(payload).rstrip())
        raise typer.Exit(code=ExitCode.PASS if (info.found and info.error is None) else ExitCode.BLENDER_ERROR)

    typer.echo(f"BlendGate:       {__version__}")
    typer.echo(f"OS:              {info.os_info}")
    if not info.found:
        typer.secho(f"Blender:         NOT FOUND ({info.error})", fg=typer.colors.RED)
        raise typer.Exit(code=ExitCode.BLENDER_ERROR)
    if info.error:
        typer.secho(f"Blender:         ERROR probing {info.executable}: {info.error}", fg=typer.colors.RED)
        raise typer.Exit(code=ExitCode.BLENDER_ERROR)

    color = typer.colors.GREEN if info.compatibility == "recommended" else typer.colors.YELLOW
    typer.secho(
        f"Blender:         {info.version_string} ({info.executable}) [{info.compatibility}]",
        fg=color,
    )
    gltf_status = info.khronos_gltf_validator or "not installed (built-in native glTF/GLB adapter active)"
    usd_status = info.usdchecker or "not installed (Blender native OpenUSD adapter active)"
    typer.echo(f"glTF-Validator:  {gltf_status}")
    typer.echo(f"OpenUSD Checker: {usd_status}")
    raise typer.Exit(code=ExitCode.PASS)


@app.command()
def scan(
    asset: Annotated[Path, typer.Argument(help="Path to .blend, .glb, .gltf, .fbx, or .usd/.usdc/.usdz asset.")],
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Path to YAML/JSON policy profile or built-in slug (auto-resolved from .blendgate.yaml if omitted).")] = None,
    config: Annotated[Path | None, typer.Option("--config", help="Explicit path to .blendgate.yaml project config.")] = None,
    fmt: Annotated[str, typer.Option("--format", "-f", help="Comma-separated output formats: json,html,sarif.")] = "json",
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output report file or directory.")] = None,
    fail_on: Annotated[str | None, typer.Option("--fail-on", help="Override failure threshold: error|warning.")] = None,
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
    render_thumbs: Annotated[bool, typer.Option("--render-thumbs", help="Render error evidence thumbnails.")] = False,
    lang: Annotated[str | None, typer.Option("--lang", help="HTML report default language: en|zh.")] = None,
    timeout: Annotated[int, typer.Option("--timeout", help="Blender worker timeout in seconds.")] = 120,
    rules_dir: Annotated[list[Path] | None, typer.Option("--rules-dir", help="Directory of custom studio Python rule plugins (repeatable).")] = None,
) -> None:
    """Run a deterministic, read-only quality gate scan on a single 3D asset."""
    if not asset.is_file():
        typer.secho(f"Asset not found: {asset}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    _validate_fail_on(fail_on)

    try:
        proj_cfg = load_project_config(config) if config is not None else discover_project_config(asset)
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"Failed to load project config: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    effective_profile = (
        profile
        if profile is not None
        else (proj_cfg.resolve_profile_for_asset(asset) if proj_cfg is not None else "generic-static-prop")
    )
    effective_fail_on = fail_on or (proj_cfg.fail_on if proj_cfg is not None else None)
    effective_lang = lang or (proj_cfg.lang if proj_cfg is not None else None)
    effective_rules_dirs: list[Path] = list(rules_dir or [])
    if proj_cfg is not None:
        for rd in proj_cfg.rules_dirs:
            if rd not in effective_rules_dirs:
                effective_rules_dirs.append(rd)

    try:
        resolved_policy = load_policy(effective_profile)
    except PolicyError as exc:
        typer.secho(f"Failed to load profile: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    formats = _parse_formats(fmt, {"json", "html", "sarif", "badge"})
    if out is not None and len(formats) > 1 and out.exists() and not out.is_dir():
        typer.secho(
            f"Multi-format output requires a directory path, but '{out}' is an existing file.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    thumb_dir = (out if (out and out.is_dir()) else (out.parent if out else Path.cwd())) / "thumbs" if render_thumbs else None

    try:
        result = scan_asset(
            asset,
            resolved_policy,
            fail_on=effective_fail_on,
            blender_bin=blender,
            timeout_sec=timeout,
            render_thumbs=render_thumbs,
            thumb_out_dir=thumb_dir,
            rules_dirs=effective_rules_dirs or None,
            extra_waivers=proj_cfg.waivers if proj_cfg is not None else None,
        )
    except (ValueError, FileNotFoundError, SyntaxError, PolicyError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    # Write requested formats
    if out is not None:
        multi = len(formats) > 1 or out.is_dir() or out.suffix == ""
        for f_name in formats:
            if multi:
                if out.exists() and not out.is_dir():
                    typer.secho(f"Output path is an existing file, expected directory: {out}", fg=typer.colors.RED, err=True)
                    raise typer.Exit(code=ExitCode.CONFIG_ERROR)
                out.mkdir(parents=True, exist_ok=True)
                ext_out = "svg" if f_name == "badge" else f_name
                target = out / f"{asset.stem}.blendgate.{ext_out}"
            else:
                target = out
            if f_name == "json":
                write_json_report(result, target)
            elif f_name == "html":
                write_html_report(result, target, kind="scan", lang=effective_lang)
            elif f_name == "sarif":
                write_sarif_report(result, target)
            elif f_name == "badge":
                write_badge_svg(result, target)
        s = result.get("summary", {})
        status = result.get("status", "unknown")
        color = typer.colors.GREEN if status == "pass" else typer.colors.RED
        typer.secho(
            f"[{status.upper()}] {asset.name}: score={s.get('quality_score', 0):.0f} ({s.get('quality_grade', 'F')}), "
            f"{s.get('errors', 0)} error(s), {s.get('warnings', 0)} warning(s), "
            f"{s.get('waived', 0)} waived -> {out}",
            fg=color,
        )
    else:
        if "json" in formats:
            typer.echo(serialize_json(result).rstrip())
        else:
            s = result.get("summary", {})
            typer.echo(
                f"[{result.get('status', 'unknown').upper()}] {asset.name}: "
                f"score={s.get('quality_score', 0):.0f} ({s.get('quality_grade', 'F')}), "
                f"{s.get('errors', 0)} error(s), {s.get('warnings', 0)} warning(s), {s.get('waived', 0)} waived"
            )

    raise typer.Exit(code=int(result.get("exit_code", ExitCode.PASS)))


@app.command()
def batch(
    directory: Annotated[Path, typer.Argument(help="Directory of 3D assets to audit.")],
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Path to YAML/JSON policy profile or built-in slug (uses .blendgate.yaml path_profiles when omitted).")] = None,
    config: Annotated[Path | None, typer.Option("--config", help="Explicit path to .blendgate.yaml project config.")] = None,
    report_dir: Annotated[Path | None, typer.Option("--report-dir", "-r", help="Directory for HTML/JSON/SARIF delivery reports.")] = None,
    incremental: Annotated[bool, typer.Option("--incremental", help="Use SQLite WAL incremental cache for unchanged assets.")] = False,
    strict_hash: Annotated[bool, typer.Option("--strict-hash", help="Always verify full SHA-256 on incremental cache hits (slower on large NAS files).")] = False,
    changed_since: Annotated[str | None, typer.Option("--changed-since", help="Only audit 3D assets added/modified since Git ref (e.g. origin/main, HEAD~1).")] = None,
    staged: Annotated[bool, typer.Option("--staged", help="Only audit Git-staged 3D assets (ideal for pre-commit hooks).")] = False,
    isolated: Annotated[bool, typer.Option("--isolated", help="Force cold 1-process-per-file Blender isolation instead of warm worker pool.")] = False,
    fail_fast: Annotated[bool, typer.Option("--fail-fast", help="Stop batch on first failing or corrupt asset.")] = False,
    fail_on: Annotated[str | None, typer.Option("--fail-on", help="Override failure threshold: error|warning.")] = None,
    render_thumbs: Annotated[bool, typer.Option("--render-thumbs", help="Render error evidence thumbnails.")] = False,
    fmt: Annotated[str, typer.Option("--format", "-f", help="Comma-separated output formats: json,html,sarif.")] = "json,html",
    lang: Annotated[str | None, typer.Option("--lang", help="HTML report default language: en|zh.")] = None,
    workers: Annotated[int, typer.Option("--workers", "-w", help="Parallel worker count.")] = 1,
    timeout: Annotated[int, typer.Option("--timeout", help="Per-asset timeout in seconds.")] = 120,
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
    rules_dir: Annotated[list[Path] | None, typer.Option("--rules-dir", help="Directory of custom studio Python rule plugins (repeatable).")] = None,
) -> None:
    """Batch-audit an asset directory (or Git diff) and generate a shareable HTML acceptance report."""
    if not directory.is_dir():
        typer.secho(f"Directory not found: {directory}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    _validate_fail_on(fail_on)
    if staged and changed_since:
        typer.secho("Cannot combine --staged and --changed-since.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    formats = tuple(_parse_formats(fmt, {"json", "html", "sarif", "badge"}))

    try:
        proj_cfg = load_project_config(config) if config is not None else discover_project_config(directory)
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"Failed to load project config: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    effective_report_dir = report_dir or (proj_cfg.report_dir if proj_cfg is not None else None) or Path("./blendgate-report")
    effective_fail_on = fail_on or (proj_cfg.fail_on if proj_cfg is not None else None)
    effective_lang = lang or (proj_cfg.lang if proj_cfg is not None else None)

    resolved_profile_arg: str | Path | None = profile
    if resolved_profile_arg is not None:
        try:
            load_policy(resolved_profile_arg)
        except PolicyError as exc:
            typer.secho(f"Failed to load profile: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    try:
        report = run_batch(
            directory,
            resolved_profile_arg,
            report_dir=effective_report_dir,
            incremental=incremental,
            strict_hash=strict_hash,
            fail_fast=fail_fast,
            fail_on=effective_fail_on,
            render_thumbs=render_thumbs,
            blender_bin=blender,
            workers=workers,
            timeout_sec=timeout,
            formats=formats,
            lang=effective_lang,
            rules_dirs=rules_dir,
            isolate_per_file=isolated,
            project_config=proj_cfg,
            use_path_profiles=profile is None,
            changed_since=changed_since,
            staged=staged,
        )
    except (PolicyError, RuntimeError, ValueError, FileNotFoundError, SyntaxError) as exc:
        typer.secho(f"Batch error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    s = report["summary"]
    status = report["status"]
    color = typer.colors.GREEN if status == "pass" else typer.colors.RED
    typer.secho(
        f"[{status.upper()}] Audited {s['total_assets']} asset(s) "
        f"(pass={s['passed_assets']}, fail={s['failed_assets']}, error={s['error_assets']}, "
        f"cached={s['cached_assets']}, waived={s.get('total_waived', 0)}, "
        f"avg_score={s.get('average_quality_score', 100.0):.1f}, pass_rate={s['pass_rate_pct']}%) -> {effective_report_dir}",
        fg=color,
    )
    raise typer.Exit(code=int(report["exit_code"]))


@app.command()
def compare(
    asset: Annotated[Path, typer.Argument(help="Revised asset file (v2) to compare.")],
    against: Annotated[Path, typer.Option("--against", "-a", help="Approved baseline JSON file (v1).")],
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Optional policy profile for regression gates.")] = None,
    map_file: Annotated[Path | None, typer.Option("--map", help="Optional JSON object mapping baseline object names to candidate names.")] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output diff report path (JSON or HTML).")] = None,
    fmt: Annotated[str, typer.Option("--format", "-f", help="Output format: json,html.")] = "json",
    lang: Annotated[str | None, typer.Option("--lang", help="HTML report default language: en|zh.")] = None,
    render_thumbs: Annotated[bool | None, typer.Option("--render-thumbs/--no-render-thumbs", help="Render candidate thumbnails for visual diff (defaults to auto when baseline includes thumbnails).")] = None,
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
    timeout: Annotated[int, typer.Option("--timeout", help="Blender timeout in seconds.")] = 120,
) -> None:
    """Compare a revised asset (v2) against an approved baseline (v1) for structural regressions."""
    if not asset.is_file() or not against.is_file():
        typer.secho("Both asset file and baseline JSON must exist.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    formats = _parse_formats(fmt, {"json", "html", "badge"})
    if out is not None and len(formats) > 1 and out.exists() and not out.is_dir():
        typer.secho(
            f"Multi-format output requires a directory path, but '{out}' is an existing file.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    try:
        diff = compare_against_baseline(
            asset,
            against,
            profile=profile,
            explicit_map_path=map_file,
            blender_bin=blender,
            render_thumbs=render_thumbs,
            timeout_sec=timeout,
        )
    except (PolicyError, ValueError, FileNotFoundError) as exc:
        typer.secho(f"Comparison config error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    if out is not None:
        multi = len(formats) > 1 or out.is_dir()
        for f_name in formats:
            if multi:
                out.mkdir(parents=True, exist_ok=True)
            ext_out = "svg" if f_name == "badge" else f_name
            target = (out / f"{asset.stem}.diff.{ext_out}") if multi else out
            if f_name == "html":
                write_html_report(diff, target, kind="regression", lang=lang)
            elif f_name == "badge":
                write_badge_svg(diff, target)
            else:
                write_json_report(diff, target)
        color = typer.colors.GREEN if diff["status"] == "pass" else typer.colors.RED
        typer.secho(
            f"[{diff['status'].upper()}] {asset.name} vs {against.name}: "
            f"{len(diff.get('regressions', []))} regression(s) -> {out}",
            fg=color,
        )
    else:
        typer.echo(serialize_json(diff).rstrip())

    raise typer.Exit(code=int(diff.get("exit_code", ExitCode.PASS)))


# --- profile subcommands ---


@profile_app.command("list")
def profile_list() -> None:
    """List bundled built-in BlendGate policy profiles."""
    profiles = list_builtin_profiles()
    for p in profiles:
        typer.echo(f"{p['id']:<24} [{p['target_engine']:<8}] {p['name']} ({p['path']})")
    raise typer.Exit(code=ExitCode.PASS)


@profile_app.command("validate")
def profile_validate(
    profile: Annotated[str, typer.Argument(help="Path to YAML/JSON policy profile or built-in slug.")],
) -> None:
    """Validate a policy profile against the BlendGate schema and semantic checks."""
    try:
        resolved = load_policy(profile, validate=True)
    except PolicyError as exc:
        typer.secho(f"Invalid profile: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    typer.secho(
        f"Valid profile: {resolved.policy_id} (sha256={resolved.policy_hash[:12]})",
        fg=typer.colors.GREEN,
    )
    raise typer.Exit(code=ExitCode.PASS)


@profile_app.command("explain")
def profile_explain(
    profile: Annotated[str, typer.Argument(help="Path to YAML/JSON policy profile or built-in slug.")],
    fmt: Annotated[str, typer.Option("--format", "-f", help="Output format: yaml|json.")] = "yaml",
) -> None:
    """Print the resolved effective rules after single-level `extends` inheritance."""
    try:
        resolved = load_policy(profile, validate=True)
    except PolicyError as exc:
        typer.secho(f"Failed to resolve profile: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    output_doc = {
        "policy_id": resolved.policy_id,
        "policy_hash": resolved.policy_hash,
        "source_path": resolved.source_path,
        "parent_path": resolved.parent_path,
        "included_paths": list(resolved.included_paths),
        "resolved": resolved.data,
    }
    fmt_norm = fmt.strip().lower()
    if fmt_norm not in {"yaml", "json"}:
        typer.secho(f"Unsupported format: {fmt!r}. Choose 'yaml' or 'json'.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)
    if fmt_norm == "json":
        typer.echo(serialize_json(output_doc).rstrip())
    else:
        typer.echo(f"# policy_id: {resolved.policy_id}")
        typer.echo(f"# policy_hash: {resolved.policy_hash}")
        if resolved.parent_path:
            typer.echo(f"# inherited_from: {resolved.parent_path}")
        if resolved.included_paths:
            typer.echo(f"# included_packs: {', '.join(resolved.included_paths)}")
        typer.echo(yaml.safe_dump(resolved.data, sort_keys=False, allow_unicode=True).rstrip())
    raise typer.Exit(code=ExitCode.PASS)


# --- rules subcommands ---


@rules_app.command("list")
def rules_list(
    rules_dir: Annotated[list[Path] | None, typer.Option("--rules-dir", help="Additional directory of custom studio rule plugins (repeatable).")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="Emit machine-readable JSON rule catalog.")] = False,
) -> None:
    """List all registered built-in and custom studio validation rules."""
    try:
        registry = build_rule_registry(rules_dirs=rules_dir, load_entry_points=True)
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"Failed to load rules: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
    specs = registry.list_specs()
    rows = [
        {
            "rule_id": s.rule_id,
            "scope": s.scope,
            "formats": list(s.formats),
            "object_types": list(s.object_types),
            "default_enabled": s.default_enabled,
            "default_severity": s.default_severity,
            "version": s.version,
            "plugin_source": s.plugin_source,
        }
        for s in specs
    ]
    if as_json:
        typer.echo(serialize_json({"total_rules": len(rows), "rules": rows}).rstrip())
        raise typer.Exit(code=ExitCode.PASS)

    for r in rows:
        fmts = ",".join(r["formats"])
        src = Path(r["plugin_source"]).name if r["plugin_source"] != "builtin" else "builtin"
        typer.echo(
            f"{r['rule_id']:<34} [{r['scope']:<6}] [{r['default_severity']:<7}] "
            f"default={'on ' if r['default_enabled'] else 'off'} formats=({fmts}) source={src}"
        )
    raise typer.Exit(code=ExitCode.PASS)


# --- baseline subcommands ---


@baseline_app.command("create")
def baseline_create(
    asset: Annotated[Path, typer.Argument(help="Approved asset file to snapshot.")],
    output: Annotated[Path, typer.Option("--output", "-o", help="Output baseline JSON path.")],
    profile: Annotated[str, typer.Option("--profile", "-p", help="Policy profile used for baseline metrics.")] = "generic-static-prop",
    render_thumbs: Annotated[bool, typer.Option("--render-thumbs", help="Embed reference thumbnails into baseline JSON for visual diff.")] = False,
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
    timeout: Annotated[int, typer.Option("--timeout", help="Blender timeout in seconds.")] = 120,
) -> None:
    """Create a structural baseline JSON snapshot for an approved asset."""
    if not asset.is_file():
        typer.secho(f"Asset not found: {asset}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    try:
        baseline = create_baseline(
            asset,
            profile,
            output,
            blender_bin=blender,
            render_thumbs=render_thumbs,
            timeout_sec=timeout,
        )
    except (PolicyError, ValueError, FileNotFoundError) as exc:
        typer.secho(f"Baseline error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
    except RuntimeError as exc:
        typer.secho(f"Baseline scan failed: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.BLENDER_ERROR) from exc

    t = baseline["totals"]
    typer.secho(
        f"Created baseline for {asset.name} ({t['objects']} objects, {t['triangles']:,} tris) -> {output}",
        fg=typer.colors.GREEN,
    )
    raise typer.Exit(code=ExitCode.PASS)


@baseline_app.command("show")
def baseline_show(
    baseline_file: Annotated[Path, typer.Argument(help="Path to baseline JSON file.")],
) -> None:
    """Print summary metadata of an existing baseline JSON file."""
    try:
        data = load_baseline(baseline_file)
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"Failed to read baseline: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    typer.echo(
        serialize_json(
            {
                "asset_name": data.get("asset_name"),
                "created_at": data.get("created_at"),
                "policy_id": data.get("policy_id"),
                "policy_hash": data.get("policy_hash"),
                "source_sha256": data.get("source_sha256"),
                "totals": data.get("totals"),
                "objects": [
                    {"name": o.get("name"), "bg_uid": o.get("bg_uid"), "triangles": o.get("triangles")}
                    for o in data.get("objects", [])
                ],
            }
        ).rstrip()
    )
    raise typer.Exit(code=ExitCode.PASS)


# --- repair subcommands ---


@repair_app.command("plan")
def repair_plan(
    asset: Annotated[Path, typer.Argument(help="Asset file to inspect for safe repair proposals.")],
    profile: Annotated[str, typer.Option("--profile", "-p", help="Policy profile path or slug.")] = "generic-static-prop",
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Optional output JSON plan path.")] = None,
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
) -> None:
    """Preview low-risk (R2) repair proposals without modifying the source file (dry-run)."""
    if not asset.is_file():
        typer.secho(f"Asset not found: {asset}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    try:
        plan = build_repair_plan(asset, profile, blender_bin=blender)
    except (PolicyError, ValueError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    if out is not None:
        write_json_report(plan, out)
        typer.echo(
            f"Repair plan written to {out}: {plan['auto_fixable_count']} R2 auto-fixable, "
            f"{plan['manual_count']} manual-only (source file untouched)."
        )
    else:
        typer.echo(serialize_json(plan).rstrip())
    raise typer.Exit(code=ExitCode.BLENDER_ERROR if plan.get("error") else ExitCode.PASS)


@repair_app.command("apply")
def repair_apply(
    asset: Annotated[Path, typer.Argument(help="Source .blend file to repair after creating a backup.")],
    profile: Annotated[str, typer.Option("--profile", "-p", help="Policy profile path or slug.")] = "generic-static-prop",
    yes: Annotated[bool, typer.Option("--yes", help="Explicitly approve applying supported R2 repairs.")] = False,
    backup_dir: Annotated[Path | None, typer.Option("--backup-dir", help="Backup destination directory.")] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Optional JSON output report path.")] = None,
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
) -> None:
    """Apply explicitly approved low-risk (R2) repairs with mandatory backup and post-repair re-scan."""
    if not yes:
        typer.secho(
            "Refusing to mutate without explicit --yes approval. Run `blendgate repair plan` first.",
            fg=typer.colors.YELLOW,
            err=True,
        )
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    try:
        res = apply_with_rescan(
            asset,
            profile,
            approved=True,
            backup_dir=backup_dir,
            blender_bin=blender,
        )
    except (PolicyError, ValueError, FileNotFoundError, PermissionError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
    except RuntimeError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.BLENDER_ERROR) from exc

    if out is not None:
        write_json_report(res, out)
    else:
        typer.echo(serialize_json(res).rstrip())

    exit_code = int(res.get("exit_code", ExitCode.PASS if res.get("status") in {"pass", "no_op"} else ExitCode.FAIL))
    raise typer.Exit(code=exit_code)


# --- bridge subcommands ---


@bridge_app.command("unreal")
def bridge_unreal(
    uproject: Annotated[Path | None, typer.Option("--uproject", help="Path to .uproject file (for live UnrealEditor-Cmd run).")] = None,
    unreal_cmd: Annotated[Path | None, typer.Option("--unreal-cmd", help="Path to UnrealEditor-Cmd executable.")] = None,
    log_file: Annotated[Path | None, typer.Option("--log-file", help="Ingest an existing Unreal DataValidation log file.")] = None,
    merge_report: Annotated[Path | None, typer.Option("--merge-report", help="Existing BlendGate JSON report to merge Unreal findings into.")] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output merged JSON report path.")] = None,
    html_out: Annotated[Path | None, typer.Option("--html-out", help="Optional merged HTML report path.")] = None,
) -> None:
    """Run or ingest Unreal Engine DataValidation and merge results into a BlendGate report."""
    if log_file is not None:
        if not log_file.is_file():
            typer.secho(f"Log file not found: {log_file}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR)
        findings = parse_unreal_validation_log(log_file.read_text(encoding="utf-8", errors="replace"), source_label=log_file.name)
        ue_report = {
            "schema_version": 1,
            "adapter": "unreal_bridge",
            "asset_path": str(log_file.resolve()),
            "status": "fail" if any(f["severity"] == "error" for f in findings) else "pass",
            "exit_code": int(ExitCode.FAIL if any(f["severity"] == "error" for f in findings) else ExitCode.PASS),
            "findings": findings,
        }
    elif uproject is not None and unreal_cmd is not None:
        try:
            ue_report = run_unreal_data_validation(uproject, unreal_editor_cmd=unreal_cmd)
            findings = ue_report["findings"]
        except Exception as exc:  # noqa: BLE001
            typer.secho(f"Unreal DataValidation failed: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.BLENDER_ERROR) from exc
    else:
        typer.secho("Provide either --log-file or both --uproject and --unreal-cmd.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    final_report = ue_report
    if merge_report is not None:
        if not merge_report.is_file():
            typer.secho(f"Report to merge not found: {merge_report}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR)
        try:
            base_data = json.loads(merge_report.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            typer.secho(f"Failed to parse report JSON '{merge_report}': {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
        if not isinstance(base_data, dict):
            typer.secho(f"Report JSON '{merge_report}' must be a JSON object.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR)
        final_report = merge_unreal_into_report(
            base_data,
            findings,
            unreal_source=str(uproject or log_file or "UnrealDataValidation"),
        )

    if out is not None:
        write_json_report(final_report, out)
    else:
        typer.echo(serialize_json(final_report).rstrip())

    if html_out is not None:
        write_html_report(final_report, html_out)

    raise typer.Exit(code=int(final_report.get("exit_code", ExitCode.PASS)))


# --- watch command ---


@app.command()
def watch(
    directory: Annotated[Path, typer.Argument(help="Local or NAS asset drop directory to monitor.")],
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Policy profile path or slug (auto-discovers .blendgate.yaml if omitted).")] = None,
    report_dir: Annotated[Path, typer.Option("--report-dir", "-r", help="Directory for updated HTML/JSON reports.")] = Path("./blendgate-report"),
    interval: Annotated[float, typer.Option("--interval", help="Polling interval in seconds.")] = 3.0,
    render_thumbs: Annotated[bool, typer.Option("--render-thumbs", help="Render error evidence thumbnails.")] = False,
    fail_on: Annotated[str | None, typer.Option("--fail-on", help="Override failure threshold: error|warning.")] = None,
    workers: Annotated[int, typer.Option("--workers", "-w", help="Parallel worker count.")] = 1,
    max_cycles: Annotated[int | None, typer.Option("--max-cycles", help="Stop after N poll cycles (useful for scripts).")] = None,
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
    rules_dir: Annotated[list[Path] | None, typer.Option("--rules-dir", help="Directory of custom studio Python rule plugins (repeatable).")] = None,
    isolated: Annotated[bool, typer.Option("--isolated", help="Force cold 1-process-per-file Blender isolation.")] = False,
    strict_hash: Annotated[bool, typer.Option("--strict-hash", help="Always verify SHA-256 on cache lookup.")] = False,
) -> None:
    """Watch a local/NAS folder and run automatic incremental BlendGate batch audits on changes."""
    if not directory.is_dir():
        typer.secho(f"Directory not found: {directory}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)
    _validate_fail_on(fail_on)
    try:
        proj_cfg = discover_project_config(directory)
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"Failed to load project config: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    eff_fail_on = fail_on or (proj_cfg.fail_on if proj_cfg else None)
    eff_rules: list[Path] = list(rules_dir or [])
    if proj_cfg is not None:
        for rd in proj_cfg.rules_dirs:
            if rd not in eff_rules:
                eff_rules.append(rd)

    def _log_audit(rep: dict) -> None:
        s = rep["summary"]
        typer.echo(
            f"[watch] {rep['status'].upper()} — {s['total_assets']} assets "
            f"(pass={s['passed_assets']}, fail={s['failed_assets']}, cached={s['cached_assets']}) -> {report_dir}"
        )

    try:
        watch_directory(
            directory,
            profile,
            report_dir=report_dir,
            interval_sec=interval,
            render_thumbs=render_thumbs,
            fail_on=eff_fail_on,
            blender_bin=blender,
            workers=workers,
            max_cycles=max_cycles,
            on_audit=_log_audit,
            rules_dirs=eff_rules,
            isolate_per_file=isolated,
            strict_hash=strict_hash,
            project_config=proj_cfg,
            use_path_profiles=profile is None,
        )
    except KeyboardInterrupt:
        typer.echo("Watch stopped.")
    except (PolicyError, ValueError, FileNotFoundError, SyntaxError, RuntimeError) as exc:
        typer.secho(f"Watch error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
    raise typer.Exit(code=ExitCode.PASS)


# --- notify command ---


@app.command()
def notify(
    report_file: Annotated[Path, typer.Argument(help="Path to BlendGate JSON scan, batch, or diff report.")],
    pr_comment: Annotated[bool, typer.Option("--pr-comment", help="Output GitHub PR / GitLab MR Markdown summary.")] = False,
    provider: Annotated[str | None, typer.Option("--provider", help="Webhook provider: slack|discord|feishu|wecom.")] = None,
    webhook_url: Annotated[str | None, typer.Option("--webhook-url", help="Target webhook URL (omit or use --dry-run to preview JSON).")] = None,
    report_url: Annotated[str, typer.Option("--report-url", help="Optional clickable URL to hosted HTML acceptance report.")] = "",
    lang: Annotated[str, typer.Option("--lang", help="Notification language: en|zh.")] = "en",
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Print formatted webhook JSON payload without sending HTTP request.")] = False,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Optional file path to write Markdown or JSON output.")] = None,
) -> None:
    """Format a BlendGate report as a PR/MR comment or push to Slack / Discord / Feishu / WeCom."""
    if not report_file.is_file():
        typer.secho(f"Report file not found: {report_file}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    try:
        report_data = json.loads(report_file.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"Failed to parse JSON report: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
    if not isinstance(report_data, dict):
        typer.secho(f"Report JSON '{report_file}' must be a JSON object.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    if pr_comment or provider is None:
        md = format_pr_comment_markdown(report_data, report_url=report_url, lang=lang)
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(md, encoding="utf-8")
        else:
            typer.echo(md.rstrip())
        raise typer.Exit(code=ExitCode.PASS)

    try:
        payload = build_webhook_payload(report_data, provider, report_url=report_url, lang=lang)
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    if dry_run or not webhook_url:
        encoded = serialize_json(payload)
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(encoded, encoding="utf-8")
        else:
            typer.echo(encoded.rstrip())
        raise typer.Exit(code=ExitCode.PASS)

    try:
        resp = send_webhook_notification(
            report_data,
            provider=provider,
            webhook_url=webhook_url,
            report_url=report_url,
            lang=lang,
        )
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"Webhook delivery failed: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.BLENDER_ERROR) from exc

    typer.secho(f"Notification sent to {provider} (HTTP {resp['status_code']}).", fg=typer.colors.GREEN)
    raise typer.Exit(code=ExitCode.PASS)


# --- init & hook commands ---


@app.command()
def init(
    directory: Annotated[Path, typer.Argument(help="Repository or project directory to initialize.")] = Path("."),
    preset: Annotated[str, typer.Option("--preset", help="Starter preset: unreal|nanite|unity|godot|ai-3d|web-spatial|visionos.")] = "unreal",
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing .blendgate.yaml file.")] = False,
    install_hook: Annotated[bool, typer.Option("--install-hook", help="Also install a Git pre-commit hook.")] = False,
) -> None:
    """Create a starter `.blendgate.yaml` project configuration with per-folder routing & waiver templates."""
    target_dir = directory.expanduser().resolve()
    if target_dir.exists() and not target_dir.is_dir():
        typer.secho(f"Target path is not a directory: {target_dir}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)
    target_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = target_dir / ".blendgate.yaml"
    if cfg_file.exists() and not force:
        typer.secho(f"Config already exists: {cfg_file} (pass --force to overwrite).", fg=typer.colors.YELLOW, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    try:
        cfg_text = render_starter_config(preset)
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
    cfg_file.write_text(cfg_text, encoding="utf-8")
    typer.secho(f"Created BlendGate project config -> {cfg_file}", fg=typer.colors.GREEN)
    if install_hook:
        try:
            hook_path = install_git_pre_commit_hook(target_dir, force=force)
            typer.secho(f"Installed Git pre-commit hook -> {hook_path}", fg=typer.colors.GREEN)
        except Exception as exc:  # noqa: BLE001
            typer.secho(f"Could not install Git hook: {exc}", fg=typer.colors.YELLOW, err=True)
    raise typer.Exit(code=ExitCode.PASS)


@hook_app.command("install")
def hook_install(
    repo_dir: Annotated[Path, typer.Argument(help="Git repository directory.")] = Path("."),
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Optional explicit profile override (uses .blendgate.yaml if omitted).")] = None,
    fail_on: Annotated[str | None, typer.Option("--fail-on", help="Optional failure threshold: error|warning.")] = None,
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing non-BlendGate pre-commit hook.")] = False,
) -> None:
    """Install a Git pre-commit hook that audits only staged 3D assets via BlendGate."""
    _validate_fail_on(fail_on)
    try:
        hook_path = install_git_pre_commit_hook(repo_dir, profile=profile, fail_on=fail_on, force=force)
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"Failed to install pre-commit hook: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    typer.secho(f"Installed BlendGate Git pre-commit hook -> {hook_path}", fg=typer.colors.GREEN)
    raise typer.Exit(code=ExitCode.PASS)


# --- judge command (opt-in Frontier VLM-as-a-Judge) ---


@app.command()
def judge(
    target: Annotated[Path, typer.Argument(help="Path to a 3D asset (.blend/.fbx/.usd/.glb) or an existing BlendGate JSON report.")],
    profile: Annotated[str | None, typer.Option("--profile", "-p", help="Policy profile when judging a 3D asset directly.")] = None,
    provider: Annotated[str, typer.Option("--provider", help="Frontier VLM provider: gemini|openai|anthropic.")] = "gemini",
    model: Annotated[
        str | None,
        typer.Option("--model", help="Explicit VLM model ID (e.g. gemini-4-neon, gemini-4-carbon, gemini-3.8-flash, gpt-6.2-sol, gpt-6.2-astra, qwen3-vl, claude-sonnet-5-5, claude-fable-5-2)."),
    ] = None,
    reasoning_effort: Annotated[
        str,
        typer.Option("--reasoning-effort", help="Reasoning / adaptive thinking effort: low|medium|high."),
    ] = "medium",
    base_url: Annotated[str | None, typer.Option("--base-url", help="Custom REST base URL (e.g. OpenRouter, Ollama http://localhost:11434/v1, vLLM).")] = None,
    api_key: Annotated[str | None, typer.Option("--api-key", help="API key (defaults to GEMINI_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY).")] = None,
    prompt: Annotated[str, typer.Option("--prompt", help="Optional target asset design brief or generation prompt to verify semantic alignment.")] = "",
    reference_image: Annotated[Path | None, typer.Option("--reference-image", help="Optional concept art / reference image to compare against.")] = None,
    image: Annotated[list[Path] | None, typer.Option("--image", help="Additional rendered view image(s) for VLM review (repeatable).")] = None,
    min_confidence: Annotated[float, typer.Option("--min-confidence", help="Minimum VLM defect confidence threshold (0.0-1.0).")] = 0.60,
    strict: Annotated[bool, typer.Option("--strict", help="Allow VLM error-level visual defects to block CI exit code (default: advisory warnings).")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Render turntable & print grounded VLM rubric payload without making any API call.")] = False,
    fmt: Annotated[str, typer.Option("--format", "-f", help="Comma-separated output formats when --out is given: json,html.")] = "json",
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Output merged report path or directory.")] = None,
    lang: Annotated[str, typer.Option("--lang", help="VLM critique and HTML report language: en|zh.")] = "en",
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
) -> None:
    """Run opt-in Frontier VLM-as-a-Judge multimodal visual QA over 4-angle turntable renders."""
    if not target.is_file():
        typer.secho(f"Target not found: {target}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    formats = _parse_formats(fmt, {"json", "html", "badge"})
    if out is not None and len(formats) > 1 and out.exists() and not out.is_dir():
        typer.secho(
            f"Multi-format output requires a directory path, but '{out}' is an existing file.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=ExitCode.CONFIG_ERROR)

    if target.suffix.lower() == ".json":
        try:
            scan_rep = json.loads(target.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            typer.secho(f"Failed to read JSON report: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
        if not isinstance(scan_rep, dict):
            typer.secho(f"JSON report '{target}' must be a JSON object.", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR)
    else:
        try:
            proj_cfg = discover_project_config(target)
        except Exception as exc:  # noqa: BLE001
            typer.secho(f"Failed to load project config: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
        eff_prof = profile or (proj_cfg.resolve_profile_for_asset(target) if proj_cfg else "generic-static-prop")
        try:
            pol = load_policy(eff_prof)
        except PolicyError as exc:
            typer.secho(f"Failed to load profile: {exc}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc
        # Enable 4-angle turntable rendering on a shallow copy of policy
        import copy as _copy

        pol_data = _copy.deepcopy(pol.data)
        pol_data.setdefault("report", {})["turntable_4view"] = True
        from blendgate.policy.loader import ResolvedPolicy

        pol_4view = ResolvedPolicy(
            data=pol_data,
            policy_id=pol.policy_id,
            policy_hash=pol.policy_hash,
            source_path=pol.source_path,
            parent_path=pol.parent_path,
            included_paths=pol.included_paths,
        )
        thumb_dir = (out if (out and out.is_dir()) else (out.parent if out else Path.cwd())) / "thumbs"
        scan_rep = scan_asset(
            target,
            pol_4view,
            blender_bin=blender,
            render_thumbs=True,
            always_thumbs=True,
            thumb_out_dir=thumb_dir,
            extra_waivers=proj_cfg.waivers if proj_cfg else None,
        )

    try:
        vlm_res = run_vlm_visual_judge(
            scan_rep,
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=base_url,
            asset_brief=prompt,
            reference_image=reference_image,
            extra_images=image,
            lang=lang,
            reasoning_effort=reasoning_effort,
            min_confidence=min_confidence,
            advisory_only=not strict,
            dry_run=dry_run,
        )
    except Exception as exc:  # noqa: BLE001
        typer.secho(f"VLM visual judge error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    if dry_run:
        encoded = serialize_json(vlm_res)
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(encoded, encoding="utf-8")
        else:
            typer.echo(encoded.rstrip())
        raise typer.Exit(code=ExitCode.PASS)

    merged = merge_vlm_into_report(scan_rep, vlm_res)
    if out is not None:
        multi = len(formats) > 1 or out.is_dir() or out.suffix == ""
        for f_name in formats:
            if multi:
                out.mkdir(parents=True, exist_ok=True)
                ext_out = "svg" if f_name == "badge" else f_name
                dest = out / f"{target.stem}.vlm.{ext_out}"
            else:
                dest = out
            if f_name == "html":
                write_html_report(merged, dest, kind="scan", lang=lang)
            elif f_name == "badge":
                write_badge_svg(merged, dest)
            else:
                write_json_report(merged, dest)
        vr = merged.get("vlm_review") or {}
        typer.secho(
            f"[{merged['status'].upper()}] VLM ({vr.get('provider')}/{vr.get('model')}): "
            f"visual_score={vr.get('overall_score')}/100 ({vr.get('overall_verdict')}) -> {out}",
            fg=typer.colors.GREEN if merged["status"] == "pass" else typer.colors.RED,
        )
    else:
        typer.echo(serialize_json(merged).rstrip())

    raise typer.Exit(code=int(merged.get("exit_code", ExitCode.PASS)))


# --- ui command (Local Studio Workbench) ---


@app.command()
def ui(
    host: Annotated[str, typer.Option("--host", help="Bind host address (default 127.0.0.1).")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="HTTP port (default 8765, or 0 for auto).")] = 8765,
    no_browser: Annotated[bool, typer.Option("--no-browser", help="Do not automatically open the system web browser.")] = False,
    blender: Annotated[Path | None, typer.Option("--blender", help="Explicit path to Blender executable.")] = None,
) -> None:
    """Launch the interactive zero-dependency BlendGate Local Studio Workbench UI."""
    from blendgate.ui.server import serve_workbench

    serve_workbench(
        host=host,
        port=port,
        blender_bin=blender,
        open_browser=not no_browser,
    )


# --- build-site command (Nov 2026 SEO / GEO / AEO static docs generator) ---


@app.command("build-site")
def build_site(
    out: Annotated[Path, typer.Option("--out", "-o", help="Output directory for generated static SEO/GEO/AEO site.")] = Path("./site"),
    base_url: Annotated[str, typer.Option("--base-url", help="Canonical public site URL (used in sitemap.xml, canonical links, and llms.txt).")] = "https://blendgate.dev",
) -> None:
    """Generate the US/global English static docs site with Nov 2026 SEO, GEO, AEO, JSON-LD, and llms.txt."""
    try:
        summary = build_static_site(out, base_url=base_url)
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=ExitCode.CONFIG_ERROR) from exc

    typer.secho(
        f"Built BlendGate static SEO/GEO/AEO site -> {summary['out_dir']} "
        f"({summary['total_pages']} pages: {summary['profile_pages']} profile pages, "
        f"{summary['rule_pages']} rule pages + robots.txt, llms.txt, llms-full.txt, sitemap.xml)",
        fg=typer.colors.GREEN,
    )
    raise typer.Exit(code=ExitCode.PASS)


# --- mcp subcommand ---


@mcp_app.command("serve")
def mcp_serve() -> None:
    """Start the strict read-only BlendGate MCP stdio server (JSON-RPC 2.0)."""
    from blendgate.mcp.server import serve_stdio

    serve_stdio()


if __name__ == "__main__":
    app()

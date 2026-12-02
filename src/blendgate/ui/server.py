"""Zero-dependency local HTTP server & in-process WSGI-like router for BlendGate Studio Workbench (`blendgate ui`).

Architecture:
- `WorkbenchApp` encapsulates all REST routes, HTML serving, file staging, and export generation
  with zero socket dependency (fast deterministic in-process testing in any CI sandbox).
- `ThreadingHTTPServer` binds `WorkbenchApp` to `127.0.0.1:<port>` for interactive browser use,
  backed by BlendGate's shared persistent Warm Blender Worker Pool for ~45ms live scans.
"""

from __future__ import annotations

import atexit
import base64
import binascii
import copy
import json
import math
import os
import re
import shutil
import tempfile
import threading
import urllib.parse
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml

from blendgate import __version__
from blendgate.adapters import DEFAULT_REGISTRY
from blendgate.bridges import (
    format_pr_comment_markdown,
    merge_vlm_into_report,
    run_vlm_visual_judge,
)
from blendgate.core.batch import run_batch
from blendgate.core.project import discover_project_config, render_starter_config
from blendgate.core.samples import materialize_demo_asset
from blendgate.core.scanner import scan_asset
from blendgate.core.worker_pool import get_shared_worker_pool, shutdown_shared_worker_pools
from blendgate.discovery import diagnose_environment, discover_blender
from blendgate.engine import build_rule_registry
from blendgate.policy import PolicyError, ResolvedPolicy, list_builtin_profiles, load_policy
from blendgate.policy.loader import PROFILES_DIR
from blendgate.regression import compare_against_baseline, create_baseline
from blendgate.repairs import apply_with_rescan, build_repair_plan
from blendgate.reports import (
    render_badge_svg,
    render_batch_html,
    render_regression_html,
    render_scan_html,
    serialize_json,
)
from blendgate.reports.sarif_report import build_sarif_log
from blendgate.ui.frontend import render_workbench_html

MAX_UPLOAD_BYTES = 256 * 1024 * 1024  # 256 MB local upload guard
MAX_CACHED_ARTIFACTS = 64
MAX_FILENAME_LEN = 120
_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_ASCII_FALLBACK_RE = re.compile(r"[^A-Za-z0-9._\-]+")
_ALLOWED_ASSET_EXTS = {e.lower() for e in DEFAULT_REGISTRY.supported_extensions}
_ALLOWED_COMPARE_EXTS = _ALLOWED_ASSET_EXTS | {".json"}
_ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}


def _sanitize_filename(name: str) -> str:
    """Sanitize a filename while preserving Unicode/CJK characters and file extension."""
    raw = str(name or "asset").replace("\\", "/").split("/")[-1]
    cleaned = _UNSAFE_FILENAME_RE.sub("_", raw).strip()
    # Prevent Windows reserved leading/trailing dots/spaces while keeping extension intact
    if cleaned.startswith(".") and cleaned.count(".") == 1 and len(cleaned) > 1:
        cleaned = f"asset{cleaned}"
    cleaned = cleaned.strip(" .")
    if not cleaned:
        return "asset"
    p = Path(cleaned)
    stem, suffix = p.stem.strip(" ."), p.suffix.strip(" ")
    if not stem:
        stem = "asset"
    if len(stem) + len(suffix) > MAX_FILENAME_LEN:
        keep_stem = max(1, MAX_FILENAME_LEN - len(suffix))
        stem = stem[:keep_stem]
    return f"{stem}{suffix}"


def _content_disposition_header(filename: str) -> str:
    safe_utf8 = _sanitize_filename(filename)
    ascii_fallback = _ASCII_FALLBACK_RE.sub("_", safe_utf8).strip("._") or "download"
    if Path(safe_utf8).suffix and not ascii_fallback.endswith(Path(safe_utf8).suffix):
        ascii_fallback = f"asset{Path(safe_utf8).suffix}"
    encoded_utf8 = urllib.parse.quote(safe_utf8, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded_utf8}"


def _decode_base64_file(b64_data: Any) -> bytes:
    if not isinstance(b64_data, str) or not b64_data.strip():
        raise ValueError("Uploaded file content must be a non-empty base64 string.")
    s = b64_data.strip()
    if "," in s and s.startswith("data:"):
        s = s.split(",", 1)[1]
    compact = re.sub(r"\s+", "", s)
    if not compact:
        return b""
    try:
        return base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"Invalid base64 upload payload: {exc}") from exc


def _validate_extension(filename: str, allowed_exts: set[str] | None) -> None:
    if allowed_exts is None:
        return
    ext = Path(filename).suffix.lower()
    if ext not in allowed_exts:
        allowed_str = ", ".join(sorted(allowed_exts))
        raise ValueError(f"Unsupported upload extension '{ext or '(none)'}'. Allowed: {allowed_str}")


def _validate_fail_on(raw: Any) -> str | None:
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str) or raw.strip() not in {"error", "warning"}:
        raise ValueError(f"Invalid fail_on value {raw!r}; expected 'error' or 'warning'.")
    return raw.strip()


def _parse_int_field(raw: Any, default: int, *, min_val: int, max_val: int, field_name: str) -> int:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise ValueError(f"Invalid integer value for '{field_name}'.")
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer value for '{field_name}'.") from exc
    return max(min_val, min(max_val, val))


def _parse_float_field(raw: Any, default: float, *, min_val: float, max_val: float, field_name: str) -> float:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise ValueError(f"Invalid numeric value for '{field_name}'.")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid numeric value for '{field_name}'.") from exc
    if not math.isfinite(val):
        raise ValueError(f"'{field_name}' must be a finite number.")
    return max(min_val, min(max_val, val))


class WorkbenchState:
    """Thread-safe session state holding staged uploads, latest reports, and export artifacts."""

    def __init__(self, *, blender_bin: Path | None = None, workspace_dir: Path | None = None) -> None:
        self.blender_bin = blender_bin
        self.workspace_dir = (workspace_dir or Path.cwd()).resolve()
        self.session_dir = Path(tempfile.mkdtemp(prefix="blendgate_ui_"))
        self.uploads_dir = self.session_dir / "uploads"
        self.exports_dir = self.session_dir / "exports"
        self.thumbs_dir = self.session_dir / "thumbs"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self.artifacts: dict[str, Path] = {}
        self.reports: dict[str, tuple[str, dict[str, Any]]] = {}  # report_id -> (kind, data)
        self.last_scan_id: str | None = None
        self._demo_cache: dict[str, tuple[str, bytes, str, str]] = {}
        atexit.register(self.cleanup)

    def _evict_artifacts_locked(self) -> None:
        while len(self.artifacts) > MAX_CACHED_ARTIFACTS:
            oldest_id = next(iter(self.artifacts))
            old_path = self.artifacts.pop(oldest_id, None)
            if old_path is not None:
                try:
                    resolved_old = old_path.resolve()
                    if resolved_old.is_relative_to(self.session_dir.resolve()) and resolved_old.is_file():
                        resolved_old.unlink(missing_ok=True)
                except OSError:
                    pass

    def stage_upload(
        self,
        filename: str,
        raw_bytes: bytes,
        *,
        subdir: str = "",
        allowed_exts: set[str] | None = None,
    ) -> tuple[str, Path]:
        safe = _sanitize_filename(filename)
        _validate_extension(safe, allowed_exts)
        upload_id = uuid.uuid4().hex[:12]
        folder = (self.uploads_dir / subdir) if subdir else (self.uploads_dir / upload_id)
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / safe
        dest.write_bytes(raw_bytes)
        with self._lock:
            self.artifacts[upload_id] = dest
            self._evict_artifacts_locked()
        return (upload_id, dest)

    def register_report(self, kind: str, data: dict[str, Any]) -> str:
        rep_id = uuid.uuid4().hex[:12]
        with self._lock:
            self.reports[rep_id] = (kind, data)
            if kind == "scan":
                self.last_scan_id = rep_id
            if len(self.reports) > 32:
                oldest = next(iter(self.reports))
                self.reports.pop(oldest, None)
        return rep_id

    def get_report(self, rep_id: str) -> tuple[str, dict[str, Any]] | None:
        with self._lock:
            return self.reports.get(rep_id)

    def register_artifact(self, path: Path) -> str:
        art_id = uuid.uuid4().hex[:12]
        with self._lock:
            self.artifacts[art_id] = path.resolve()
            self._evict_artifacts_locked()
        return art_id

    def get_artifact(self, art_id: str) -> Path | None:
        with self._lock:
            return self.artifacts.get(art_id)

    def new_thumb_dir(self) -> Path:
        td = self.thumbs_dir / uuid.uuid4().hex[:10]
        td.mkdir(parents=True, exist_ok=True)
        return td

    def validate_rules_dir(self, raw_dir: str) -> Path:
        p = Path(raw_dir).expanduser().resolve()
        if p.is_relative_to(self.session_dir.resolve()):
            raise ValueError("Custom rules_dir cannot reference uploaded temporary session files.")
        if not p.is_dir():
            raise FileNotFoundError(f"Custom rules directory not found: {p}")
        return p

    def get_warm_pool(self, path: Path | None = None) -> Any | None:
        if path is not None and path.suffix.lower() not in {".blend", ".fbx", ".usd", ".usda", ".usdc", ".usdz"}:
            return None
        resolved_blender = discover_blender(self.blender_bin)
        if resolved_blender is None:
            return None
        return get_shared_worker_pool(resolved_blender)

    def cleanup(self) -> None:
        shutil.rmtree(self.session_dir, ignore_errors=True)


class WorkbenchApp:
    """Socket-free request dispatcher backing both HTTP serving and direct in-process tests."""

    def __init__(self, state: WorkbenchState) -> None:
        self.state = state

    @staticmethod
    def _json_resp(obj: Any, status: int = HTTPStatus.OK) -> tuple[int, str, dict[str, str], bytes]:
        return (int(status), "application/json; charset=utf-8", {}, serialize_json(obj).encode("utf-8"))

    @staticmethod
    def _err_resp(msg: str, status: int = HTTPStatus.BAD_REQUEST) -> tuple[int, str, dict[str, str], bytes]:
        return WorkbenchApp._json_resp({"ok": False, "error": msg}, status=status)

    def _resolve_input_asset(
        self,
        payload: dict[str, Any],
        *,
        path_key: str = "asset_path",
        name_key: str = "filename",
        b64_key: str = "file_b64",
        id_key: str = "upload_id",
        allowed_exts: set[str] | None = None,
    ) -> tuple[Path, str | None]:
        if payload.get(id_key):
            art = self.state.get_artifact(str(payload[id_key]))
            if art is None or not art.is_file():
                raise FileNotFoundError("Uploaded asset session reference expired or not found.")
            _validate_extension(art.name, allowed_exts)
            return (art, str(payload[id_key]))
        if payload.get(b64_key) is not None and payload.get(b64_key) != "":
            fname = str(payload.get(name_key) or "upload.glb")
            _validate_extension(_sanitize_filename(fname), allowed_exts)
            raw = _decode_base64_file(payload[b64_key])
            uid, staged = self.state.stage_upload(fname, raw, allowed_exts=allowed_exts)
            return (staged, uid)
        raw_path = str(payload.get(path_key) or "").strip()
        if not raw_path:
            raise ValueError("Provide a file via drag-and-drop / upload or enter a local file path.")
        p = Path(raw_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"File not found: {p}")
        return (p, None)

    def handle_request(
        self,
        method: str,
        raw_path: str,
        body_bytes: bytes = b"",
    ) -> tuple[int, str, dict[str, str], bytes]:
        """Dispatch a GET or POST request and return `(status_code, content_type, extra_headers, body_bytes)`."""
        parsed = urllib.parse.urlparse(raw_path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if method.upper() == "GET":
            return self._handle_get(path, qs)
        if method.upper() == "POST":
            return self._handle_post(path, body_bytes)
        return self._err_resp(f"Method not allowed: {method}", status=HTTPStatus.METHOD_NOT_ALLOWED)

    def _handle_get(self, path: str, qs: dict[str, list[str]]) -> tuple[int, str, dict[str, str], bytes]:
        state = self.state
        try:
            if path in {"/", "/index.html"}:
                html_doc = render_workbench_html(
                    version=__version__,
                    workspace_dir=str(state.workspace_dir),
                    supported_extensions=list(DEFAULT_REGISTRY.supported_extensions),
                )
                return (int(HTTPStatus.OK), "text/html; charset=utf-8", {}, html_doc.encode("utf-8"))

            if path == "/api/health":
                return self._json_resp(
                    {
                        "ok": True,
                        "version": __version__,
                        "workspace_dir": str(state.workspace_dir),
                        "supported_extensions": list(DEFAULT_REGISTRY.supported_extensions),
                    }
                )

            if path == "/api/doctor":
                info = diagnose_environment(state.blender_bin)
                pool_stats: dict[str, Any] = {}
                if info.found and info.executable:
                    try:
                        pool = get_shared_worker_pool(Path(info.executable))
                        pool_stats = pool.stats()
                    except Exception:  # noqa: BLE001
                        pool_stats = {}
                return self._json_resp(
                    {
                        "ok": True,
                        "blendgate_version": __version__,
                        "workspace_dir": str(state.workspace_dir),
                        "worker_pool": pool_stats,
                        **info.to_dict(),
                    }
                )

            if path == "/api/profiles":
                return self._json_resp({"ok": True, "profiles": list_builtin_profiles()})

            if path.startswith("/api/profiles/"):
                slug = urllib.parse.unquote(path[len("/api/profiles/") :]).strip()
                if not slug or "/" in slug or "\\" in slug or ".." in slug or ":" in slug:
                    return self._err_resp("Unknown built-in policy profile.", status=HTTPStatus.NOT_FOUND)
                builtin_by_id = {p["id"]: Path(p["path"]).resolve() for p in list_builtin_profiles()}
                profile_path = builtin_by_id.get(slug)
                if profile_path is None:
                    cand = (PROFILES_DIR / f"{slug}.yaml").resolve()
                    if cand.is_relative_to(PROFILES_DIR.resolve()) and cand.is_file():
                        profile_path = cand
                if profile_path is None or not profile_path.is_relative_to(PROFILES_DIR.resolve()):
                    return self._err_resp(f"Built-in policy profile not found: {slug}", status=HTTPStatus.NOT_FOUND)
                resolved = load_policy(profile_path, validate=True)
                yaml_text = yaml.safe_dump(resolved.data, sort_keys=False, allow_unicode=True)
                return self._json_resp(
                    {
                        "ok": True,
                        "policy_id": resolved.policy_id,
                        "policy_hash": resolved.policy_hash,
                        "source_path": resolved.source_path,
                        "parent_path": resolved.parent_path,
                        "included_paths": list(resolved.included_paths),
                        "yaml": yaml_text,
                        "resolved": resolved.data,
                    }
                )

            if path == "/api/rules":
                rules_dir_q = qs.get("rules_dir", [])
                dirs = [state.validate_rules_dir(d) for d in rules_dir_q if d.strip()] or None
                registry = build_rule_registry(rules_dirs=dirs, load_entry_points=True)
                rows = [
                    {
                        "rule_id": s.rule_id,
                        "family": s.family,
                        "scope": s.scope,
                        "formats": list(s.formats),
                        "object_types": list(s.object_types),
                        "default_enabled": s.default_enabled,
                        "default_severity": s.default_severity,
                        "version": s.version,
                        "plugin_source": s.plugin_source,
                    }
                    for s in registry.list_specs()
                ]
                return self._json_resp({"ok": True, "total_rules": len(rows), "rules": rows})

            if path.startswith("/api/reports/"):
                parts = [p for p in path.split("/") if p]
                if len(parts) != 4:
                    return self._err_resp("Expected /api/reports/<report_id>/<format>", status=HTTPStatus.NOT_FOUND)
                rep_id, fmt = parts[2], parts[3].lower()
                lang = (qs.get("lang") or ["en"])[0]
                entry = state.get_report(rep_id)
                if entry is None:
                    return self._err_resp("Report not found or expired.", status=HTTPStatus.NOT_FOUND)
                kind, rep_data = entry
                stem = _sanitize_filename(
                    Path(
                        str(
                            rep_data.get("asset_path")
                            or rep_data.get("candidate_asset")
                            or rep_data.get("root_directory")
                            or "blendgate"
                        )
                    ).stem
                )
                if fmt == "json":
                    return (
                        int(HTTPStatus.OK),
                        "application/json; charset=utf-8",
                        {"Content-Disposition": _content_disposition_header(f"{stem}.blendgate.json")},
                        serialize_json(rep_data).encode("utf-8"),
                    )
                if fmt == "html":
                    if kind == "batch":
                        html_out = render_batch_html(rep_data, lang=lang)
                    elif kind == "regression":
                        html_out = render_regression_html(rep_data, lang=lang)
                    else:
                        html_out = render_scan_html(rep_data, lang=lang)
                    return (
                        int(HTTPStatus.OK),
                        "text/html; charset=utf-8",
                        {"Content-Disposition": _content_disposition_header(f"{stem}.blendgate.html")},
                        html_out.encode("utf-8"),
                    )
                if fmt == "sarif":
                    sarif = build_sarif_log(rep_data)
                    return (
                        int(HTTPStatus.OK),
                        "application/sarif+json; charset=utf-8",
                        {"Content-Disposition": _content_disposition_header(f"{stem}.blendgate.sarif")},
                        serialize_json(sarif).encode("utf-8"),
                    )
                if fmt == "badge":
                    svg = render_badge_svg(rep_data)
                    return (
                        int(HTTPStatus.OK),
                        "image/svg+xml; charset=utf-8",
                        {"Content-Disposition": _content_disposition_header(f"{stem}.blendgate.svg")},
                        svg.encode("utf-8"),
                    )
                if fmt == "pr":
                    md = format_pr_comment_markdown(rep_data, lang=lang)
                    return self._json_resp({"ok": True, "markdown": md})
                return self._err_resp(f"Unsupported export format: {fmt}")

            if path.startswith("/api/artifacts/"):
                art_id = urllib.parse.unquote(path[len("/api/artifacts/") :]).strip()
                art_path = state.get_artifact(art_id)
                if art_path is None or not art_path.is_file():
                    return self._err_resp("Artifact not found.", status=HTTPStatus.NOT_FOUND)
                return (
                    int(HTTPStatus.OK),
                    "application/octet-stream",
                    {"Content-Disposition": _content_disposition_header(art_path.name)},
                    art_path.read_bytes(),
                )

            return self._err_resp(f"Unknown route: {path}", status=HTTPStatus.NOT_FOUND)
        except (PolicyError, ValueError, FileNotFoundError, NotADirectoryError, SyntaxError, yaml.YAMLError) as exc:
            return self._err_resp(str(exc), status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001
            return self._err_resp(str(exc), status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def _handle_post(self, path: str, body_bytes: bytes) -> tuple[int, str, dict[str, str], bytes]:
        state = self.state
        try:
            if len(body_bytes) > MAX_UPLOAD_BYTES:
                return self._err_resp(
                    f"Request payload exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
                    status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                )
            payload = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
            if not isinstance(payload, dict):
                raise ValueError("Expected JSON object request body.")

            if path == "/api/scan":
                asset_path, upload_id = self._resolve_input_asset(payload, allowed_exts=_ALLOWED_ASSET_EXTS)
                profile_ref = str(payload.get("profile") or "").strip()
                proj_cfg = discover_project_config(asset_path) if upload_id is None else None
                if not profile_ref or profile_ref == "AUTO":
                    profile_ref = (
                        proj_cfg.resolve_profile_for_asset(asset_path)
                        if proj_cfg is not None
                        else "generic-static-prop"
                    )
                resolved_pol = load_policy(profile_ref)
                if bool(payload.get("turntable_4view", False)):
                    pol_data = copy.deepcopy(resolved_pol.data)
                    pol_data.setdefault("report", {})["turntable_4view"] = True
                    resolved_pol = ResolvedPolicy(
                        data=pol_data,
                        policy_id=resolved_pol.policy_id,
                        policy_hash=resolved_pol.policy_hash,
                        source_path=resolved_pol.source_path,
                        parent_path=resolved_pol.parent_path,
                        included_paths=resolved_pol.included_paths,
                    )
                fail_on = _validate_fail_on(payload.get("fail_on"))
                render_thumbs = bool(payload.get("render_thumbs", False))
                rules_dir_raw = str(payload.get("rules_dir") or "").strip()
                rules_dirs = [state.validate_rules_dir(rules_dir_raw)] if rules_dir_raw else None
                warm_pool = state.get_warm_pool(asset_path)

                result = scan_asset(
                    asset_path,
                    resolved_pol,
                    fail_on=fail_on,
                    blender_bin=state.blender_bin,
                    render_thumbs=render_thumbs,
                    always_thumbs=render_thumbs,
                    thumb_out_dir=state.new_thumb_dir() if render_thumbs else None,
                    embed_thumbs_base64=True,
                    rules_dirs=rules_dirs,
                    worker_pool=warm_pool,
                    extra_waivers=proj_cfg.waivers if proj_cfg is not None else None,
                )
                rep_id = state.register_report("scan", result)
                return self._json_resp(
                    {
                        "ok": True,
                        "report_id": rep_id,
                        "upload_id": upload_id,
                        "asset_path": str(asset_path),
                        "result": result,
                    }
                )

            if path == "/api/batch":
                uploaded_files = payload.get("files")
                batch_root: Path
                is_uploaded_batch = False
                if isinstance(uploaded_files, list) and uploaded_files:
                    is_uploaded_batch = True
                    batch_dir = state.uploads_dir / f"batch_{uuid.uuid4().hex[:10]}"
                    batch_dir.mkdir(parents=True, exist_ok=True)
                    staged_count = 0
                    for item in uploaded_files:
                        if not isinstance(item, dict) or item.get("file_b64") in (None, ""):
                            continue
                        rel_name = str(item.get("relative_path") or item.get("filename") or "asset.glb").replace("\\", "/")
                        parts = [_sanitize_filename(seg) for seg in rel_name.split("/") if seg and seg not in {".", ".."}]
                        if not parts:
                            parts = ["asset.glb"]
                        _validate_extension(parts[-1], _ALLOWED_ASSET_EXTS)
                        dest = batch_dir.joinpath(*parts)
                        if dest.is_dir():
                            raise ValueError(f"Conflicting directory and file path in batch upload: '{rel_name}'")
                        for ancestor in dest.parents:
                            if ancestor == batch_dir:
                                break
                            if ancestor.is_file():
                                raise ValueError(f"Conflicting file and directory path in batch upload: '{rel_name}'")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(_decode_base64_file(item["file_b64"]))
                        staged_count += 1
                    if staged_count == 0:
                        raise ValueError("No valid supported 3D files found in uploaded batch.")
                    batch_root = batch_dir
                else:
                    if uploaded_files is not None and not isinstance(uploaded_files, list):
                        raise ValueError("'files' must be a list of uploaded asset objects.")
                    raw_dir = str(payload.get("directory") or "").strip()
                    if not raw_dir:
                        raise ValueError("Provide a local directory path or drop multiple 3D asset files.")
                    batch_root = Path(raw_dir).expanduser().resolve()
                    if not batch_root.is_dir():
                        raise FileNotFoundError(f"Directory not found: {batch_root}")

                profile_raw = str(payload.get("profile") or "").strip()
                proj_cfg = None if is_uploaded_batch else discover_project_config(batch_root)
                profile_arg: str | None = None if (not profile_raw or profile_raw == "AUTO") else profile_raw
                workers = _parse_int_field(payload.get("workers"), 1, min_val=1, max_val=8, field_name="workers")
                incremental = bool(payload.get("incremental", True))
                fail_fast = bool(payload.get("fail_fast", False))
                render_thumbs = bool(payload.get("render_thumbs", False))
                fail_on = _validate_fail_on(payload.get("fail_on"))
                changed_since = str(payload.get("changed_since") or "").strip() or None
                staged = bool(payload.get("staged", False))
                rules_dir_raw = str(payload.get("rules_dir") or "").strip()
                rules_dirs = [state.validate_rules_dir(rules_dir_raw)] if rules_dir_raw else None

                batch_res = run_batch(
                    batch_root,
                    profile_arg,
                    incremental=incremental,
                    fail_fast=fail_fast,
                    fail_on=fail_on,
                    render_thumbs=render_thumbs,
                    blender_bin=state.blender_bin,
                    workers=workers,
                    rules_dirs=rules_dirs,
                    project_config=proj_cfg,
                    use_path_profiles=profile_arg is None,
                    changed_since=changed_since,
                    staged=staged,
                    worker_pool=state.get_warm_pool() if workers == 1 else None,
                )
                rep_id = state.register_report("batch", batch_res)
                return self._json_resp({"ok": True, "report_id": rep_id, "result": batch_res})

            if path == "/api/repair/plan":
                asset_path, upload_id = self._resolve_input_asset(payload, allowed_exts=_ALLOWED_ASSET_EXTS)
                profile_ref = str(payload.get("profile") or "generic-static-prop").strip()
                plan = build_repair_plan(
                    asset_path,
                    profile_ref,
                    blender_bin=state.blender_bin,
                    worker_pool=state.get_warm_pool(asset_path),
                )
                return self._json_resp(
                    {
                        "ok": True,
                        "upload_id": upload_id,
                        "asset_path": str(asset_path),
                        "plan": plan,
                    }
                )

            if path == "/api/repair/apply":
                if payload.get("approved") is not True:
                    raise ValueError("Explicit boolean approval (`approved: true`) is required before applying R2 repairs.")
                asset_path, upload_id = self._resolve_input_asset(payload, allowed_exts={".blend"})
                profile_ref = str(payload.get("profile") or "generic-static-prop").strip()
                # Preserve persistent .blendgate-backups/ alongside real local .blend files!
                backup_dir = (state.exports_dir / f"backups_{uuid.uuid4().hex[:8]}") if upload_id is not None else None
                res = apply_with_rescan(
                    asset_path,
                    profile_ref,
                    approved=True,
                    backup_dir=backup_dir,
                    blender_bin=state.blender_bin,
                    worker_pool=state.get_warm_pool(asset_path),
                )
                repaired_art_id = state.register_artifact(asset_path)
                post_scan = res.get("post_scan")
                rep_id = state.register_report("scan", post_scan) if isinstance(post_scan, dict) else None
                return self._json_resp(
                    {
                        "ok": True,
                        "upload_id": upload_id,
                        "repaired_artifact_id": repaired_art_id,
                        "report_id": rep_id,
                        "result": res,
                    }
                )

            if path == "/api/baseline/create":
                asset_path, upload_id = self._resolve_input_asset(payload, allowed_exts=_ALLOWED_ASSET_EXTS)
                profile_ref = str(payload.get("profile") or "generic-static-prop").strip()
                render_thumbs = bool(payload.get("render_thumbs", False))
                safe_stem = _sanitize_filename(asset_path.stem)
                out_base = state.exports_dir / f"{safe_stem}_{uuid.uuid4().hex[:6]}.baseline.json"
                baseline = create_baseline(
                    asset_path,
                    profile_ref,
                    out_base,
                    blender_bin=state.blender_bin,
                    render_thumbs=render_thumbs,
                    worker_pool=state.get_warm_pool(asset_path),
                )
                art_id = state.register_artifact(out_base)
                return self._json_resp(
                    {
                        "ok": True,
                        "upload_id": upload_id,
                        "baseline_artifact_id": art_id,
                        "baseline_path": str(out_base),
                        "baseline": baseline,
                    }
                )

            if path == "/api/compare":
                profile_ref = str(payload.get("profile") or "generic-static-prop").strip()
                render_thumbs = bool(payload.get("render_thumbs", False))
                cand_path, cand_uid = self._resolve_input_asset(
                    payload,
                    path_key="candidate_path",
                    name_key="candidate_filename",
                    b64_key="candidate_b64",
                    id_key="candidate_upload_id",
                    allowed_exts=_ALLOWED_ASSET_EXTS,
                )
                base_input_path, _ = self._resolve_input_asset(
                    payload,
                    path_key="baseline_path",
                    name_key="baseline_filename",
                    b64_key="baseline_b64",
                    id_key="baseline_upload_id",
                    allowed_exts=_ALLOWED_COMPARE_EXTS,
                )
                if base_input_path.suffix.lower() != ".json":
                    safe_stem = _sanitize_filename(base_input_path.stem)
                    auto_base = state.exports_dir / f"{safe_stem}_{uuid.uuid4().hex[:6]}.baseline.json"
                    create_baseline(
                        base_input_path,
                        profile_ref,
                        auto_base,
                        blender_bin=state.blender_bin,
                        render_thumbs=render_thumbs,
                        worker_pool=state.get_warm_pool(base_input_path),
                    )
                    baseline_json_path = auto_base
                else:
                    baseline_json_path = base_input_path

                diff = compare_against_baseline(
                    cand_path,
                    baseline_json_path,
                    profile=profile_ref,
                    blender_bin=state.blender_bin,
                    render_thumbs=render_thumbs,
                    worker_pool=state.get_warm_pool(cand_path),
                )
                rep_id = state.register_report("regression", diff)
                return self._json_resp(
                    {
                        "ok": True,
                        "report_id": rep_id,
                        "candidate_upload_id": cand_uid,
                        "result": diff,
                    }
                )

            if path == "/api/judge":
                provider = str(payload.get("provider") or "gemini").strip()
                model = str(payload.get("model") or "").strip() or None
                reasoning_effort = str(payload.get("reasoning_effort") or "medium").strip().lower()
                base_url = str(payload.get("base_url") or "").strip() or None
                api_key = str(payload.get("api_key") or "").strip() or None
                brief = str(payload.get("prompt") or "").strip()
                lang = str(payload.get("lang") or "en").strip()
                dry_run = bool(payload.get("dry_run", True))
                strict = bool(payload.get("strict", False))
                min_conf = _parse_float_field(
                    payload.get("min_confidence"), 0.60, min_val=0.0, max_val=1.0, field_name="min_confidence"
                )

                ref_img_path: Path | None = None
                if payload.get("reference_image_b64"):
                    _, ref_img_path = state.stage_upload(
                        str(payload.get("reference_image_filename") or "concept.png"),
                        _decode_base64_file(payload["reference_image_b64"]),
                        allowed_exts=_ALLOWED_IMAGE_EXTS,
                    )

                rep_id_in = str(payload.get("report_id") or "").strip()
                scan_rep: dict[str, Any]
                if rep_id_in:
                    found = state.get_report(rep_id_in)
                    if found is None:
                        raise FileNotFoundError(f"Scan report not found or expired: {rep_id_in}")
                    if found[0] != "scan":
                        raise ValueError(f"Visual Judge requires a single-asset scan report, got '{found[0]}'.")
                    scan_rep = found[1]
                else:
                    asset_path, _ = self._resolve_input_asset(payload, allowed_exts=_ALLOWED_ASSET_EXTS)
                    profile_ref = str(payload.get("profile") or "ai-3d-intake").strip()
                    pol = load_policy(profile_ref)
                    pol_data = copy.deepcopy(pol.data)
                    pol_data.setdefault("report", {})["turntable_4view"] = True
                    pol_4view = ResolvedPolicy(
                        data=pol_data,
                        policy_id=pol.policy_id,
                        policy_hash=pol.policy_hash,
                        source_path=pol.source_path,
                        parent_path=pol.parent_path,
                        included_paths=pol.included_paths,
                    )
                    scan_rep = scan_asset(
                        asset_path,
                        pol_4view,
                        blender_bin=state.blender_bin,
                        render_thumbs=True,
                        always_thumbs=True,
                        thumb_out_dir=state.new_thumb_dir(),
                        embed_thumbs_base64=True,
                        worker_pool=state.get_warm_pool(asset_path),
                    )

                extra_imgs: list[Path] | None = None
                if payload.get("extra_image_b64"):
                    _, ex_p = state.stage_upload(
                        str(payload.get("extra_image_filename") or "view.png"),
                        _decode_base64_file(payload["extra_image_b64"]),
                        allowed_exts=_ALLOWED_IMAGE_EXTS,
                    )
                    extra_imgs = [ex_p]

                vlm_res = run_vlm_visual_judge(
                    scan_rep,
                    provider=provider,
                    model=model,
                    api_key=api_key,
                    base_url=base_url,
                    asset_brief=brief,
                    reference_image=ref_img_path,
                    extra_images=extra_imgs,
                    lang=lang,
                    reasoning_effort=reasoning_effort,
                    min_confidence=min_conf,
                    advisory_only=not strict,
                    dry_run=dry_run,
                )
                if dry_run:
                    return self._json_resp({"ok": True, "vlm_result": vlm_res, "thumbnails": scan_rep.get("thumbnails") or []})

                merged = merge_vlm_into_report(scan_rep, vlm_res)
                out_rep_id = state.register_report("scan", merged)
                return self._json_resp({"ok": True, "report_id": out_rep_id, "vlm_result": vlm_res, "result": merged})

            if path == "/api/init-config":
                preset = str(payload.get("preset") or "unreal").strip().lower()
                yaml_text = render_starter_config(preset)
                return self._json_resp({"ok": True, "preset": preset, "yaml": yaml_text})

            if path == "/api/demo/prepare":
                kind = str(payload.get("kind") or "glb").strip().lower()
                with state._lock:
                    cached = state._demo_cache.get(kind)
                if cached is not None:
                    filename, raw_bytes, rec_profile, desc = cached
                else:
                    demo_tmp = state.session_dir / f"demo_src_{uuid.uuid4().hex[:8]}"
                    info = materialize_demo_asset(kind, demo_tmp, blender_bin=state.blender_bin)
                    filename = str(info["filename"])
                    raw_bytes = Path(info["path"]).read_bytes()
                    rec_profile = str(info["recommended_profile"])
                    desc = str(info["description"])
                    shutil.rmtree(demo_tmp, ignore_errors=True)
                    with state._lock:
                        state._demo_cache[kind] = (filename, raw_bytes, rec_profile, desc)
                uid, staged_path = state.stage_upload(filename, raw_bytes, allowed_exts=_ALLOWED_ASSET_EXTS)
                return self._json_resp(
                    {
                        "ok": True,
                        "kind": kind,
                        "upload_id": uid,
                        "filename": filename,
                        "asset_path": str(staged_path),
                        "recommended_profile": rec_profile,
                        "description": desc,
                    }
                )

            return self._err_resp(f"Unknown POST route: {path}", status=HTTPStatus.NOT_FOUND)
        except (
            PolicyError,
            ValueError,
            TypeError,
            FileNotFoundError,
            NotADirectoryError,
            FileExistsError,
            RecursionError,
            UnicodeDecodeError,
            yaml.YAMLError,
            SyntaxError,
            RuntimeError,
        ) as exc:
            return self._err_resp(str(exc), status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001
            return self._err_resp(str(exc), status=HTTPStatus.INTERNAL_SERVER_ERROR)


def _is_loopback_host(host_header: str) -> bool:
    if not host_header:
        return True
    raw = host_header.strip().lower()
    if raw.startswith("["):
        end = raw.find("]")
        hostname = raw[: end + 1] if end != -1 else raw
    else:
        hostname = raw.split(":", 1)[0]
    return hostname in _LOOPBACK_HOSTS


def _is_loopback_origin(origin_header: str) -> bool:
    if not origin_header:
        return True
    try:
        parsed = urllib.parse.urlparse(origin_header.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    return host in {"127.0.0.1", "localhost", "::1"}


def _make_handler(app: WorkbenchApp) -> type[BaseHTTPRequestHandler]:
    class BlendGateWorkbenchHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            if os.environ.get("BLENDGATE_UI_DEBUG"):
                super().log_message(format, *args)

        def _send_raw(self, status: int, ctype: str, extra_headers: dict[str, str], resp_bytes: bytes) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.send_header("Cache-Control", "no-store")
                for k, v in extra_headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(resp_bytes)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def _dispatch(self, method: str) -> None:
            host_hdr = self.headers.get("Host", "")
            if not _is_loopback_host(host_hdr):
                status, ctype, hdrs, body_out = app._err_resp(
                    f"Forbidden Host header (DNS rebinding guard): {host_hdr}",
                    status=HTTPStatus.FORBIDDEN,
                )
                self._send_raw(status, ctype, hdrs, body_out)
                return

            origin_hdr = self.headers.get("Origin", "")
            if origin_hdr and not _is_loopback_origin(origin_hdr):
                status, ctype, hdrs, body_out = app._err_resp(
                    f"Forbidden cross-origin request from: {origin_hdr}",
                    status=HTTPStatus.FORBIDDEN,
                )
                self._send_raw(status, ctype, hdrs, body_out)
                return

            body = b""
            if method == "POST":
                ctype_hdr = (self.headers.get("Content-Type") or "").strip().lower()
                if ctype_hdr and not ctype_hdr.startswith("application/json"):
                    status, ctype, hdrs, body_out = app._err_resp(
                        "POST requests must use Content-Type: application/json.",
                        status=HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                    )
                    self._send_raw(status, ctype, hdrs, body_out)
                    return

                raw_len = (self.headers.get("Content-Length") or "0").strip()
                try:
                    length = int(raw_len)
                    if length < 0:
                        raise ValueError("negative")
                except ValueError:
                    status, ctype, hdrs, body_out = app._err_resp(
                        f"Invalid Content-Length header: {raw_len!r}",
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    self._send_raw(status, ctype, hdrs, body_out)
                    return

                if length > MAX_UPLOAD_BYTES:
                    status, ctype, hdrs, body_out = app._err_resp(
                        f"Request payload exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
                        status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    )
                    self._send_raw(status, ctype, hdrs, body_out)
                    return
                if length > 0:
                    body = self.rfile.read(length)

            status, ctype, extra_headers, resp_bytes = app.handle_request(method, self.path, body)
            self._send_raw(status, ctype, extra_headers, resp_bytes)

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

    return BlendGateWorkbenchHandler


def create_workbench_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    blender_bin: Path | None = None,
    workspace_dir: Path | None = None,
) -> tuple[ThreadingHTTPServer, WorkbenchState]:
    """Create a bound `ThreadingHTTPServer` and its `WorkbenchState`."""
    state = WorkbenchState(blender_bin=blender_bin, workspace_dir=workspace_dir)
    app = WorkbenchApp(state)
    server = ThreadingHTTPServer((host, port), _make_handler(app))
    server.daemon_threads = True
    return (server, state)


def serve_workbench(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    blender_bin: Path | None = None,
    workspace_dir: Path | None = None,
    open_browser: bool = True,
) -> None:
    """Launch the BlendGate Studio Workbench until Ctrl+C."""
    server, state = create_workbench_server(
        host=host,
        port=port,
        blender_bin=blender_bin,
        workspace_dir=workspace_dir,
    )
    actual_port = int(server.server_address[1])
    url = f"http://{host}:{actual_port}/"
    print(f"BlendGate Studio Workbench running at {url}", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        state.cleanup()
        shutdown_shared_worker_pools()

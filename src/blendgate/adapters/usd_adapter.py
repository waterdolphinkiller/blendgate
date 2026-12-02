"""Adapter for OpenUSD (`.usd`, `.usda`, `.usdc`, `.usdz`) via headless Blender USD import + optional `usdchecker`."""

from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from blendgate.adapters.base import AssetAdapter
from blendgate.core.runner import compute_file_sha256, run_blender_inspection
from blendgate.discovery import discover_usdchecker
from blendgate.engine import make_finding

MAX_USDZ_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024  # 1 GiB safety cap


def _validate_usdz_archive(asset_path: Path) -> str | None:
    """Inspect a `.usdz` ZIP container for ZIP-slip traversal or decompression bombs before import."""
    try:
        with zipfile.ZipFile(asset_path, "r") as zf:
            infos = zf.infolist()
            if not infos:
                return "Empty USDZ archive (contains no entries)."
            total_uncompressed = 0
            for info in infos:
                raw_name = info.filename
                norm = raw_name.replace("\\", "/")
                if norm.startswith("/") or ":" in norm.split("/", 1)[0]:
                    return f"Unsafe USDZ entry path (absolute/drive prefix rejected): {raw_name!r}"
                parts = PurePosixPath(norm).parts
                if ".." in parts:
                    return f"Unsafe USDZ entry path (ZIP-slip '..' traversal rejected): {raw_name!r}"
                total_uncompressed += max(0, int(info.file_size))
                if total_uncompressed > MAX_USDZ_UNCOMPRESSED_BYTES:
                    return f"USDZ uncompressed payload exceeds {MAX_USDZ_UNCOMPRESSED_BYTES // (1024 * 1024)} MB safety limit."
                if info.file_size > 10 * 1024 * 1024 and info.compress_size > 0:
                    if (info.file_size / info.compress_size) > 100.0:
                        return f"USDZ entry {raw_name!r} rejected due to extreme compression ratio (possible ZIP bomb)."
    except zipfile.BadZipFile as exc:
        return f"Invalid USDZ ZIP archive: {exc}"
    except OSError as exc:
        return f"Failed to read USDZ archive: {exc}"
    return None


def _run_usdchecker(asset_path: Path, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Run Alliance for OpenUSD `usdchecker` CLI when explicitly enabled in policy."""
    if not cfg.get("enabled", False):
        return []
    checker_bin = discover_usdchecker()
    if checker_bin is None:
        return [
            make_finding(
                rule_id="usd.usdchecker",
                severity="info",
                asset=asset_path.name,
                object_path="Scene",
                summary="OpenUSD `usdchecker` binary not found on PATH; official USD compliance check skipped.",
                observed="not_installed",
                expected="usdchecker on PATH",
                status="not_checked",
                required=bool(cfg.get("required", False)),
                hint="Install OpenUSD toolset (`usd-core` / Pixar USD) and add `usdchecker` to PATH.",
            )
        ]

    try:
        proc = subprocess.run(
            [str(checker_bin), str(asset_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        return [
            make_finding(
                rule_id="usd.usdchecker",
                severity="warning",
                asset=asset_path.name,
                object_path="Scene",
                summary=f"OpenUSD `usdchecker` execution failed: {exc}",
                observed=str(exc),
                expected="usdchecker exit code 0",
                status="not_checked",
                required=bool(cfg.get("required", False)),
            )
        ]

    if proc.returncode == 0:
        return []

    findings: list[dict[str, Any]] = []
    output_lines = [ln.strip() for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()]
    for line in output_lines[:30]:
        if any(tok in line.lower() for tok in ("error", "fail", "missing", "invalid")):
            findings.append(
                make_finding(
                    rule_id="usd.usdchecker",
                    severity=cfg.get("severity", "error"),
                    asset=asset_path.name,
                    object_path="Scene",
                    summary=line,
                    observed=line,
                    expected="OpenUSD specification compliance",
                )
            )
    if not findings:
        findings.append(
            make_finding(
                rule_id="usd.usdchecker",
                severity=cfg.get("severity", "error"),
                asset=asset_path.name,
                object_path="Scene",
                summary=f"`usdchecker` exited with code {proc.returncode}.",
                observed="\n".join(output_lines[-10:]),
                expected="usdchecker exit code 0",
            )
        )
    return findings


class UsdAdapter(AssetAdapter):
    """Validates `.usd`/`.usda`/`.usdc`/`.usdz` assets via Blender native USD import + unified AssetIR."""

    name = "usd"
    extensions = (".usd", ".usda", ".usdc", ".usdz")
    requires_blender = True

    def inspect(
        self,
        asset_path: Path,
        policy: dict[str, Any],
        *,
        blender_bin: Path | None = None,
        timeout_sec: int = 120,
        render_thumbs: bool = False,
        always_thumbs: bool = False,
        thumb_out_dir: Path | None = None,
        embed_thumbs_base64: bool = True,
        worker_pool: Any | None = None,
        extract_only: bool = False,
    ) -> dict[str, Any]:
        resolved = asset_path.expanduser().resolve()
        if resolved.suffix.lower() == ".usdz":
            usdz_err = _validate_usdz_archive(resolved)
            if usdz_err is not None:
                return {
                    "schema_version": 1,
                    "adapter": "usd",
                    "blender_version": "n/a (usdz pre-flight guard)",
                    "asset_path": str(resolved),
                    "asset_format": "usdz",
                    "policy_id": (policy.get("profile") or {}).get("id", "unknown"),
                    "status": "error",
                    "duration_ms": 0.0,
                    "source_sha256": compute_file_sha256(resolved) if resolved.is_file() else "",
                    "source_bytes": resolved.stat().st_size if resolved.is_file() else 0,
                    "source_unchanged": True,
                    "error": usdz_err,
                    "summary": {
                        "inspected_objects": 0,
                        "uninspected_objects": 0,
                        "total_findings": 0,
                        "errors": 0,
                        "warnings": 0,
                        "infos": 0,
                        "not_checked": 0,
                    },
                    "thumbnails": [],
                    "inventory": [],
                    "findings": [],
                }

        if worker_pool is not None:
            result = worker_pool.inspect(
                asset_path=asset_path,
                policy=policy,
                mode="usd",
                timeout_sec=timeout_sec,
                render_thumbs=render_thumbs,
                always_thumbs=always_thumbs,
                thumb_out_dir=thumb_out_dir,
                embed_thumbs_base64=embed_thumbs_base64,
                extract_only=extract_only,
            )
        else:
            if blender_bin is None:
                raise RuntimeError("Blender executable is required to inspect OpenUSD (.usd/.usdc/.usdz) files.")
            result = run_blender_inspection(
                blender_bin=blender_bin,
                asset_path=asset_path,
                policy=policy,
                mode="usd",
                timeout_sec=timeout_sec,
                render_thumbs=render_thumbs,
                always_thumbs=always_thumbs,
                thumb_out_dir=thumb_out_dir,
                embed_thumbs_base64=embed_thumbs_base64,
                extract_only=extract_only,
            )

        if result.get("status") != "error" and not result.get("error"):
            usd_cfg = (policy.get("rules") or {}).get("usd.usdchecker", {"enabled": False})
            extra = _run_usdchecker(asset_path.resolve(), usd_cfg)
            if extra:
                result.setdefault("findings", []).extend(extra)
        return result

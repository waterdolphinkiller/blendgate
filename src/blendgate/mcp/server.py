"""BlendGate strict read-only Model Context Protocol (MCP) server.

Exposes ONLY the 7 controlled read-only & planning tools specified in BlendGate v3.0 §6.2:
  1. bg_doctor
  2. bg_scan_asset
  3. bg_batch_scan
  4. bg_compare_baseline
  5. bg_get_report
  6. bg_explain_profile
  7. bg_repair_plan

Security invariant:
- NEVER exposes arbitrary Python/bpy execution (`execute_bpy`).
- NEVER mutates source 3D assets.
- Calls the exact same Public Core API as the CLI so outputs share 100% identical JSON Schemas.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, BinaryIO

from blendgate import __version__
from blendgate.core.batch import run_batch
from blendgate.core.project import discover_project_config
from blendgate.core.scanner import scan_asset
from blendgate.core.worker_pool import get_shared_worker_pool, shutdown_shared_worker_pools
from blendgate.discovery import diagnose_environment, discover_blender
from blendgate.policy import load_policy
from blendgate.regression import compare_against_baseline
from blendgate.repairs import build_repair_plan

MCP_PROTOCOL_VERSION = "2024-11-05"


class UnknownToolError(KeyError):
    """Raised when an MCP client calls a tool outside BlendGate's read-only whitelist."""


_EOF_SENTINEL = object()

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "bg_doctor",
        "description": "Diagnose host OS, Blender 5.2 LTS / 5.3+ installation, and optional Khronos glTF-Validator availability.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "blender": {"type": "string", "description": "Optional explicit path to Blender executable."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "bg_scan_asset",
        "description": "Run a deterministic, read-only quality gate scan on a single .blend, .glb, .gltf, .fbx, .usd/.usda/.usdc/.usdz, or 3DGS .ply/.spz asset.",
        "inputSchema": {
            "type": "object",
            "required": ["asset_path"],
            "properties": {
                "asset_path": {"type": "string", "description": "Path to 3D asset file."},
                "profile": {"type": "string", "description": "Policy profile path or built-in slug (default: generic-static-prop)."},
                "fail_on": {"type": "string", "enum": ["error", "warning"]},
                "blender": {"type": "string"},
                "render_thumbs": {"type": "boolean"},
                "timeout_sec": {"type": "integer", "minimum": 5, "maximum": 600},
                "rules_dirs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional directories of custom studio Python rule plugins.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "bg_batch_scan",
        "description": "Batch-audit a directory of 3D assets with optional incremental caching and HTML/JSON delivery report output.",
        "inputSchema": {
            "type": "object",
            "required": ["directory"],
            "properties": {
                "directory": {"type": "string", "description": "Directory containing 3D assets."},
                "profile": {"type": "string", "description": "Policy profile path or built-in slug."},
                "report_dir": {"type": "string", "description": "Optional output directory for HTML/JSON delivery reports."},
                "incremental": {"type": "boolean"},
                "fail_fast": {"type": "boolean"},
                "fail_on": {"type": "string", "enum": ["error", "warning"]},
                "render_thumbs": {"type": "boolean"},
                "lang": {"type": "string", "enum": ["en", "zh"]},
                "workers": {"type": "integer", "minimum": 1, "maximum": 16},
                "blender": {"type": "string"},
                "strict_hash": {"type": "boolean"},
                "isolate_per_file": {"type": "boolean"},
                "rules_dirs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional directories of custom studio Python rule plugins.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "bg_compare_baseline",
        "description": "Compare a revised 3D asset (v2) against an approved baseline JSON snapshot (v1) for structural regressions.",
        "inputSchema": {
            "type": "object",
            "required": ["asset_path", "baseline_path"],
            "properties": {
                "asset_path": {"type": "string", "description": "Revised asset file path (v2)."},
                "baseline_path": {"type": "string", "description": "Approved baseline JSON file path (v1)."},
                "profile": {"type": "string", "description": "Optional policy profile path or slug for regression gates."},
                "map_file": {"type": "string", "description": "Optional JSON object mapping baseline object names to candidate names."},
                "render_thumbs": {"type": "boolean", "description": "Render candidate thumbnails for visual diff."},
                "blender": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "bg_get_report",
        "description": "Read an existing BlendGate JSON scan, batch, or regression diff report from disk.",
        "inputSchema": {
            "type": "object",
            "required": ["report_path"],
            "properties": {
                "report_path": {"type": "string", "description": "Path to a BlendGate JSON report file."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "bg_explain_profile",
        "description": "Load a YAML/JSON policy profile, resolve single-level extends inheritance, and return effective rules + SHA-256 hash.",
        "inputSchema": {
            "type": "object",
            "required": ["profile"],
            "properties": {
                "profile": {"type": "string", "description": "Policy profile path or built-in slug."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "bg_repair_plan",
        "description": "Generate a strictly read-only dry-run repair plan separating safe R2 auto-repairs from manual R3 artist fixes.",
        "inputSchema": {
            "type": "object",
            "required": ["asset_path"],
            "properties": {
                "asset_path": {"type": "string", "description": "Asset file to analyze."},
                "profile": {"type": "string", "description": "Policy profile path or slug."},
                "blender": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
]


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch a whitelisted read-only BlendGate MCP tool and return its canonical JSON dict."""
    args = arguments or {}

    if name == "bg_doctor":
        blender_path = Path(args["blender"]) if args.get("blender") else None
        info = diagnose_environment(blender_path)
        return {"blendgate_version": __version__, **info.to_dict()}

    if name == "bg_scan_asset":
        blender_path = Path(args["blender"]) if args.get("blender") else None
        asset_str = str(args["asset_path"])
        asset_path_obj = Path(asset_str)
        proj = discover_project_config(asset_path_obj) if asset_path_obj.exists() else None
        eff_profile = args.get("profile")
        if eff_profile is None:
            eff_profile = (
                proj.resolve_profile_for_asset(asset_path_obj) if proj is not None else "generic-static-prop"
            )
        combined_rules_dirs = list(args.get("rules_dirs") or [])
        if proj is not None:
            for rd in proj.rules_dirs:
                if rd not in combined_rules_dirs:
                    combined_rules_dirs.append(rd)
        suffix = asset_path_obj.suffix.lower()
        warm_pool = None
        if suffix in {".blend", ".fbx", ".usd", ".usda", ".usdc", ".usdz"}:
            resolved_blender = discover_blender(blender_path)
            if resolved_blender is not None:
                warm_pool = get_shared_worker_pool(resolved_blender)
        return scan_asset(
            asset_str,
            eff_profile,
            fail_on=args.get("fail_on") or (proj.fail_on if proj is not None else None),
            blender_bin=blender_path,
            render_thumbs=bool(args.get("render_thumbs", False)),
            timeout_sec=int(args.get("timeout_sec", 120)),
            rules_dirs=combined_rules_dirs or None,
            worker_pool=warm_pool,
            extra_waivers=list(proj.waivers) if proj is not None and proj.waivers else None,
        )

    if name == "bg_batch_scan":
        blender_path = Path(args["blender"]) if args.get("blender") else None
        dir_path = Path(args["directory"])
        proj = discover_project_config(dir_path) if dir_path.exists() else None
        return run_batch(
            args["directory"],
            args.get("profile"),
            report_dir=args.get("report_dir"),
            incremental=bool(args.get("incremental", False)),
            strict_hash=bool(args.get("strict_hash", False)),
            fail_fast=bool(args.get("fail_fast", False)),
            fail_on=args.get("fail_on") or (proj.fail_on if proj is not None else None),
            render_thumbs=bool(args.get("render_thumbs", False)),
            lang=args.get("lang") or (proj.lang if proj is not None else None),
            workers=int(args.get("workers", 1)),
            blender_bin=blender_path,
            rules_dirs=args.get("rules_dirs"),
            isolate_per_file=bool(args.get("isolate_per_file", False)),
            project_config=proj,
            use_path_profiles=bool(proj is not None and proj.path_profiles and args.get("profile") is None),
        )

    if name == "bg_compare_baseline":
        blender_path = Path(args["blender"]) if args.get("blender") else None
        asset_str = str(args["asset_path"])
        warm_pool = None
        if Path(asset_str).suffix.lower() in {".blend", ".fbx", ".usd", ".usda", ".usdc", ".usdz"}:
            resolved_blender = discover_blender(blender_path)
            if resolved_blender is not None:
                warm_pool = get_shared_worker_pool(resolved_blender)
        return compare_against_baseline(
            asset_str,
            args["baseline_path"],
            profile=args.get("profile"),
            explicit_map_path=args.get("map_file"),
            render_thumbs=args.get("render_thumbs"),
            blender_bin=blender_path,
            worker_pool=warm_pool,
        )

    if name == "bg_get_report":
        rp = Path(args["report_path"]).expanduser().resolve()
        if not rp.is_file():
            raise FileNotFoundError(f"Report file not found: {rp}")
        if rp.suffix.lower() != ".json":
            raise ValueError("bg_get_report only reads .json BlendGate report files.")
        return json.loads(rp.read_text(encoding="utf-8"))

    if name == "bg_explain_profile":
        resolved = load_policy(args["profile"], validate=True)
        return {
            "policy_id": resolved.policy_id,
            "policy_hash": resolved.policy_hash,
            "source_path": resolved.source_path,
            "parent_path": resolved.parent_path,
            "included_paths": list(resolved.included_paths),
            "resolved": resolved.data,
        }

    if name == "bg_repair_plan":
        blender_path = Path(args["blender"]) if args.get("blender") else None
        asset_str = str(args["asset_path"])
        warm_pool = None
        if Path(asset_str).suffix.lower() in {".blend", ".fbx", ".usd", ".usda", ".usdc", ".usdz"}:
            resolved_blender = discover_blender(blender_path)
            if resolved_blender is not None:
                warm_pool = get_shared_worker_pool(resolved_blender)
        return build_repair_plan(
            asset_str,
            args.get("profile", "generic-static-prop"),
            blender_bin=blender_path,
            worker_pool=warm_pool,
        )

    raise UnknownToolError(f"Unknown or forbidden MCP tool: {name}")


def handle_jsonrpc_message(message: Any) -> dict[str, Any] | None:
    """Process a single MCP JSON-RPC 2.0 request and return the response dict (or None for notifications)."""
    if not isinstance(message, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: expected JSON object."},
        }

    method = message.get("method")
    # JSON-RPC 2.0 §4.1: Notifications omit "id" and MUST NOT receive a response
    if "id" not in message:
        return None
    req_id = message.get("id")
    raw_params = message.get("params")
    if raw_params is None:
        params: dict[str, Any] = {}
    elif isinstance(raw_params, dict):
        params = raw_params
    else:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": "Invalid params: expected JSON object."},
        }

    if not isinstance(method, str) or not method:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid Request: missing method string."},
        }

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "blendgate-mcp", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_DEFINITIONS}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        raw_args = params.get("arguments")
        if raw_args is None:
            tool_args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            tool_args = raw_args
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params: 'arguments' must be a JSON object."},
            }
        try:
            payload = call_tool(str(tool_name), tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
                    "structuredContent": payload,
                    "isError": False,
                },
            }
        except UnknownToolError as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": str(exc)},
            }
        except KeyError as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": f"Missing required tool parameter: {exc}"},
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


class _FramedParseError(ValueError):
    def __init__(self, message: str, *, framed: bool) -> None:
        super().__init__(message)
        self.framed = framed


def _read_message(stream: BinaryIO) -> tuple[Any, bool]:
    """Read either a Content-Length framed or newline-delimited JSON-RPC message.

    Returns `(parsed_json_or_EOF_SENTINEL, used_content_length_framing)`.
    """
    while True:
        line = stream.readline()
        if not line:
            return _EOF_SENTINEL, False
        stripped = line.strip()
        if not stripped:
            continue

        # Detect HTTP/LSP-style header block (`Content-Length:` or `Content-Type:` first)
        lower = stripped.lower()
        if lower.startswith(b"content-length:") or lower.startswith(b"content-type:"):
            headers: dict[str, bytes] = {}
            cur = stripped
            while cur:
                if b":" in cur:
                    k, v = cur.split(b":", 1)
                    headers[k.strip().lower()] = v.strip()
                nxt = stream.readline()
                if not nxt or nxt in (b"\r\n", b"\n"):
                    break
                cur = nxt.strip()
            if b"content-length" not in headers:
                raise _FramedParseError("Missing Content-Length header.", framed=True)
            try:
                length = int(headers[b"content-length"])
                if length < 0:
                    raise ValueError("Negative Content-Length")
            except ValueError as exc:
                raise _FramedParseError(f"Invalid Content-Length: {exc}", framed=True) from exc
            body = stream.read(length)
            if len(body) < length:
                raise _FramedParseError("Truncated framed JSON-RPC body.", framed=True)
            try:
                return json.loads(body.decode("utf-8")), True
            except Exception as exc:  # noqa: BLE001
                raise _FramedParseError(str(exc), framed=True) from exc

        try:
            return json.loads(stripped.decode("utf-8")), False
        except Exception as exc:  # noqa: BLE001
            raise _FramedParseError(str(exc), framed=False) from exc


def _write_message(stream: BinaryIO, payload: dict[str, Any], *, use_content_length: bool) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if use_content_length:
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(
    in_stream: BinaryIO | None = None,
    out_stream: BinaryIO | None = None,
) -> None:
    """Run the BlendGate MCP stdio server loop until EOF."""
    inp = in_stream or sys.stdin.buffer
    out = out_stream or sys.stdout.buffer

    try:
        while True:
            try:
                msg, framed = _read_message(inp)
            except _FramedParseError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                _write_message(out, err_resp, use_content_length=exc.framed)
                continue
            except Exception as exc:  # noqa: BLE001
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                _write_message(out, err_resp, use_content_length=False)
                continue

            if msg is _EOF_SENTINEL:
                break

            try:
                response = handle_jsonrpc_message(msg)
            except Exception as exc:  # noqa: BLE001
                req_id = msg.get("id") if isinstance(msg, dict) else None
                response = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32603, "message": f"Internal error: {exc}"},
                }
            if response is not None:
                _write_message(out, response, use_content_length=framed)
    finally:
        shutdown_shared_worker_pools()


def main() -> None:
    serve_stdio()


if __name__ == "__main__":
    main()

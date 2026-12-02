"""BlendGate strict read-only MCP Server package."""

from __future__ import annotations

from blendgate.mcp.server import TOOL_DEFINITIONS, call_tool, handle_jsonrpc_message, serve_stdio

__all__ = ["TOOL_DEFINITIONS", "call_tool", "handle_jsonrpc_message", "serve_stdio"]

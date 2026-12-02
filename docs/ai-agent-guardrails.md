# AI Agent Guardrails & Read-Only MCP Guide (AI 3D Agent 护栏指南)

AI 3D generators and coding agents that write `bpy` scripts frequently produce meshes that *look* plausible in a single preview render while hiding unapplied scales, non-manifold edges, missing UV maps, oversized textures, or silent polygon spikes.

BlendGate acts as a **deterministic, independent referee** for AI 3D pipelines.

## Security & Isolation Model

- **Zero Arbitrary Code Execution**: BlendGate's MCP server deliberately omits `execute_bpy` and all mutating tools.
- **Strictly Read-Only Tools**: Only 7 whitelisted tools are exposed:
  1. `bg_doctor`
  2. `bg_scan_asset`
  3. `bg_batch_scan`
  4. `bg_compare_baseline`
  5. `bg_get_report`
  6. `bg_explain_profile`
  7. `bg_repair_plan`
- **Embedded Script Protection**: Every `.blend` scan launches a fresh `--background --factory-startup` Blender process with `use_scripts=False` and enforces byte-level SHA-256 read-only verification.
- **Untrusted Files**: When scanning completely untrusted third-party `.blend` files, run BlendGate inside a container or sandboxed VM.

## Configuring MCP Clients (Claude Code / Codex / Antigravity)

Add the following stdio MCP server entry to your client configuration:

```json
{
  "mcpServers": {
    "blendgate": {
      "command": "blendgate",
      "args": ["mcp", "serve"]
    }
  }
}
```

Or invoke directly via `blendgate-mcp`.

## Guaranteed Schema Parity

Every MCP tool calls the exact same Python Core API as the CLI, guaranteeing 100% identical JSON Schema output between human TA runs, CI runners, and AI Agent tool calls.

# BlendGate

**Stop broken 3D assets before they hit Unreal, Unity, Godot, WebGPU, or visionOS.**

It is 11:40 PM before a milestone lock. Twelve vendor props land in Perforce. One mesh carries `scale = [-1, 1, 1]`, silently inverting its collision normals. Another packs a 4K normal map tagged `sRGB`. A third is an AI-generated `.glb` hiding 38 disconnected micro-fragments and 1,900 tiny UV islands. Nobody sees it in viewport screenshots—until lighting bakes fail at 2 AM.

**BlendGate** is an open-source (Apache-2.0), strictly read-only 3D asset quality gate, v1-vs-v2 regression diff engine, and reversible R2 repair workbench. It evaluates **55 deterministic rules** across **6 formats** (`.blend`, `.fbx`, `.glb`/`.gltf`, `.usd`/`.usda`/`.usdc`/`.usdz`, and 3D Gaussian Splatting `.ply`/`.spz`) using **14 composable YAML profiles**—100% offline, with zero cloud uploads and zero telemetry.

![BlendGate Studio Workbench catching negative scale, degenerate faces, missing UVs, and naming errors in 11.3 ms](./docs/assets/workbench-scan.png)
*Built-in `.glb` broken-prop demo scanned in 11.3 ms (zero Blender required) inside `blendgate ui` — with one-click JSON, HTML, SARIF, PR Markdown, and SVG Quality Badge exports.*

---

## Studio Workbench in Action

Launch `blendgate ui` and click **Try Broken .glb Demo**, **Try 3DGS .spz Demo**, or **Try Broken .blend Demo** to test the full pipeline in seconds—no sample files required:

| Reversible R2 Safe Repair Studio (Automatic Backup + Re-Scan) | Opt-In Dec 2026 Frontier VLM Visual Judge (`--dry-run` + Live) |
|---|---|
| ![BlendGate Safe R2 Repair Studio separating R2 auto-fixes from R3 manual fixes](./docs/assets/workbench-repair.png) | ![BlendGate Opt-In Frontier VLM Visual Judge with Gemini 4 Neon and Reasoning Effort](./docs/assets/workbench-vlm.png) |

---

## Why Teams Switch to BlendGate

| Capability | BlendGate (Apache-2.0) | Khronos glTF-Validator | Unreal DataValidation | Custom Blender Scripts |
|---|---|---|---|---|
| Unified IR across 6 formats (`.blend`, `.fbx`, `.glb`, `.usd*`, `.ply/.spz`) | **Yes (55 rules, 14 packs)** | glTF / GLB only | Post-import UE assets only | Usually `.blend` only |
| Zero-Blender native adapters for glTF/GLB & 3DGS (`.ply`/`.spz`) | **Yes (pure Python + NumPy)** | glTF only (no 3DGS) | No (requires Unreal Editor) | No |
| v1 vs v2 structural + visual overlay regression diff | **Yes (3-tier matching)** | No | No | Rarely maintained |
| Reversible R2 auto-repair + mandatory backup + re-scan | **Yes (8 deterministic actions)** | No | Manual editor fixes | Often destructive |
| Auditable time-bound waivers + Git LFS pointer guard | **Yes** | No | No | Ad-hoc |
| Offline Studio Workbench UI + Blender N-Panel + Read-only MCP | **Yes (`blendgate ui`)** | CLI / Web | Unreal Editor only | CLI only |

---

## What Makes BlendGate Different

- **Zero-`bmesh` Vectorized Core + Warm Worker Pool**: Extracts Blender 5.2 LTS / 5.3+ `.blend`, `.fbx`, and OpenUSD scenes through a persistent warm worker pool with `--factory-startup` and `use_scripts=False` (neutralizing untrusted `.blend` auto-run scripts), while verifying SHA-256 read-only integrity before and after every scan.
- **Zero-Blender Native glTF 2.0 & 3D Gaussian Splatting Adapters**: Validates `.glb`/`.gltf` and `.ply`/`.spz` 3DGS captures (NaN/Inf splats, exploding floaters, needle splats, low-opacity bloat, SH degree, GPU VRAM) in pure Python without installing Blender.
- **Built for 2026–2027 Production Pipelines**: Ships dedicated profiles for Unreal 5.5+ Nanite (`unreal-nanite-asset`), AI-3D intake for Meshy/Tripo/Hunyuan3D (`ai-3d-intake`), 3DGS (`gaussian-splat-3dgs`), Apple visionOS (`spatial-visionos`), WebGPU / `<model-viewer>` (`web-mobile-glb`), plus Blender 5.3 Slotted Actions & facial Blendshapes QA.
- **Reversible R2 Auto-Repair Studio**: Preview low-risk deterministic repairs dry-run (`blendgate repair plan`), then opt in (`--yes`) with an automatic timestamped backup, strict guards on multi-user/locked/parent objects, and mandatory post-repair re-scan.
- **Four Ready-to-Use Interfaces**:
  1. **Local Studio Workbench (`blendgate ui`)**: Zero-CDN dark matte web UI with drag-and-drop, global `/` search across 55 rules & 14 profiles, batch folder runner, safe R2 repair confirmation, v1-vs-v2 visual diff, and EN/中文 toggle.
  2. **Thin Blender N-Panel Addon (`addons/blendgate_panel/`)**: Zero duplicated logic, live finding search/filter, Edit Mode defect face/edge/vertex selection, and one-click Workbench launch.
  3. **CI/CD & Git Native**: Stable exit codes (`0–5`), SQLite WAL incremental caching, `.blendgate.yaml` glob `path_profiles` routing, `--staged` / `--changed-since` Git diff auditing, SARIF 2.1.0, PR Markdown comments, and shareable matte **SVG Quality Badges**.
  4. **Strict Read-Only MCP Server (`blendgate mcp serve`)**: Exposes exactly 7 whitelisted read-only & planning tools for AI coding agents—never `execute_bpy`, never silent file mutation.
- **Opt-In Frontier VLM-as-a-Judge (`blendgate judge`)**: Zero-SDK native REST integration with December 2026 frontier multimodal & reasoning models—Google Gemini (`gemini-4-neon`, `gemini-4-carbon`, `gemini-3.8-flash`), OpenAI & OpenAI-compatible (`gpt-6.2-sol`, `gpt-6.2-astra`, `qwen3-vl` via OpenRouter / local Ollama / vLLM), and Anthropic Claude (`claude-sonnet-5-5`, `claude-opus-5-5`, `claude-fable-5-2`)—with native adaptive-thinking / `--reasoning-effort` support and `--dry-run` prompt preview.

---

## 30-Second Quickstart

```bash
# Install with uv or pip (Python 3.11+)
uv tool install .
# Or editable dev install
uv sync --extra dev

# 1. Launch the interactive drag-and-drop Studio Workbench UI
blendgate ui

# 2. Verify local Blender 4.2+ / 5.2 LTS / 5.3+ & native adapters
blendgate doctor

# 3. Single-asset read-only quality gate + HTML acceptance sheet + SARIF + SVG badge
blendgate scan ./SM_Crate.blend --profile unreal-static-prop --format json,html,sarif,badge --out ./out/

# 4. Initialize `.blendgate.yaml` with per-folder profile routing & pre-commit hook
blendgate init --preset unreal --install-hook

# 5. Audit only Git-staged 3D assets with SQLite incremental caching
blendgate batch . --staged --incremental --report-dir ./blendgate-report

# 6. Diff v2 against an approved v1 baseline (structural + visual overlay diff)
blendgate baseline create ./SM_Crate_v1.blend --render-thumbs -o crate_v1.baseline.json
blendgate compare ./SM_Crate_v2.blend --against crate_v1.baseline.json --format json,html,badge -o ./diff/

# 7. Preview & apply opt-in low-risk (R2) repairs with mandatory backup + re-scan
blendgate repair plan ./SM_Crate.blend --profile unreal-static-prop
blendgate repair apply ./SM_Crate.blend --profile unreal-static-prop --yes

# 8. Start the strict read-only MCP stdio server for AI agents
blendgate mcp serve

# 9. Build the static English SEO / GEO / AEO docs site (73+ pages + screenshots + llms.txt + JSON-LD)
blendgate build-site --out ./site --base-url https://waterdolphinkiller.github.io/blendgate
```

---

## Drop-In CI/CD & Perforce (P4V) Templates

BlendGate ships ready-to-use templates for GitHub Actions, GitLab CI, and Helix Core / Perforce game studio pipelines:

- **GitHub Action** ([`action.yml`](./action.yml) + workflow template [`templates/ci/github-workflow-blendgate.yml`](./templates/ci/github-workflow-blendgate.yml)):
  ```yaml
  - uses: blendgate/blendgate@v1
    with:
      path: ./assets
      changed-since: origin/main
      formats: 'json,html,sarif,badge'
      upload-sarif: 'true'
  ```
- **GitLab CI/CD**: Ready-to-include stage in [`templates/ci/gitlab-ci-blendgate.yml`](./templates/ci/gitlab-ci-blendgate.yml).
- **Perforce (P4V / Helix Core)**: Zero-dependency server-side `change-content` / `shelve-commit` trigger in [`templates/perforce/p4_blendgate_trigger.py`](./templates/perforce/p4_blendgate_trigger.py) and setup guide in [`templates/perforce/README.md`](./templates/perforce/README.md):
  ```text
  blendgate_art_gate change-content //depot/Game/Art/... "python3 /opt/p4/triggers/p4_blendgate_trigger.py %changelist% %serverport% %user%"
  ```

---

## Stable CI/CD Exit Codes

| Code | Name | Meaning |
|---:|---|---|
| `0` | `PASS` | Quality gate passed (warnings allowed unless `--fail-on warning`) |
| `1` | `FAIL` | Blocking rule failure triggered |
| `2` | `CONFIG_ERROR` | Invalid flags, missing path, or invalid YAML config/policy |
| `3` | `BLENDER_ERROR` | Blender missing/crashed, corrupt file, Git LFS pointer, or timeout |
| `4` | `INCOMPLETE` | Required check returned `not_checked` under strict policy |
| `5` | `REGRESSION_FAIL` | Baseline comparison detected a blocking structural regression |

---

## License

Apache-2.0 — see [LICENSE](./LICENSE). Free for commercial studios, outsourcing teams, and open-source pipelines.

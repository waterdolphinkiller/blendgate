---
name: blendgate-qa-gate
description: Deterministic, independent 3D asset quality gate, regression diff, 3DGS/OpenUSD/glTF validator, and Frontier VLM visual QA referee for 2026-2027 3D pipelines.
---

# BlendGate — Independent 3D Asset Quality Gate & Agent QA Loop Skill

Use BlendGate whenever an AI 3D workflow (Meshy / Tripo / Rodin / Hunyuan3D), agent-generated `bpy` script, 3DGS capture (`.ply`/`.spz`), or artist delivery produces `.blend`, `.glb`, `.gltf`, `.fbx`, `.usd`/`.usdc`/`.usdz`, `.ply`, or `.spz` assets that must pass deterministic quality gates before acceptance.

## Golden Rules for AI Agents

1. **Deterministic Referee First**: Never trust self-reported "looks good" checks from a generator model. Run `bg_scan_asset` or `blendgate scan` and enforce its deterministic `exit_code` (`0` = pass, `1` = fail, `4` = incomplete required checks, `5` = regression fail).
2. **Strict Read-Only MCP Surface**: All 7 BlendGate MCP tools (`bg_doctor`, `bg_scan_asset`, `bg_batch_scan`, `bg_compare_baseline`, `bg_get_report`, `bg_explain_profile`, `bg_repair_plan`) are strictly read-only and never mutate source files or execute arbitrary `bpy`.
3. **Closed-Loop Sense -> Analyze -> Repair -> Re-Verify**:
   - Inspect `findings` and `evidence` (including exact `mesh_elements` indices for N-gons, degenerate faces, stretched UVs, unweighted/over-influenced skin vertices).
   - Call `bg_repair_plan` to separate low-risk deterministic fixes (`R2`: scale, normals, loose elements, empty slots, colorspace, N-gon triangulation, skin weight normalization & bone limit) from manual fixes (`R3`).
   - Apply approved repairs (`blendgate repair apply --yes`) or fix modeling code, then re-run `bg_scan_asset` until `status == "pass"` and `quality_grade` meets studio standards.
4. **Opt-In Frontier VLM Visual Audit**: When verifying subjective semantics, multi-view consistency, or concept-art fidelity (e.g. AI 3D intake), run `blendgate judge <asset> --prompt "<brief>"` (Gemini / OpenAI / Claude / local Ollama) over 4-angle turntable renders.
5. **Regression & Governance Hygiene**: Always run `bg_compare_baseline` on v1 -> v2 revisions, respect `.blendgate.yaml` `path_profiles` routing, and never silently bypass failed checks without an auditable time-bound waiver.

## Quick Tool Mapping

| Goal | MCP Tool | Equivalent CLI |
|---|---|---|
| Check Blender/glTF/USD runtime | `bg_doctor` | `blendgate doctor --json` |
| Inspect single asset (all 6 formats) | `bg_scan_asset` | `blendgate scan ./Prop.glb -p web-mobile-glb` |
| Audit folder / Git diff | `bg_batch_scan` | `blendgate batch ./Assets --changed-since origin/main --incremental` |
| Detect v1 -> v2 regressions | `bg_compare_baseline` | `blendgate compare ./Prop_v2.blend --against base.json` |
| Inspect effective policy | `bg_explain_profile` | `blendgate profile explain unreal-nanite-asset` |
| Preview safe R2 repair plan | `bg_repair_plan` | `blendgate repair plan ./Char.blend -p unreal-skeletal-mesh` |
| Read saved JSON report | `bg_get_report` | *(read file)* |
| Opt-in VLM 4-view visual audit | *(CLI handoff)* | `blendgate judge ./Prop.blend --provider gemini --prompt "..."` |

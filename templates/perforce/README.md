# Perforce (P4V / Helix Core) Integration for BlendGate

Block broken `.blend`, `.fbx`, `.glb`/`.gltf`, OpenUSD (`.usd*`), and 3DGS (`.ply`/`.spz`) assets **before** they land in Perforce and break Unreal Engine lighting bakes or nightly builds.

## 1. Install Server-Side `change-content` Trigger

Copy `p4_blendgate_trigger.py` to your Helix Core trigger host (for example `/opt/p4/triggers/p4_blendgate_trigger.py` or `C:\p4\triggers\p4_blendgate_trigger.py`) where `blendgate` (and optionally Blender 4.2+ / 5.2 LTS / 5.3+) is installed.

Run `p4 triggers` and add:

```text
Triggers:
    blendgate_art_gate change-content //depot/Game/Art/... "python3 /opt/p4/triggers/p4_blendgate_trigger.py %changelist% %serverport% %user%"
```

To gate shelved changelists for art leads before review, add a `shelve-commit` trigger as well:

```text
    blendgate_art_shelve shelve-commit //depot/Game/Art/... "python3 /opt/p4/triggers/p4_blendgate_trigger.py %changelist% %serverport% %user%"
```

## 2. Configure Profile & Optional Emergency Bypass

Set environment variables in your trigger wrapper or service environment:

| Variable | Default | Purpose |
|---|---|---|
| `BLENDGATE_PROFILE` | `unreal-static-prop` | Policy slug (e.g. `unreal-nanite-asset`, `unreal-skeletal-mesh`, `ai-3d-intake`) or path to your studio YAML policy |
| `BLENDGATE_FAIL_ON` | *(policy default)* | Override blocking threshold (`error` or `warning`) |
| `BLENDGATE_BIN` | `blendgate` | Explicit path to the `blendgate` executable inside your virtualenv |
| `BLENDGATE_TIMEOUT_SEC` | `180` | Max execution time before failing safe |
| `BLENDGATE_BYPASS_TAG` | *(disabled)* | Optional changelist tag (e.g. `[BG-BYPASS]`) for audited emergency overrides |

## 3. Artist Local Pre-Submit Check (P4V Custom Tool)

Artists do not have to wait for server-side rejection. Add a **P4V Custom Tool** (`Tools -> Manage Custom Tools -> New -> Tool`):

- **Name:** `BlendGate Preflight Check`
- **Application:** `blendgate` (or path to `.venv\Scripts\blendgate.exe`)
- **Arguments:** `scan %f --profile unreal-static-prop`
- **Options:** Check *Add to applicable context menus* and *Run tool in terminal window*.

Or run `blendgate ui` locally and drag-and-drop assets before hitting **Submit** in P4V.

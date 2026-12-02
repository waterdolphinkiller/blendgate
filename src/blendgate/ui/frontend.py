"""Zero-dependency, zero-AI-look Studio Workbench frontend for `blendgate ui`.

Design philosophy:
- Neutral matte dark DCC / engineering palette (Linear / Blender 5.x / Houdini / Perforce aesthetic)
- Crisp 1px structural hairlines, tabular monospace telemetry, restrained functional accent (#2F6FEB)
- Zero gradients, zero glassmorphism, zero neon glows, zero emoji clutter
- 100% real inputs & outputs: every button, dropzone, filter, export, repair, and compare hits real APIs
"""

from __future__ import annotations

import html
import json

from blendgate.bridges.vlm_judge import DEFAULT_VLM_MODELS, RECOMMENDED_VLM_MODELS

_WORKBENCH_CSS = """
:root {
  color-scheme: dark;
  --bg-app: #101215;
  --bg-sidebar: #14171b;
  --bg-panel: #181c21;
  --bg-elevated: #1e232a;
  --bg-input: #111418;
  --bg-hover: #222831;
  --border: #272d36;
  --border-strong: #38414e;
  --text: #e6eaf0;
  --text-muted: #8b95a5;
  --text-dim: #646e7e;
  --accent: #2f6feb;
  --accent-hover: #3c7cf7;
  --pass: #2ea043;
  --pass-bg: rgba(46, 160, 67, 0.14);
  --fail: #dc4646;
  --fail-bg: rgba(220, 70, 70, 0.15);
  --warn: #d29922;
  --warn-bg: rgba(210, 153, 34, 0.15);
  --waived: #14b8a6;
  --waived-bg: rgba(20, 184, 166, 0.14);
  --info: #58a6ff;
  --info-bg: rgba(88, 166, 255, 0.13);
  --mono: "Cascadia Mono", "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", Roboto, sans-serif;
}
* {
  box-sizing: border-box;
  scrollbar-width: thin;
  scrollbar-color: #2f3744 transparent;
}
::-webkit-scrollbar { width: 8px; height: 8px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb {
  background: #2c3340;
  border-radius: 999px;
  border: 2px solid transparent;
  background-clip: content-box;
}
::-webkit-scrollbar-thumb:hover {
  background: #465064;
  border: 2px solid transparent;
  background-clip: content-box;
}
::-webkit-scrollbar-corner { background: transparent; }
html, body { height: 100%; margin: 0; padding: 0; background: var(--bg-app); color: var(--text); font-family: var(--sans); font-size: 13px; line-height: 1.45; }
button, input, select, textarea { font-family: inherit; font-size: 13px; color: var(--text); }

/* App shell */
.shell { display: grid; grid-template-rows: 46px 1fr; height: 100vh; overflow: hidden; }
.topbar {
  display: flex; align-items: center; justify-content: space-between; gap: 14px;
  padding: 0 14px; background: var(--bg-sidebar); border-bottom: 1px solid var(--border);
  z-index: 20;
}
.brand { display: flex; align-items: center; gap: 9px; font-weight: 600; font-size: 14px; letter-spacing: -0.01em; white-space: nowrap; }
.brand-mark {
  width: 22px; height: 22px; border-radius: 4px; background: var(--bg-elevated);
  border: 1px solid var(--border-strong); display: inline-flex; align-items: center; justify-content: center;
  font-family: var(--mono); font-size: 11px; font-weight: 700; color: var(--text);
}
.brand-ver { font-family: var(--mono); font-size: 11px; color: var(--text-dim); font-weight: 500; }

/* Global quick search */
.cmd-search-wrap { position: relative; flex: 1; max-width: 460px; }
.cmd-search-input {
  width: 100%; height: 30px; padding: 0 34px 0 30px; background: var(--bg-input);
  border: 1px solid var(--border); border-radius: 4px; outline: none; font-size: 12.5px;
}
.cmd-search-input:focus { border-color: var(--accent); }
.cmd-search-ico { position: absolute; left: 9px; top: 7px; color: var(--text-dim); pointer-events: none; }
.cmd-search-kbd {
  position: absolute; right: 7px; top: 5px; font-family: var(--mono); font-size: 11px;
  color: var(--text-dim); background: var(--bg-panel); border: 1px solid var(--border);
  border-radius: 3px; padding: 0 5px; line-height: 18px; pointer-events: none;
}
.cmd-results {
  position: absolute; left: 0; right: 0; top: 34px; background: var(--bg-panel);
  border: 1px solid var(--border-strong); border-radius: 5px; box-shadow: 0 12px 28px rgba(0,0,0,0.55);
  max-height: 360px; overflow-y: auto; display: none; z-index: 60;
}
.cmd-results.open { display: block; }
.cmd-item {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 7px 10px; cursor: pointer; border-bottom: 1px solid var(--border);
}
.cmd-item:last-child { border-bottom: none; }
.cmd-item:hover { background: var(--bg-hover); }
.cmd-item-tag { font-family: var(--mono); font-size: 10.5px; color: var(--text-muted); background: var(--bg-input); border: 1px solid var(--border); padding: 1px 5px; border-radius: 3px; }

.topbar-right { display: flex; align-items: center; gap: 8px; }
.status-chip {
  display: inline-flex; align-items: center; gap: 6px; height: 28px; padding: 0 9px;
  background: var(--bg-panel); border: 1px solid var(--border); border-radius: 4px;
  font-size: 12px; color: var(--text-muted); cursor: pointer;
}
.status-chip:hover { border-color: var(--border-strong); color: var(--text); }
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--text-dim); display: inline-block; }
.dot.ok { background: var(--pass); }
.dot.warn { background: var(--warn); }
.dot.err { background: var(--fail); }

.seg { display: inline-flex; background: var(--bg-input); border: 1px solid var(--border); border-radius: 4px; overflow: hidden; }
.seg button {
  border: none; background: transparent; color: var(--text-muted); padding: 4px 9px;
  font-size: 11.5px; font-weight: 600; cursor: pointer; height: 26px;
}
.seg button.active { background: var(--bg-elevated); color: var(--text); }

/* Body layout */
.workspace { display: grid; grid-template-columns: 204px 1fr; min-height: 0; }
.sidebar {
  background: var(--bg-sidebar); border-right: 1px solid var(--border);
  padding: 10px 8px; display: flex; flex-direction: column; gap: 2px; overflow-y: auto;
}
.nav-section-label {
  font-size: 10.5px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em;
  color: var(--text-dim); padding: 10px 10px 4px;
}
.nav-btn {
  display: flex; align-items: center; gap: 9px; width: 100%; text-align: left;
  padding: 7px 10px; border-radius: 4px; border: 1px solid transparent;
  background: transparent; color: var(--text-muted); cursor: pointer; font-weight: 500;
  position: relative;
}
.nav-btn:hover { background: var(--bg-hover); color: var(--text); }
.nav-btn.active { background: var(--bg-elevated); color: var(--text); border-color: var(--border); }
.nav-btn.active::before {
  content: ""; position: absolute; left: -1px; top: 5px; bottom: 5px; width: 2px;
  background: var(--accent); border-radius: 1px;
}
.nav-btn svg { flex-shrink: 0; opacity: 0.85; }
.sidebar-footer {
  margin-top: auto; padding: 10px 8px 4px; border-top: 1px solid var(--border);
  font-family: var(--mono); font-size: 11px; color: var(--text-dim);
}

.main { overflow-y: auto; padding: 18px 22px 32px; min-width: 0; }
.view { display: none; max-width: 1280px; margin: 0 auto; min-width: 0; }
.view.active { display: block; }

.page-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.page-head h2 { margin: 0; font-size: 16px; font-weight: 600; letter-spacing: -0.01em; }
.page-head .desc { color: var(--text-muted); font-size: 12.5px; margin-top: 2px; }

/* Panels & forms */
.panel {
  background: var(--bg-panel); border: 1px solid var(--border); border-radius: 5px;
  padding: 14px; margin-bottom: 14px; min-width: 0;
}
.panel-head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding-bottom: 10px; margin-bottom: 12px; border-bottom: 1px solid var(--border);
  font-weight: 600; font-size: 13px;
}

.dropzone {
  border: 1px dashed var(--border-strong); border-radius: 5px; background: var(--bg-input);
  padding: 18px 16px; text-align: center; transition: border-color 0.12s, background 0.12s;
  cursor: pointer;
}
.dropzone:hover, .dropzone.dragover { border-color: var(--accent); background: rgba(47, 111, 235, 0.07); }
.dropzone-title { font-weight: 600; color: var(--text); margin-bottom: 4px; }
.dropzone-sub { font-size: 12px; color: var(--text-muted); }
.dropzone-file {
  margin-top: 8px; display: inline-flex; align-items: center; gap: 6px;
  font-family: var(--mono); font-size: 12px; color: var(--info);
  background: var(--info-bg); border: 1px solid rgba(88, 166, 255, 0.3);
  padding: 3px 8px; border-radius: 4px;
}

.form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 10px; margin-top: 12px; }
.field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.field label { font-size: 11.5px; color: var(--text-muted); font-weight: 500; }
.input, .select, .textarea {
  background: var(--bg-input); border: 1px solid var(--border); border-radius: 4px;
  padding: 6px 10px; height: 32px; outline: none; width: 100%; max-width: 100%;
  transition: border-color 0.12s ease, box-shadow 0.12s ease;
}
.input:hover, .select:hover, .textarea:hover { border-color: var(--border-strong); }
.select {
  cursor: pointer;
  text-overflow: ellipsis; overflow: hidden; white-space: nowrap;
}
.select option { background: #14171b; color: #e6eaf0; }
.textarea { height: auto; min-height: 68px; resize: vertical; font-family: var(--sans); line-height: 1.5; }
.input:focus, .select:focus, .textarea:focus {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px rgba(47, 111, 235, 0.16);
}
.mono { font-family: var(--mono); font-variant-numeric: tabular-nums; }

.check-row { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin-top: 11px; }
.check-lbl { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text-muted); cursor: pointer; user-select: none; }
.check-lbl input { accent-color: var(--accent); margin: 0; }

/* Buttons — crisp, flat, zero AI look */
.btn-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 12px; }
.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  height: 31px; padding: 0 12px; border-radius: 4px; font-weight: 500; font-size: 12.5px;
  cursor: pointer; border: 1px solid var(--border-strong); background: var(--bg-elevated);
  color: var(--text); white-space: nowrap;
}
.btn:hover:not(:disabled) { background: var(--bg-hover); border-color: #4a5566; }
.btn:disabled { opacity: 0.45; cursor: not-allowed; }
.btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
.btn-primary:hover:not(:disabled) { background: var(--accent-hover); border-color: var(--accent-hover); }
.btn-danger { background: rgba(220, 70, 70, 0.16); border-color: rgba(220, 70, 70, 0.45); color: #f87171; }
.btn-danger:hover:not(:disabled) { background: rgba(220, 70, 70, 0.28); }
.btn-sm { height: 26px; padding: 0 9px; font-size: 12px; }

/* Badges & KPI strip */
.badge {
  display: inline-flex; align-items: center; padding: 2px 7px; border-radius: 3px;
  font-family: var(--mono); font-size: 11px; font-weight: 600; text-transform: uppercase;
  border: 1px solid transparent;
}
.badge-pass { background: var(--pass-bg); color: #4ade80; border-color: rgba(46, 160, 67, 0.35); }
.badge-fail, .badge-error, .badge-regression_fail { background: var(--fail-bg); color: #f87171; border-color: rgba(220, 70, 70, 0.35); }
.badge-warning { background: var(--warn-bg); color: #fbbf24; border-color: rgba(210, 153, 34, 0.35); }
.badge-waived { background: var(--waived-bg); color: #2dd4bf; border-color: rgba(20, 184, 166, 0.35); }
.badge-not_checked, .badge-incomplete { background: rgba(139, 149, 165, 0.15); color: #cbd5e1; border-color: rgba(139, 149, 165, 0.3); }
.badge-info { background: var(--info-bg); color: var(--info); border-color: rgba(88, 166, 255, 0.3); }

.kpi-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr)); gap: 8px; margin-bottom: 12px; }
.kpi-card { background: var(--bg-panel); border: 1px solid var(--border); border-radius: 4px; padding: 10px 12px; }
.kpi-card .k-lbl { font-size: 11px; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.04em; }
.kpi-card .k-val { font-family: var(--mono); font-variant-numeric: tabular-nums; font-size: 19px; font-weight: 700; margin-top: 3px; }
.kpi-card .k-sub { font-size: 11.5px; color: var(--text-dim); margin-top: 2px; }

/* Tables */
.table-wrap { border: 1px solid var(--border); border-radius: 5px; overflow-x: auto; overflow-y: auto; max-width: 100%; background: var(--bg-panel); margin-bottom: 12px; }
table { width: 100%; min-width: 560px; border-collapse: collapse; font-size: 12.5px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
th { background: var(--bg-sidebar); color: var(--text-muted); font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.04em; position: sticky; top: 0; }
tr:last-child td { border-bottom: none; }
tbody tr.clickable { cursor: pointer; }
tbody tr.clickable:hover { background: var(--bg-hover); }
code {
  font-family: var(--mono); font-size: 11.5px; background: var(--bg-input);
  border: 1px solid var(--border); border-radius: 3px; padding: 1px 4px;
}
pre.code-box {
  background: #0c0f13; border: 1px solid var(--border); border-radius: 5px;
  padding: 12px 14px; font-family: var(--mono); font-size: 11.5px; line-height: 1.55;
  overflow-y: auto; overflow-x: hidden; max-height: 380px; margin: 0; color: #cbd5e1;
  white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-word;
}

.filter-bar {
  display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
  margin-bottom: 10px;
}
.filter-bar .select { width: auto; min-width: 140px; height: 29px; padding: 3px 10px; }
.filter-bar .input { flex: 1; min-width: 180px; height: 29px; padding: 3px 8px; }

.alert-banner {
  padding: 9px 12px; border-radius: 4px; margin-bottom: 12px; font-size: 12.5px;
  border: 1px solid rgba(220, 70, 70, 0.45); background: var(--fail-bg); color: #fca5a5;
  display: none;
}
.alert-banner.show { display: block; }

.confirm-bar {
  display: none; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 10px 12px; margin-top: 10px; border-radius: 4px;
  background: var(--warn-bg); border: 1px solid rgba(210, 153, 34, 0.45); color: #fde68a;
}
.confirm-bar.show { display: flex; }

.split-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.catalog-split { display: grid; grid-template-columns: 300px 1fr; gap: 12px; align-items: start; }
@media (max-width: 960px) {
  .workspace { grid-template-columns: 1fr; grid-template-rows: auto 1fr; }
  .sidebar {
    flex-direction: row; flex-wrap: wrap; align-items: center; gap: 4px;
    padding: 7px 10px; border-right: none; border-bottom: 1px solid var(--border);
    overflow-x: auto;
  }
  .nav-section-label, .sidebar-footer { display: none; }
  .nav-btn { width: auto; flex: 0 0 auto; white-space: nowrap; padding: 5px 9px; font-size: 12px; }
  .nav-btn.active::before { left: 6px; right: 6px; top: auto; bottom: -1px; width: auto; height: 2px; }
  .main { padding: 14px 14px 28px; }
  .form-grid { grid-template-columns: 1fr; }
  .form-grid .field { grid-column: auto !important; }
  .split-2, .catalog-split { grid-template-columns: 1fr; }
}

.profile-item {
  padding: 8px 10px; border-bottom: 1px solid var(--border); cursor: pointer;
}
.profile-item:last-child { border-bottom: none; }
.profile-item:hover { background: var(--bg-hover); }
.profile-item.active { background: var(--bg-elevated); border-left: 2px solid var(--accent); padding-left: 8px; }

.thumbs-strip { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 12px; }
.thumb-item { background: var(--bg-input); border: 1px solid var(--border); border-radius: 4px; padding: 6px; width: 196px; }
.thumb-item img { width: 100%; height: auto; display: block; border-radius: 2px; }
.thumb-item .cap { font-family: var(--mono); font-size: 11px; color: var(--text-muted); margin-top: 5px; }

.vdiff-stage { position: relative; width: 100%; aspect-ratio: 4/3; background: #000; border: 1px solid var(--border); border-radius: 4px; overflow: hidden; }
.vdiff-stage img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }

.toast {
  position: fixed; right: 18px; bottom: 18px; padding: 8px 14px; border-radius: 4px;
  background: var(--bg-elevated); border: 1px solid var(--border-strong); color: var(--text);
  font-size: 12.5px; box-shadow: 0 8px 24px rgba(0,0,0,0.45); display: none; z-index: 90;
}
.toast.ok { border-color: var(--pass); }
.toast.err { border-color: var(--fail); }

.hidden { display: none !important; }
"""


def render_workbench_html(
    *,
    version: str,
    workspace_dir: str,
    supported_extensions: list[str],
) -> str:
    """Render the self-contained BlendGate Studio Workbench HTML application."""
    ext_accept = ",".join(supported_extensions)
    ext_display = " ".join(supported_extensions)
    boot_json = (
        json.dumps(
            {
                "version": version,
                "workspaceDir": workspace_dir,
                "supportedExtensions": supported_extensions,
                "vlmDefaults": DEFAULT_VLM_MODELS,
                "vlmModels": {k: list(v) for k, v in RECOMMENDED_VLM_MODELS.items()},
            },
            ensure_ascii=False,
        )
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>BlendGate Studio Workbench</title>
<style>{_WORKBENCH_CSS}</style>
</head>
<body>
<div class="shell">
  <!-- Top Command Bar -->
  <header class="topbar">
    <div class="brand">
      <span class="brand-mark">BG</span>
      <span>BlendGate</span>
      <span class="brand-ver">v{html.escape(version)}</span>
    </div>

    <div class="cmd-search-wrap">
      <svg class="cmd-search-ico" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
      <input id="global-search" class="cmd-search-input" type="text" placeholder="Search 55 rules, 14 profiles, or tools..." data-i18n-ph="global_search_ph" autocomplete="off" />
      <span class="cmd-search-kbd">/</span>
      <div id="global-search-results" class="cmd-results"></div>
    </div>

    <div class="topbar-right">
      <button id="btn-top-doctor" type="button" class="status-chip" title="Check Blender & runtime status">
        <span id="top-doctor-dot" class="dot"></span>
        <span id="top-doctor-label">Checking runtime...</span>
      </button>
      <div class="seg" role="group" aria-label="Language">
        <button id="btn-lang-en" type="button" class="active">EN</button>
        <button id="btn-lang-zh" type="button">中文</button>
      </div>
    </div>
  </header>

  <div class="workspace">
    <!-- Left Navigation Rail -->
    <nav class="sidebar" aria-label="Workbench navigation">
      <div class="nav-section-label" data-i18n="nav_audit">Quality Gate</div>
      <button id="nav-scan" type="button" class="nav-btn active" data-view="scan">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><path d="m9 15 2 2 4-4"/></svg>
        <span data-i18n="nav_scan">Single Asset</span>
      </button>
      <button id="nav-batch" type="button" class="nav-btn" data-view="batch">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
        <span data-i18n="nav_batch">Batch Folder</span>
      </button>

      <div class="nav-section-label" data-i18n="nav_workflow">Workflow</div>
      <button id="nav-repair" type="button" class="nav-btn" data-view="repair">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>
        <span data-i18n="nav_repair">Safe Repair</span>
      </button>
      <button id="nav-compare" type="button" class="nav-btn" data-view="compare">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="3" width="7" height="18" rx="1"/><rect x="14" y="3" width="7" height="18" rx="1"/></svg>
        <span data-i18n="nav_compare">Version Diff</span>
      </button>

      <div class="nav-section-label" data-i18n="nav_reference">Reference &amp; Tools</div>
      <button id="nav-catalog" type="button" class="nav-btn" data-view="catalog">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
        <span data-i18n="nav_catalog">Profiles &amp; Rules</span>
      </button>
      <button id="nav-tools" type="button" class="nav-btn" data-view="tools">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
        <span data-i18n="nav_tools">Visual Judge &amp; Tools</span>
      </button>

      <div class="sidebar-footer">
        <div id="sidebar-counts">55 rules · 14 profiles</div>
        <div style="margin-top:3px" data-i18n="sidebar_offline">Offline-first local API</div>
      </div>
    </nav>

    <!-- Main Workbench Canvas -->
    <main class="main">

      <!-- VIEW 1: SINGLE ASSET SCAN -->
      <section id="view-scan" class="view active">
        <div class="page-head">
          <div>
            <h2 data-i18n="scan_title">Single Asset Quality Gate</h2>
            <div class="desc" data-i18n="scan_desc">Drag and drop a 3D file or enter a local path to run deterministic read-only inspection.</div>
          </div>
        </div>

        <div id="scan-error" class="alert-banner"></div>

        <div class="panel">
          <div id="scan-dropzone" class="dropzone">
            <div class="dropzone-title" data-i18n="scan_drop_title">Drop 3D asset here, or click to browse</div>
            <div class="dropzone-sub mono">{html.escape(ext_display)}</div>
            <div id="scan-file-pill" class="dropzone-file hidden"></div>
            <input id="scan-file-input" type="file" accept="{html.escape(ext_accept)}" class="hidden" />
          </div>

          <div class="form-grid">
            <div class="field" style="grid-column: span 2;">
              <label for="scan-path-input" data-i18n="lbl_local_path">Or Local File Path</label>
              <input id="scan-path-input" class="input mono" type="text" placeholder="D:/project/assets/SM_Crate.blend or .glb / .usdc / .ply / .spz" />
            </div>
            <div class="field">
              <label for="scan-profile" data-i18n="lbl_profile">Policy Profile</label>
              <select id="scan-profile" class="select"></select>
            </div>
            <div class="field">
              <label for="scan-fail-on" data-i18n="lbl_fail_on">Fail Threshold</label>
              <select id="scan-fail-on" class="select">
                <option value="" data-i18n="opt_policy_default">Policy Default</option>
                <option value="error">error</option>
                <option value="warning">warning</option>
              </select>
            </div>
            <div class="field">
              <label for="scan-rules-dir" data-i18n="lbl_rules_dir">Custom Rules Dir (optional)</label>
              <input id="scan-rules-dir" class="input mono" type="text" placeholder="./qa_rules" />
            </div>
          </div>

          <div class="check-row">
            <label class="check-lbl"><input id="scan-render-thumbs" type="checkbox" /> <span data-i18n="chk_thumbs">Render Evidence Thumbnails</span></label>
            <label class="check-lbl"><input id="scan-turntable" type="checkbox" /> <span data-i18n="chk_4view">4-View Turntable</span></label>
          </div>

          <div class="btn-bar">
            <button id="btn-scan-run" type="button" class="btn btn-primary" data-i18n="btn_run_scan">Run Scan</button>
            <button id="btn-scan-browse" type="button" class="btn" data-i18n="btn_browse_file">Browse File</button>
            <button id="btn-scan-demo-glb" type="button" class="btn" data-i18n="btn_demo_glb">Try Broken .glb Demo</button>
            <button id="btn-scan-demo-spz" type="button" class="btn" data-i18n="btn_demo_spz">Try 3DGS .spz Demo</button>
            <button id="btn-scan-clear" type="button" class="btn" data-i18n="btn_clear">Clear</button>
          </div>
        </div>

        <div id="scan-results" class="hidden">
          <div id="scan-kpis" class="kpi-strip"></div>

          <div class="panel">
            <div class="panel-head">
              <span data-i18n="lbl_exports_actions">Export &amp; Downstream Actions</span>
              <span id="scan-meta-line" class="mono" style="font-size:11.5px;color:var(--text-muted)"></span>
            </div>
            <div class="btn-bar" style="margin-top:0">
              <button id="btn-scan-dl-json" type="button" class="btn btn-sm" data-i18n="btn_dl_json">Download JSON</button>
              <button id="btn-scan-dl-html" type="button" class="btn btn-sm" data-i18n="btn_dl_html">Download HTML Report</button>
              <button id="btn-scan-dl-sarif" type="button" class="btn btn-sm" data-i18n="btn_dl_sarif">Download SARIF</button>
              <button id="btn-scan-dl-badge" type="button" class="btn btn-sm" data-i18n="btn_dl_badge">Download SVG Badge</button>
              <button id="btn-scan-pr-md" type="button" class="btn btn-sm" data-i18n="btn_pr_md">PR Markdown</button>
              <button id="btn-scan-baseline" type="button" class="btn btn-sm" data-i18n="btn_create_baseline">Create Baseline JSON</button>
              <button id="btn-scan-to-repair" type="button" class="btn btn-sm" data-i18n="btn_open_repair">Open in Safe Repair</button>
            </div>
            <div id="scan-pr-drawer" class="hidden" style="margin-top:10px">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
                <span style="font-size:12px;color:var(--text-muted)" data-i18n="lbl_pr_preview">PR / MR Markdown Preview</span>
                <button id="btn-scan-pr-copy" type="button" class="btn btn-sm" data-i18n="btn_copy">Copy</button>
              </div>
              <pre id="scan-pr-text" class="code-box"></pre>
            </div>
          </div>

          <div id="scan-thumbs-panel" class="panel hidden">
            <div class="panel-head"><span data-i18n="lbl_thumbs">Rendered Evidence Views</span></div>
            <div id="scan-thumbs-strip" class="thumbs-strip"></div>
          </div>

          <div class="panel">
            <div class="panel-head">
              <span><span data-i18n="lbl_findings">Findings</span> (<span id="scan-finding-count" class="mono">0</span>)</span>
            </div>
            <div class="filter-bar">
              <select id="scan-flt-sev" class="select">
                <option value="" data-i18n="opt_all_sev">All Severities</option>
                <option value="error" data-i18n="opt_error">Error</option>
                <option value="warning" data-i18n="opt_warning">Warning</option>
                <option value="waived" data-i18n="opt_waived">Waived</option>
                <option value="not_checked" data-i18n="opt_not_checked">Not Checked</option>
                <option value="info" data-i18n="opt_info">Info</option>
              </select>
              <select id="scan-flt-rule" class="select"><option value="" data-i18n="opt_all_rules">All Rules</option></select>
              <input id="scan-flt-search" class="input" type="text" placeholder="Filter findings by object, rule, or message..." data-i18n-ph="ph_scan_flt" />
            </div>
            <div class="table-wrap" style="margin-bottom:0">
              <table>
                <thead><tr>
                  <th style="width:95px" data-i18n="th_status">Status</th>
                  <th style="width:170px" data-i18n="th_object">Object</th>
                  <th style="width:185px" data-i18n="th_rule_id">Rule ID</th>
                  <th data-i18n="th_summary_hint">Summary &amp; Fix Hint</th>
                  <th style="width:170px" data-i18n="th_observed">Observed</th>
                </tr></thead>
                <tbody id="scan-findings-tbody"></tbody>
              </table>
            </div>
          </div>

          <div class="panel">
            <div class="panel-head"><span data-i18n="lbl_inventory">Object Inventory</span></div>
            <div class="table-wrap" style="margin-bottom:0">
              <table>
                <thead><tr>
                  <th data-i18n="th_name">Name</th><th data-i18n="th_type">Type</th><th data-i18n="th_triangles">Triangles</th><th data-i18n="th_vertices">Vertices</th><th data-i18n="th_uv_layers">UV Layers</th><th data-i18n="th_mat_slots">Material Slots</th><th data-i18n="th_textures">Textures</th>
                </tr></thead>
                <tbody id="scan-inventory-tbody"></tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      <!-- VIEW 2: BATCH AUDIT -->
      <section id="view-batch" class="view">
        <div class="page-head">
          <div>
            <h2 data-i18n="batch_title">Batch Directory Audit</h2>
            <div class="desc" data-i18n="batch_desc">Audit a folder or multiple dropped 3D files using Warm Pool, SQLite incremental cache, and Git diff filtering.</div>
          </div>
        </div>

        <div id="batch-error" class="alert-banner"></div>

        <div class="panel">
          <div id="batch-dropzone" class="dropzone">
            <div class="dropzone-title" data-i18n="batch_drop_title">Drop multiple 3D assets here, or choose files / folder below</div>
            <div class="dropzone-sub" data-i18n="batch_drop_sub">Supports multi-format batches (.blend, .glb, .gltf, .fbx, .usd*, .ply, .spz)</div>
            <div id="batch-files-pill" class="dropzone-file hidden"></div>
            <input id="batch-files-input" type="file" multiple accept="{html.escape(ext_accept)}" class="hidden" />
            <input id="batch-folder-input" type="file" webkitdirectory directory multiple class="hidden" />
          </div>

          <div class="form-grid">
            <div class="field" style="grid-column: span 2;">
              <label for="batch-dir-input" data-i18n="lbl_local_dir">Or Local Directory Path</label>
              <input id="batch-dir-input" class="input mono" type="text" placeholder="D:/studio/project/Assets" />
            </div>
            <div class="field">
              <label for="batch-profile" data-i18n="lbl_profile">Policy Profile</label>
              <select id="batch-profile" class="select"></select>
            </div>
            <div class="field">
              <label for="batch-workers" data-i18n="lbl_workers">Workers</label>
              <select id="batch-workers" class="select">
                <option value="1">1 (Warm Pool)</option>
                <option value="2">2 Parallel</option>
                <option value="4">4 Parallel</option>
              </select>
            </div>
            <div class="field">
              <label for="batch-changed-since" data-i18n="lbl_git_ref">Git Changed Since (optional)</label>
              <input id="batch-changed-since" class="input mono" type="text" placeholder="origin/main or HEAD~1" />
            </div>
          </div>

          <div class="check-row">
            <label class="check-lbl"><input id="batch-incremental" type="checkbox" checked /> <span data-i18n="chk_incremental">SQLite Incremental Cache</span></label>
            <label class="check-lbl"><input id="batch-staged" type="checkbox" /> <span data-i18n="chk_staged">Git Staged Only</span></label>
            <label class="check-lbl"><input id="batch-fail-fast" type="checkbox" /> <span data-i18n="chk_fail_fast">Fail Fast</span></label>
            <label class="check-lbl"><input id="batch-thumbs" type="checkbox" /> <span data-i18n="chk_thumbs">Render Thumbnails</span></label>
          </div>

          <div class="btn-bar">
            <button id="btn-batch-run" type="button" class="btn btn-primary" data-i18n="btn_run_batch">Run Batch Audit</button>
            <button id="btn-batch-browse-files" type="button" class="btn" data-i18n="btn_select_files">Select Files</button>
            <button id="btn-batch-browse-dir" type="button" class="btn" data-i18n="btn_select_folder">Select Folder</button>
            <button id="btn-batch-clear" type="button" class="btn" data-i18n="btn_clear">Clear</button>
          </div>
        </div>

        <div id="batch-results" class="hidden">
          <div id="batch-kpis" class="kpi-strip"></div>

          <div class="panel">
            <div class="panel-head"><span data-i18n="lbl_batch_exports">Batch Delivery Exports</span></div>
            <div class="btn-bar" style="margin-top:0">
              <button id="btn-batch-dl-json" type="button" class="btn btn-sm" data-i18n="btn_dl_json">Download JSON</button>
              <button id="btn-batch-dl-html" type="button" class="btn btn-sm" data-i18n="btn_dl_html">Download HTML Report</button>
              <button id="btn-batch-dl-sarif" type="button" class="btn btn-sm" data-i18n="btn_dl_sarif">Download SARIF</button>
              <button id="btn-batch-dl-badge" type="button" class="btn btn-sm" data-i18n="btn_dl_badge">Download SVG Badge</button>
              <button id="btn-batch-pr-md" type="button" class="btn btn-sm" data-i18n="btn_pr_md">PR Markdown</button>
            </div>
            <div id="batch-pr-drawer" class="hidden" style="margin-top:10px">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
                <span style="font-size:12px;color:var(--text-muted)" data-i18n="lbl_pr_preview">PR / MR Markdown Preview</span>
                <button id="btn-batch-pr-copy" type="button" class="btn btn-sm" data-i18n="btn_copy">Copy</button>
              </div>
              <pre id="batch-pr-text" class="code-box"></pre>
            </div>
          </div>

          <div class="panel">
            <div class="panel-head"><span data-i18n="lbl_audited_assets">Audited Assets (click row to inspect findings)</span></div>
            <div class="filter-bar">
              <select id="batch-flt-status" class="select">
                <option value="" data-i18n="opt_all_statuses">All Statuses</option>
                <option value="pass" data-i18n="opt_pass">Pass</option>
                <option value="fail" data-i18n="opt_fail">Fail</option>
                <option value="incomplete" data-i18n="opt_incomplete">Incomplete</option>
                <option value="error" data-i18n="opt_error">Error</option>
              </select>
              <input id="batch-flt-search" class="input" type="text" placeholder="Search asset filename or policy..." data-i18n-ph="ph_batch_flt" />
            </div>
            <div class="table-wrap" style="margin-bottom:0">
              <table>
                <thead><tr>
                  <th data-i18n="th_asset">Asset</th><th data-i18n="th_status">Status</th><th data-i18n="th_score">Score</th><th data-i18n="th_policy">Policy</th><th data-i18n="th_errors">Errors</th><th data-i18n="th_warnings">Warnings</th><th data-i18n="th_vram">VRAM</th><th data-i18n="th_duration">Duration</th>
                </tr></thead>
                <tbody id="batch-assets-tbody"></tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      <!-- VIEW 3: SAFE REPAIR -->
      <section id="view-repair" class="view">
        <div class="page-head">
          <div>
            <h2 data-i18n="repair_title">Safe R2 Repair Studio</h2>
            <div class="desc" data-i18n="repair_desc">Preview deterministic low-risk R2 auto-repairs (scale, normals, N-gons, skin weights, slots, colorspace) before applying with mandatory backup.</div>
          </div>
        </div>

        <div id="repair-error" class="alert-banner"></div>

        <div class="panel">
          <div id="repair-dropzone" class="dropzone">
            <div class="dropzone-title" data-i18n="repair_drop_title">Drop a .blend file here, or click to browse</div>
            <div class="dropzone-sub" data-i18n="repair_drop_sub">.blend source files only — dry-run plan never modifies your file</div>
            <div id="repair-file-pill" class="dropzone-file hidden"></div>
            <input id="repair-file-input" type="file" accept=".blend" class="hidden" />
          </div>

          <div class="form-grid">
            <div class="field" style="grid-column: span 2;">
              <label for="repair-path-input" data-i18n="lbl_local_blend">Or Local .blend Path</label>
              <input id="repair-path-input" class="input mono" type="text" placeholder="D:/project/assets/SM_Prop.blend" />
            </div>
            <div class="field">
              <label for="repair-profile" data-i18n="lbl_profile">Policy Profile</label>
              <select id="repair-profile" class="select"></select>
            </div>
          </div>

          <div class="btn-bar">
            <button id="btn-repair-plan" type="button" class="btn btn-primary" data-i18n="btn_preview_plan">Preview Repair Plan (Dry-Run)</button>
            <button id="btn-repair-browse" type="button" class="btn" data-i18n="btn_browse_blend">Browse .blend</button>
            <button id="btn-repair-demo-blend" type="button" class="btn" data-i18n="btn_demo_blend">Try Broken .blend Demo</button>
            <button id="btn-repair-apply-ask" type="button" class="btn btn-danger" disabled data-i18n="btn_apply_r2">Apply Approved R2 Repairs</button>
            <button id="btn-repair-clear" type="button" class="btn" data-i18n="btn_clear">Clear</button>
          </div>

          <div id="repair-confirm-bar" class="confirm-bar">
            <span data-i18n="repair_confirm_msg">A timestamped backup will be created automatically before applying R2 repairs and re-scanning. Proceed?</span>
            <div style="display:flex;gap:8px">
              <button id="btn-repair-apply-confirm" type="button" class="btn btn-danger btn-sm" data-i18n="btn_confirm_apply">Confirm &amp; Apply</button>
              <button id="btn-repair-apply-cancel" type="button" class="btn btn-sm" data-i18n="btn_cancel">Cancel</button>
            </div>
          </div>
        </div>

        <div id="repair-plan-box" class="hidden">
          <div id="repair-kpis" class="kpi-strip"></div>
          <div class="panel">
            <div class="panel-head"><span data-i18n="lbl_repair_proposals">Proposed Actions (R2 Auto-Fixable vs R3 Manual)</span></div>
            <div class="table-wrap" style="margin-bottom:0">
              <table>
                <thead><tr><th data-i18n="th_risk">Risk</th><th data-i18n="th_action">Action</th><th data-i18n="th_object">Object</th><th data-i18n="th_rule_id">Rule ID</th><th data-i18n="th_desc">Description</th></tr></thead>
                <tbody id="repair-plan-tbody"></tbody>
              </table>
            </div>
          </div>
        </div>

        <div id="repair-apply-box" class="panel hidden">
          <div class="panel-head">
            <span data-i18n="lbl_repair_outcome">Post-Repair Verification Outcome</span>
            <span id="repair-outcome-badge"></span>
          </div>
          <div id="repair-outcome-summary" style="margin-bottom:10px"></div>
          <div class="btn-bar" style="margin-top:0">
            <button id="btn-repair-dl-file" type="button" class="btn btn-primary btn-sm" data-i18n="btn_dl_repaired">Download Repaired .blend</button>
            <button id="btn-repair-dl-html" type="button" class="btn btn-sm" data-i18n="btn_dl_post_html">Download Post-Scan HTML</button>
          </div>
        </div>
      </section>

      <!-- VIEW 4: VERSION DIFF -->
      <section id="view-compare" class="view">
        <div class="page-head">
          <div>
            <h2 data-i18n="cmp_title">Version Regression Diff (v1 vs v2)</h2>
            <div class="desc" data-i18n="cmp_desc">Compare a revised asset (v2) against an approved baseline JSON — or directly drop two 3D models (v1 &amp; v2).</div>
          </div>
        </div>

        <div id="cmp-error" class="alert-banner"></div>

        <div class="panel">
          <div class="split-2">
            <div>
              <div id="cmp-v1-dropzone" class="dropzone">
                <div class="dropzone-title" data-i18n="cmp_v1_drop">Baseline (v1): Drop .json baseline OR v1 3D asset</div>
                <div class="dropzone-sub">.json / .blend / .glb / .fbx / .usd*</div>
                <div id="cmp-v1-pill" class="dropzone-file hidden"></div>
                <input id="cmp-v1-input" type="file" accept=".json,{html.escape(ext_accept)}" class="hidden" />
              </div>
              <div class="field" style="margin-top:8px">
                <label for="cmp-v1-path" data-i18n="lbl_v1_path">v1 Baseline Path</label>
                <input id="cmp-v1-path" class="input mono" type="text" placeholder="D:/project/v1.baseline.json or v1.blend" />
              </div>
            </div>

            <div>
              <div id="cmp-v2-dropzone" class="dropzone">
                <div class="dropzone-title" data-i18n="cmp_v2_drop">Candidate (v2): Drop revised 3D asset</div>
                <div class="dropzone-sub">.blend / .glb / .gltf / .fbx / .usd*</div>
                <div id="cmp-v2-pill" class="dropzone-file hidden"></div>
                <input id="cmp-v2-input" type="file" accept="{html.escape(ext_accept)}" class="hidden" />
              </div>
              <div class="field" style="margin-top:8px">
                <label for="cmp-v2-path" data-i18n="lbl_v2_path">v2 Candidate Path</label>
                <input id="cmp-v2-path" class="input mono" type="text" placeholder="D:/project/v2.blend" />
              </div>
            </div>
          </div>

          <div class="form-grid">
            <div class="field">
              <label for="cmp-profile" data-i18n="lbl_profile">Regression Policy Profile</label>
              <select id="cmp-profile" class="select"></select>
            </div>
          </div>
          <div class="check-row">
            <label class="check-lbl"><input id="cmp-thumbs" type="checkbox" /> <span data-i18n="chk_vdiff">Render Side-by-Side / Overlay Visual Diff</span></label>
          </div>

          <div class="btn-bar">
            <button id="btn-cmp-run" type="button" class="btn btn-primary" data-i18n="btn_run_diff">Run Regression Diff</button>
            <button id="btn-cmp-v1-browse" type="button" class="btn" data-i18n="btn_browse_v1">Browse v1</button>
            <button id="btn-cmp-v2-browse" type="button" class="btn" data-i18n="btn_browse_v2">Browse v2</button>
            <button id="btn-cmp-clear" type="button" class="btn" data-i18n="btn_clear">Clear</button>
          </div>
        </div>

        <div id="cmp-results" class="hidden">
          <div id="cmp-kpis" class="kpi-strip"></div>
          <div class="btn-bar" style="margin-top:0;margin-bottom:12px">
            <button id="btn-cmp-dl-json" type="button" class="btn btn-sm" data-i18n="btn_dl_diff_json">Download Diff JSON</button>
            <button id="btn-cmp-dl-html" type="button" class="btn btn-sm" data-i18n="btn_dl_diff_html">Download Diff HTML</button>
          </div>
          <div id="cmp-vdiff-panel" class="panel hidden">
            <div class="panel-head">
              <span data-i18n="lbl_visual_diff">Visual Diff</span>
              <button id="btn-cmp-toggle-vdiff" type="button" class="btn btn-sm" data-i18n="btn_toggle_overlay">Toggle Overlay Slider</button>
            </div>
            <div id="cmp-vdiff-body"></div>
          </div>
          <div class="panel">
            <div class="panel-head"><span data-i18n="lbl_regressions">Detected Regressions</span></div>
            <div class="table-wrap" style="margin-bottom:0">
              <table>
                <thead><tr><th data-i18n="th_severity">Severity</th><th data-i18n="th_object">Object</th><th data-i18n="th_dimension">Dimension</th><th data-i18n="th_summary">Summary</th><th data-i18n="th_v1">Baseline (v1)</th><th data-i18n="th_v2">Candidate (v2)</th></tr></thead>
                <tbody id="cmp-regs-tbody"></tbody>
              </table>
            </div>
          </div>
          <div class="panel">
            <div class="panel-head"><span data-i18n="lbl_matched_diffs">Matched Object Metric Diffs</span></div>
            <div class="table-wrap" style="margin-bottom:0">
              <table>
                <thead><tr><th data-i18n="th_match">Match</th><th data-i18n="th_triangles">Triangles</th><th data-i18n="th_pivot_shift">Pivot Shift</th><th data-i18n="th_uv_lost">UV Lost</th><th data-i18n="th_tex_changes">Texture Changes</th></tr></thead>
                <tbody id="cmp-objs-tbody"></tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      <!-- VIEW 5: PROFILES & RULES EXPLORER -->
      <section id="view-catalog" class="view">
        <div class="page-head">
          <div>
            <h2 data-i18n="cat_title">Policy Profiles &amp; Rule Catalog</h2>
            <div class="desc" data-i18n="cat_desc">Browse all 14 built-in profiles/packs and instantly search all 55 unified validation rules by format or scope.</div>
          </div>
        </div>

        <div class="catalog-split" style="margin-bottom:14px">
          <div class="panel" style="padding:0;overflow:hidden">
            <div class="panel-head" style="padding:10px 12px;margin:0"><span data-i18n="lbl_builtin_profiles">Built-in Profiles (14)</span></div>
            <div id="profile-list" style="max-height:390px;overflow-y:auto"></div>
          </div>

          <div class="panel">
            <div class="panel-head">
              <span id="profile-detail-title">Select a profile</span>
              <div style="display:flex;gap:6px">
                <button id="btn-profile-use-scan" type="button" class="btn btn-primary btn-sm" data-i18n="btn_use_in_scan">Use in Scan</button>
                <button id="btn-profile-copy-yaml" type="button" class="btn btn-sm" data-i18n="btn_copy_yaml">Copy YAML</button>
                <button id="btn-profile-dl-yaml" type="button" class="btn btn-sm" data-i18n="btn_dl_yaml">Download YAML</button>
              </div>
            </div>
            <div id="profile-detail-meta" class="mono" style="font-size:11.5px;color:var(--text-muted);margin-bottom:8px"></div>
            <pre id="profile-detail-yaml" class="code-box" style="max-height:320px"></pre>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <span><span data-i18n="lbl_rule_registry">Unified Rule Registry</span> (<span id="catalog-rule-count" class="mono">0</span>)</span>
          </div>
          <div class="filter-bar">
            <input id="catalog-search" class="input" type="text" placeholder="Search rules (e.g. vram, ngon, splat, blendshape, rig, uv)..." data-i18n-ph="ph_cat_search" />
            <select id="catalog-flt-format" class="select">
              <option value="" data-i18n="opt_all_formats">All Formats</option>
              <option value="blend">.blend</option>
              <option value="glb">.glb</option>
              <option value="gltf">.gltf</option>
              <option value="fbx">.fbx</option>
              <option value="usd">.usd*</option>
              <option value="ply">.ply (3DGS)</option>
              <option value="spz">.spz (3DGS)</option>
            </select>
            <select id="catalog-flt-scope" class="select">
              <option value="" data-i18n="opt_all_scopes">All Scopes</option>
              <option value="object">object</option>
              <option value="scene">scene</option>
            </select>
          </div>
          <div class="table-wrap" style="margin-bottom:0;max-height:420px">
            <table>
              <thead><tr><th data-i18n="th_rule_id">Rule ID</th><th data-i18n="th_scope">Scope</th><th data-i18n="th_severity">Severity</th><th data-i18n="th_default">Default</th><th data-i18n="th_formats">Formats</th><th data-i18n="th_obj_types">Object Types</th><th data-i18n="th_source">Source</th></tr></thead>
              <tbody id="catalog-rules-tbody"></tbody>
            </table>
          </div>
        </div>
      </section>

      <!-- VIEW 6: VISUAL JUDGE & SYSTEM TOOLS -->
      <section id="view-tools" class="view">
        <div class="page-head">
          <div>
            <h2 data-i18n="tools_title">Visual Judge, Project Init &amp; Runtime Diagnostics</h2>
            <div class="desc" data-i18n="tools_desc">Opt-in Frontier VLM-as-a-Judge 4-view visual rubric, studio .blendgate.yaml generator, and live Blender runtime doctor.</div>
          </div>
        </div>

        <!-- Environment Doctor -->
        <div class="panel">
          <div class="panel-head">
            <span data-i18n="lbl_doctor">Runtime Environment Doctor</span>
            <button id="btn-doctor-refresh" type="button" class="btn btn-sm" data-i18n="btn_refresh_doctor">Run Doctor Check</button>
          </div>
          <div id="doctor-grid" class="kpi-strip" style="margin-bottom:0"></div>
        </div>

        <!-- Opt-In VLM Visual Judge -->
        <div class="panel">
          <div class="panel-head"><span data-i18n="lbl_vlm_judge">Opt-In Frontier VLM Visual Judge (Gen3DEval 4-Axis Rubric)</span></div>
          <div id="judge-error" class="alert-banner"></div>
          <div id="judge-dropzone" class="dropzone" style="padding:13px">
            <div class="dropzone-title" data-i18n="judge_drop_title">Drop 3D asset (or reuse last scanned asset)</div>
            <div id="judge-file-pill" class="dropzone-file hidden"></div>
            <input id="judge-file-input" type="file" accept="{html.escape(ext_accept)}" class="hidden" />
          </div>
          <div class="form-grid" style="grid-template-columns: repeat(3, minmax(0, 1fr));">
            <div class="field">
              <label for="judge-provider" data-i18n="lbl_vlm_provider">VLM Provider</label>
              <select id="judge-provider" class="select">
                <option value="gemini">Google Gemini ({html.escape(DEFAULT_VLM_MODELS["gemini"])})</option>
                <option value="openai">OpenAI / Ollama / vLLM ({html.escape(DEFAULT_VLM_MODELS["openai"])})</option>
                <option value="anthropic">Anthropic Claude ({html.escape(DEFAULT_VLM_MODELS["anthropic"])})</option>
              </select>
            </div>
            <div class="field">
              <label for="judge-model" data-i18n="lbl_vlm_model">Model Override (optional)</label>
              <input id="judge-model" class="input mono" type="text" list="judge-model-presets" placeholder="{html.escape(DEFAULT_VLM_MODELS["gemini"])}" />
              <datalist id="judge-model-presets"></datalist>
            </div>
            <div class="field">
              <label for="judge-effort" data-i18n="lbl_vlm_effort">Reasoning Effort</label>
              <select id="judge-effort" class="select">
                <option value="low">Low (Fast)</option>
                <option value="medium" selected>Medium (Balanced)</option>
                <option value="high">High (Deep)</option>
              </select>
            </div>
          </div>
          <div class="form-grid" style="grid-template-columns: repeat(2, minmax(0, 1fr));">
            <div class="field">
              <label for="judge-base-url" data-i18n="lbl_vlm_base_url">Custom Base URL (Ollama / OpenRouter)</label>
              <input id="judge-base-url" class="input mono" type="text" placeholder="http://localhost:11434/v1" />
            </div>
            <div class="field">
              <label for="judge-api-key" data-i18n="lbl_vlm_api_key">API Key (or use env var)</label>
              <input id="judge-api-key" class="input mono" type="password" placeholder="Optional if env var set" />
            </div>
          </div>
          <div class="form-grid">
            <div class="field" style="grid-column: span 2;">
              <label for="judge-prompt" data-i18n="lbl_vlm_prompt">Target Asset Brief / Prompt (optional)</label>
              <textarea id="judge-prompt" class="textarea" placeholder="e.g. Stylized weathered iron lantern with clean glass panes"></textarea>
            </div>
            <div class="field">
              <label data-i18n="lbl_vlm_ref">Reference Concept Art (optional)</label>
              <button id="btn-judge-ref-browse" type="button" class="btn" data-i18n="btn_attach_concept">Attach Concept Image</button>
              <input id="judge-ref-input" type="file" accept="image/png,image/jpeg,image/webp" class="hidden" />
              <div id="judge-ref-name" class="mono" style="font-size:11px;color:var(--text-muted);margin-top:4px"></div>
            </div>
          </div>
          <div class="btn-bar">
            <button id="btn-judge-dry" type="button" class="btn btn-primary" data-i18n="btn_vlm_dry">Preview VLM Rubric (Dry-Run)</button>
            <button id="btn-judge-browse" type="button" class="btn" data-i18n="btn_browse_file">Browse File</button>
            <button id="btn-judge-live" type="button" class="btn" data-i18n="btn_vlm_live">Run Live VLM Audit</button>
            <button id="btn-judge-clear" type="button" class="btn" data-i18n="btn_clear">Clear</button>
          </div>
          <div id="judge-output-box" class="hidden" style="margin-top:12px">
            <div id="judge-thumbs" class="thumbs-strip"></div>
            <pre id="judge-output-pre" class="code-box"></pre>
          </div>
        </div>

        <!-- .blendgate.yaml Studio Config Generator -->
        <div class="panel">
          <div class="panel-head"><span data-i18n="lbl_init_gen">Studio Project Config Generator (.blendgate.yaml)</span></div>
          <div class="filter-bar">
            <select id="init-preset" class="select">
              <option value="unreal">Unreal Static Prop (unreal)</option>
              <option value="nanite">Unreal 5.5+ Nanite (nanite)</option>
              <option value="unity">Unity Static Prop (unity)</option>
              <option value="godot">Godot 4 Static Prop (godot)</option>
              <option value="ai-3d">AI 3D Intake (ai-3d)</option>
              <option value="web-spatial">WebGPU / Mobile GLB (web-spatial)</option>
              <option value="visionos">Apple visionOS USDZ (visionos)</option>
            </select>
            <button id="btn-init-gen" type="button" class="btn btn-primary btn-sm" data-i18n="btn_gen_cfg">Generate .blendgate.yaml</button>
            <button id="btn-init-copy" type="button" class="btn btn-sm" data-i18n="btn_copy">Copy</button>
            <button id="btn-init-dl" type="button" class="btn btn-sm" data-i18n="btn_dl_cfg">Download .blendgate.yaml</button>
          </div>
          <pre id="init-yaml-pre" class="code-box"></pre>
        </div>
      </section>

    </main>
  </div>
</div>

<div id="toast" class="toast"></div>

<script>
const BOOT = {boot_json};

const I18N = {{
  en: {{
    global_search_ph: "Search 55 rules, 14 profiles, or tools...",
    nav_audit: "Quality Gate", nav_scan: "Single Asset", nav_batch: "Batch Folder",
    nav_workflow: "Workflow", nav_repair: "Safe Repair", nav_compare: "Version Diff",
    nav_reference: "Reference & Tools", nav_catalog: "Profiles & Rules", nav_tools: "Visual Judge & Tools",
    scan_title: "Single Asset Quality Gate",
    scan_desc: "Drag and drop a 3D file or enter a local path to run deterministic read-only inspection.",
    scan_drop_title: "Drop 3D asset here, or click to browse",
    lbl_local_path: "Or Local File Path", lbl_profile: "Policy Profile", lbl_fail_on: "Fail Threshold",
    lbl_rules_dir: "Custom Rules Dir (optional)", chk_thumbs: "Render Evidence Thumbnails", chk_4view: "4-View Turntable",
    btn_run_scan: "Run Scan", btn_browse_file: "Browse File", btn_clear: "Clear",
    btn_demo_glb: "Try Broken .glb Demo", btn_demo_spz: "Try 3DGS .spz Demo", btn_demo_blend: "Try Broken .blend Demo",
    lbl_exports_actions: "Export & Downstream Actions", btn_dl_json: "Download JSON",
    btn_dl_html: "Download HTML Report", btn_dl_sarif: "Download SARIF", btn_dl_badge: "Download SVG Badge", btn_pr_md: "PR Markdown",
    btn_create_baseline: "Create Baseline JSON", btn_open_repair: "Open in Safe Repair",
    lbl_pr_preview: "PR / MR Markdown Preview", btn_copy: "Copy", lbl_thumbs: "Rendered Evidence Views",
    lbl_findings: "Findings", lbl_inventory: "Object Inventory",
    batch_title: "Batch Directory Audit",
    batch_desc: "Audit a folder or multiple dropped 3D files using Warm Pool, SQLite incremental cache, and Git diff filtering.",
    batch_drop_title: "Drop multiple 3D assets here, or choose files / folder below",
    batch_drop_sub: "Supports multi-format batches (.blend, .glb, .gltf, .fbx, .usd*, .ply, .spz)",
    lbl_local_dir: "Or Local Directory Path", lbl_workers: "Workers", lbl_git_ref: "Git Changed Since (optional)",
    chk_incremental: "SQLite Incremental Cache", chk_staged: "Git Staged Only", chk_fail_fast: "Fail Fast",
    btn_run_batch: "Run Batch Audit", btn_select_files: "Select Files", btn_select_folder: "Select Folder",
    lbl_batch_exports: "Batch Delivery Exports", lbl_audited_assets: "Audited Assets (click row to inspect findings)",
    repair_title: "Safe R2 Repair Studio",
    repair_desc: "Preview deterministic low-risk R2 auto-repairs (scale, normals, N-gons, skin weights, slots, colorspace) before applying with mandatory backup.",
    repair_drop_title: "Drop a .blend file here, or click to browse", lbl_local_blend: "Or Local .blend Path",
    btn_preview_plan: "Preview Repair Plan (Dry-Run)", btn_browse_blend: "Browse .blend", btn_apply_r2: "Apply Approved R2 Repairs",
    repair_confirm_msg: "A timestamped backup will be created automatically before applying R2 repairs and re-scanning. Proceed?",
    btn_confirm_apply: "Confirm & Apply", btn_cancel: "Cancel",
    lbl_repair_proposals: "Proposed Actions (R2 Auto-Fixable vs R3 Manual)",
    lbl_repair_outcome: "Post-Repair Verification Outcome", btn_dl_repaired: "Download Repaired .blend", btn_dl_post_html: "Download Post-Scan HTML",
    cmp_title: "Version Regression Diff (v1 vs v2)",
    cmp_desc: "Compare a revised asset (v2) against an approved baseline JSON — or directly drop two 3D models (v1 & v2).",
    cmp_v1_drop: "Baseline (v1): Drop .json baseline OR v1 3D asset", cmp_v2_drop: "Candidate (v2): Drop revised 3D asset",
    chk_vdiff: "Render Side-by-Side / Overlay Visual Diff", btn_run_diff: "Run Regression Diff",
    btn_browse_v1: "Browse v1", btn_browse_v2: "Browse v2", btn_dl_diff_json: "Download Diff JSON", btn_dl_diff_html: "Download Diff HTML",
    lbl_visual_diff: "Visual Diff", lbl_regressions: "Detected Regressions", lbl_matched_diffs: "Matched Object Metric Diffs",
    cat_title: "Policy Profiles & Rule Catalog",
    cat_desc: "Browse all 14 built-in profiles/packs and instantly search all 55 unified validation rules by format or scope.",
    lbl_builtin_profiles: "Built-in Profiles (14)", btn_use_in_scan: "Use in Scan", btn_copy_yaml: "Copy YAML", btn_dl_yaml: "Download YAML",
    lbl_rule_registry: "Unified Rule Registry",
    tools_title: "Visual Judge, Project Init & Runtime Diagnostics",
    tools_desc: "Opt-in Frontier VLM-as-a-Judge 4-view visual rubric, studio .blendgate.yaml generator, and live Blender runtime doctor.",
    lbl_doctor: "Runtime Environment Doctor", btn_refresh_doctor: "Run Doctor Check",
    lbl_vlm_judge: "Opt-In Frontier VLM Visual Judge (Gen3DEval 4-Axis Rubric)",
    judge_drop_title: "Drop 3D asset (or reuse last scanned asset)",
    btn_vlm_dry: "Preview VLM Rubric (Dry-Run)", btn_vlm_live: "Run Live VLM Audit",
    lbl_init_gen: "Studio Project Config Generator (.blendgate.yaml)",
    btn_gen_cfg: "Generate .blendgate.yaml", btn_dl_cfg: "Download .blendgate.yaml",
    sidebar_offline: "Offline-first local API",
    opt_policy_default: "Policy Default", opt_all_sev: "All Severities", opt_error: "Error",
    opt_warning: "Warning", opt_waived: "Waived", opt_not_checked: "Not Checked", opt_info: "Info",
    opt_all_rules: "All Rules", opt_all_statuses: "All Statuses", opt_pass: "Pass", opt_fail: "Fail",
    opt_incomplete: "Incomplete", opt_all_formats: "All Formats", opt_all_scopes: "All Scopes",
    ph_scan_flt: "Filter findings by object, rule, or message...",
    ph_batch_flt: "Search asset filename or policy...",
    ph_cat_search: "Search rules (e.g. vram, ngon, splat, blendshape, rig, uv)...",
    th_status: "Status", th_object: "Object", th_rule_id: "Rule ID", th_summary_hint: "Summary & Fix Hint",
    th_observed: "Observed", th_name: "Name", th_type: "Type", th_triangles: "Triangles",
    th_vertices: "Vertices", th_uv_layers: "UV Layers", th_mat_slots: "Material Slots", th_textures: "Textures",
    th_asset: "Asset", th_score: "Score", th_policy: "Policy", th_errors: "Errors", th_warnings: "Warnings",
    th_vram: "VRAM", th_duration: "Duration", th_risk: "Risk", th_action: "Action", th_desc: "Description",
    th_severity: "Severity", th_dimension: "Dimension", th_summary: "Summary", th_v1: "Baseline (v1)",
    th_v2: "Candidate (v2)", th_match: "Match", th_pivot_shift: "Pivot Shift", th_uv_lost: "UV Lost",
    th_tex_changes: "Texture Changes", th_scope: "Scope", th_default: "Default", th_formats: "Formats",
    th_obj_types: "Object Types", th_source: "Source",
    repair_drop_sub: ".blend source files only — dry-run plan never modifies your file",
    lbl_v1_path: "v1 Baseline Path", lbl_v2_path: "v2 Candidate Path",
    btn_toggle_overlay: "Toggle Overlay Slider",
    lbl_vlm_provider: "VLM Provider", lbl_vlm_model: "Model Override (optional)",
    lbl_vlm_effort: "Reasoning Effort",
    lbl_vlm_base_url: "Custom Base URL (Ollama / OpenRouter)", lbl_vlm_api_key: "API Key (or use env var)",
    lbl_vlm_prompt: "Target Asset Brief / Prompt (optional)", lbl_vlm_ref: "Reference Concept Art (optional)",
    btn_attach_concept: "Attach Concept Image",
    kpi_status: "Status", kpi_score: "Health Score", kpi_score_sub: "0–100 deterministic",
    kpi_err_warn: "Errors / Warnings", kpi_tris: "Triangles", kpi_vram_size: "Est. VRAM / Size",
    kpi_pass_rate: "Pass Rate", kpi_avg_score: "Avg Health Score", kpi_total_vram: "Total Est. VRAM",
    kpi_r2_auto: "R2 Auto-Fixable", kpi_r2_sub: "Safe deterministic repairs",
    kpi_r3_manual: "R3 Manual Only", kpi_r3_sub: "Never auto-mutated",
    kpi_source_file: "Source File", kpi_untouched: "Untouched", kpi_dry_sub: "Dry-run inspection only",
    kpi_regressions: "Regressions", kpi_matched: "Matched Objects", kpi_tri_delta: "Triangle Delta",
    kpi_hash_changed: "Hash Changed", yes: "Yes", no: "No",
    empty_findings_flt: "No findings match the active filter.",
    empty_findings_ok: "Zero findings — asset is fully compliant.",
    empty_inventory: "No inspected objects.",
    empty_batch_flt: "No assets match current filter.",
    empty_repair_plan: "Asset has no repairable or manual defects under this profile.",
    empty_regs: "Zero structural regressions detected.",
    empty_matched: "No matched objects.",
    empty_rules_flt: "No rules match filter.",
    tip_repair_blend_only: "Safe R2 auto-repair only mutates source .blend files",
    err_repair_blend_only: "Safe R2 Repair only supports .blend source files. Export packages (.glb/.fbx/.usd/.ply) are read-only."
  }},
  zh: {{
    global_search_ph: "搜索 55 条规则、14 套策略或工具入口...",
    nav_audit: "质量门禁", nav_scan: "单资产检测", nav_batch: "批量目录验收",
    nav_workflow: "返修与对比", nav_repair: "安全自动修复", nav_compare: "版本回归对比",
    nav_reference: "规范与工具", nav_catalog: "策略与规则库", nav_tools: "视觉评审与工具",
    scan_title: "单资产质量门禁检测",
    scan_desc: "直接拖入 3D 资产文件或输入本地路径，运行确定性只读质量检测。",
    scan_drop_title: "拖拽 3D 文件到此处，或点击选择文件",
    lbl_local_path: "或输入本地文件路径", lbl_profile: "质检策略", lbl_fail_on: "阻断阈值",
    lbl_rules_dir: "自定义规则目录（可选）", chk_thumbs: "渲染多视角证据图", chk_4view: "四视角转盘渲染",
    btn_run_scan: "开始检测", btn_browse_file: "浏览文件", btn_clear: "清空",
    btn_demo_glb: "体验坏模型 (.glb)", btn_demo_spz: "体验 3DGS 示例 (.spz)", btn_demo_blend: "体验可修复示例 (.blend)",
    lbl_exports_actions: "报告导出与后续操作", btn_dl_json: "下载 JSON",
    btn_dl_html: "下载 HTML 验收单", btn_dl_sarif: "下载 SARIF", btn_dl_badge: "下载 SVG 徽章", btn_pr_md: "生成 PR 评论",
    btn_create_baseline: "生成基线 JSON", btn_open_repair: "发送到安全修复",
    lbl_pr_preview: "PR / MR Markdown 预览", btn_copy: "复制", lbl_thumbs: "多视角证据缩略图",
    lbl_findings: "检出问题列表", lbl_inventory: "对象清单",
    batch_title: "批量目录资产验收",
    batch_desc: "使用常驻暖池、SQLite 增量缓存与 Git 差量筛选，批量验收整个目录或多文件。",
    batch_drop_title: "拖入多个 3D 文件到此处，或点击下方选择文件/文件夹",
    batch_drop_sub: "支持混合格式批处理 (.blend, .glb, .gltf, .fbx, .usd*, .ply, .spz)",
    lbl_local_dir: "或输入本地目录路径", lbl_workers: "并发工作进程", lbl_git_ref: "Git 差量基准（可选）",
    chk_incremental: "SQLite 增量缓存", chk_staged: "仅扫 Git 暂存区", chk_fail_fast: "遇错即停",
    btn_run_batch: "开始批量验收", btn_select_files: "选择多个文件", btn_select_folder: "选择文件夹",
    lbl_batch_exports: "批量交付报告导出", lbl_audited_assets: "已验收资产（点击行展开问题详情）",
    repair_title: "安全 R2 自动修复工作台",
    repair_desc: "先无损预览低风险 R2 修复计划（缩放、法线、N-gon、蒙皮权重、空材质槽、色彩空间），确认后自动备份再修复。",
    repair_drop_title: "拖入 .blend 文件到此处，或点击浏览", lbl_local_blend: "或输入本地 .blend 路径",
    btn_preview_plan: "预览修复计划（无损）", btn_browse_blend: "浏览 .blend", btn_apply_r2: "执行已授权 R2 修复",
    repair_confirm_msg: "执行前将自动创建带时间戳的原始备份并在修复后重新扫描验证，确认继续？",
    btn_confirm_apply: "确认备份并修复", btn_cancel: "取消",
    lbl_repair_proposals: "修复提案（R2 自动修复 vs R3 人工处理）",
    lbl_repair_outcome: "修复后复检结果", btn_dl_repaired: "下载修复后 .blend", btn_dl_post_html: "下载复检 HTML 报告",
    cmp_title: "版本回归对比 (v1 vs v2)",
    cmp_desc: "将新版资产 (v2) 与基线 JSON 对比 — 也可直接左右拖入两版 3D 模型进行自动对比。",
    cmp_v1_drop: "基线 (v1)：拖入 .json 基线或 v1 3D 模型", cmp_v2_drop: "候选 (v2)：拖入新版 3D 模型",
    chk_vdiff: "渲染并排/叠层视觉对比图", btn_run_diff: "执行回归对比",
    btn_browse_v1: "浏览 v1", btn_browse_v2: "浏览 v2", btn_dl_diff_json: "下载对比 JSON", btn_dl_diff_html: "下载对比 HTML",
    lbl_visual_diff: "视觉对比", lbl_regressions: "检出的结构回归", lbl_matched_diffs: "匹配对象量化差异",
    cat_title: "内置策略与 55 条规则浏览器",
    cat_desc: "浏览全部 14 套内置策略模板，并按格式、作用域实时检索 55 条统一质检规则。",
    lbl_builtin_profiles: "内置策略模板 (14)", btn_use_in_scan: "用于单资产检测", btn_copy_yaml: "复制 YAML", btn_dl_yaml: "下载 YAML",
    lbl_rule_registry: "统一规则注册表",
    tools_title: "视觉评审、项目初始化与环境自检",
    tools_desc: "按需启用前沿 VLM 多视角视觉评审、生成工作室 .blendgate.yaml 配置，以及实时检查 Blender 运行环境。",
    lbl_doctor: "运行环境自检 (Doctor)", btn_refresh_doctor: "刷新环境检查",
    lbl_vlm_judge: "前沿 VLM 多模态视觉评审（Gen3DEval 四维量表）",
    judge_drop_title: "拖入 3D 资产（或默认复用最近一次检测资产）",
    btn_vlm_dry: "预演 VLM 提示词 (Dry-Run)", btn_vlm_live: "执行在线 VLM 评审",
    lbl_init_gen: "工作室配置文件生成器 (.blendgate.yaml)",
    btn_gen_cfg: "生成 .blendgate.yaml", btn_dl_cfg: "下载 .blendgate.yaml",
    sidebar_offline: "离线优先本地工作台",
    opt_policy_default: "遵循策略默认", opt_all_sev: "全部级别", opt_error: "错误 (Error)",
    opt_warning: "警告 (Warning)", opt_waived: "已豁免 (Waived)", opt_not_checked: "未检出 (Not Checked)", opt_info: "提示 (Info)",
    opt_all_rules: "全部规则", opt_all_statuses: "全部状态", opt_pass: "通过 (Pass)", opt_fail: "失败 (Fail)",
    opt_incomplete: "不完整 (Incomplete)", opt_all_formats: "全部格式", opt_all_scopes: "全部作用域",
    ph_scan_flt: "按对象名、规则 ID 或描述过滤问题...",
    ph_batch_flt: "搜索资产文件名或策略...",
    ph_cat_search: "搜索规则（如 vram、ngon、splat、blendshape、rig、uv）...",
    th_status: "状态", th_object: "对象", th_rule_id: "规则 ID", th_summary_hint: "问题描述与修复建议",
    th_observed: "实测值", th_name: "名称", th_type: "类型", th_triangles: "三角面数",
    th_vertices: "顶点数", th_uv_layers: "UV 通道", th_mat_slots: "材质槽", th_textures: "贴图数",
    th_asset: "资产", th_score: "健康分", th_policy: "策略", th_errors: "错误", th_warnings: "警告",
    th_vram: "显存估算", th_duration: "耗时", th_risk: "风险", th_action: "修复动作", th_desc: "说明",
    th_severity: "级别", th_dimension: "维度", th_summary: "摘要", th_v1: "基线 (v1)",
    th_v2: "候选 (v2)", th_match: "匹配对象", th_pivot_shift: "轴心偏移", th_uv_lost: "丢失 UV",
    th_tex_changes: "贴图变更", th_scope: "作用域", th_default: "默认", th_formats: "支持格式",
    th_obj_types: "对象类型", th_source: "来源",
    repair_drop_sub: "仅支持 .blend 源文件 — 预览计划只读不修改原文件",
    lbl_v1_path: "v1 基线路径", lbl_v2_path: "v2 候选路径",
    btn_toggle_overlay: "切换叠层滑块对比",
    lbl_vlm_provider: "VLM 模型提供商", lbl_vlm_model: "模型覆盖（可选）",
    lbl_vlm_effort: "推理思考深度",
    lbl_vlm_base_url: "自定义 Base URL（Ollama / OpenRouter）", lbl_vlm_api_key: "API Key（或读取环境变量）",
    lbl_vlm_prompt: "目标设计说明 / Prompt（可选）", lbl_vlm_ref: "参考概念图（可选）",
    btn_attach_concept: "附加参考概念图",
    kpi_status: "检测状态", kpi_score: "健康分", kpi_score_sub: "0–100 确定性评分",
    kpi_err_warn: "错误 / 警告", kpi_tris: "三角面数", kpi_vram_size: "显存估算 / 体积",
    kpi_pass_rate: "通过率", kpi_avg_score: "平均健康分", kpi_total_vram: "总显存估算",
    kpi_r2_auto: "R2 可自动修复", kpi_r2_sub: "低风险确定性修复",
    kpi_r3_manual: "R3 仅人工处理", kpi_r3_sub: "不会自动修改",
    kpi_source_file: "源文件状态", kpi_untouched: "未修改", kpi_dry_sub: "仅只读预演",
    kpi_regressions: "结构回归数", kpi_matched: "匹配对象数", kpi_tri_delta: "面数变化率",
    kpi_hash_changed: "哈希变更", yes: "是", no: "否",
    empty_findings_flt: "当前筛选条件下无匹配问题。",
    empty_findings_ok: "零问题 — 资产完全符合规范。",
    empty_inventory: "无可检对象。",
    empty_batch_flt: "当前筛选条件下无匹配资产。",
    empty_repair_plan: "当前策略下未检出可修复或需人工处理的问题。",
    empty_regs: "未检出结构回归。",
    empty_matched: "无匹配对象。",
    empty_rules_flt: "当前筛选条件下无匹配规则。",
    tip_repair_blend_only: "安全 R2 自动修复仅支持修改 .blend 源文件",
    err_repair_blend_only: "安全 R2 自动修复仅支持 .blend 源文件，导出包（.glb/.fbx/.usd/.ply）为只读格式。"
  }}
}};

function t(key) {{
  return (I18N[STATE.lang] && I18N[STATE.lang][key]) || I18N.en[key] || key;
}}

const STATE = {{
  lang: "en",
  profiles: [],
  rules: [],
  selectedProfileId: null,
  selectedProfileYaml: "",
  scan: {{ file: null, uploadId: null, assetPath: null, reportId: null, data: null }},
  batch: {{ files: [], reportId: null, data: null }},
  repair: {{ file: null, uploadId: null, assetPath: null, plan: null, repairedArtId: null, postReportId: null }},
  compare: {{ v1File: null, v2File: null, reportId: null, data: null, overlayMode: false }},
  judge: {{ file: null, refFile: null }},
  initYaml: ""
}};

const $ = (id) => document.getElementById(id);
function esc(v) {{
  return String(v == null ? "" : v).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}}

function toast(msg, kind = "ok") {{
  const el = $("toast");
  el.textContent = msg;
  el.className = "toast " + kind;
  el.style.display = "block";
  clearTimeout(toast._t);
  toast._t = setTimeout(() => {{ el.style.display = "none"; }}, 3000);
}}

function showErr(id, msg) {{
  const el = $(id);
  if (!el) return;
  if (!msg) {{ el.textContent = ""; el.classList.remove("show"); }}
  else {{ el.textContent = msg; el.classList.add("show"); }}
}}

async function copyClipboard(text, okMsg = "Copied to clipboard") {{
  try {{
    await navigator.clipboard.writeText(text);
    toast(okMsg, "ok");
  }} catch {{
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    toast(okMsg, "ok");
  }}
}}

function downloadBlob(text, filename, mime = "text/plain;charset=utf-8") {{
  const blob = new Blob([text], {{ type: mime }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}}

async function triggerUrlDownload(url) {{
  try {{
    const resp = await fetch(url);
    if (!resp.ok) {{
      let errMsg = "HTTP " + resp.status;
      try {{
        const data = await resp.json();
        if (data && data.error) errMsg = data.error;
      }} catch {{}}
      toast(errMsg, "err");
      return;
    }}
    const blob = await resp.blob();
    const disp = resp.headers.get("Content-Disposition") || "";
    let filename = "download";
    const utf8Match = disp.match(/filename\\*=UTF-8''([^;\\s]+)/i);
    const asciiMatch = disp.match(/filename="([^"]+)"/i);
    if (utf8Match) {{
      try {{ filename = decodeURIComponent(utf8Match[1]); }} catch {{ filename = utf8Match[1]; }}
    }} else if (asciiMatch) {{
      filename = asciiMatch[1];
    }}
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(objUrl), 1000);
  }} catch (err) {{
    toast("Download failed: " + err.message, "err");
  }}
}}

function readFileAsBase64(file) {{
  return new Promise((resolve, reject) => {{
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Failed to read file: " + file.name));
    reader.readAsDataURL(file);
  }});
}}

async function apiJson(url, opts = {{}}) {{
  const resp = await fetch(url, opts);
  const data = await resp.json().catch(() => ({{ ok: false, error: "HTTP " + resp.status }}));
  if (!resp.ok || data.ok === false) {{
    throw new Error(data.error || ("HTTP " + resp.status));
  }}
  return data;
}}

function updateSidebarCounts() {{
  if (STATE.lang === "zh") {{
    $("sidebar-counts").textContent = `${{STATE.rules.length}} 条规则 · ${{STATE.profiles.length}} 套策略`;
  }} else {{
    $("sidebar-counts").textContent = `${{STATE.rules.length}} rules · ${{STATE.profiles.length}} profiles`;
  }}
}}

function setLang(lang) {{
  STATE.lang = lang === "zh" ? "zh" : "en";
  document.documentElement.lang = STATE.lang;
  $("btn-lang-en").classList.toggle("active", STATE.lang === "en");
  $("btn-lang-zh").classList.toggle("active", STATE.lang === "zh");
  const dict = I18N[STATE.lang] || I18N.en;
  document.querySelectorAll("[data-i18n]").forEach((el) => {{
    const k = el.getAttribute("data-i18n");
    if (dict[k]) el.textContent = dict[k];
  }});
  document.querySelectorAll("[data-i18n-ph]").forEach((el) => {{
    const k = el.getAttribute("data-i18n-ph");
    if (dict[k]) el.setAttribute("placeholder", dict[k]);
  }});
  updateSidebarCounts();
  if (STATE.batch.files.length) {{
    $("batch-files-pill").textContent = STATE.lang === "zh"
      ? `已选 ${{STATE.batch.files.length}} 个文件`
      : `${{STATE.batch.files.length}} file(s) staged`;
  }}
  if (STATE.scan.data) renderScanResults(STATE.scan.data);
  if (STATE.batch.data) renderBatchResults(STATE.batch.data);
  if (STATE.repair.plan) renderRepairPlan(STATE.repair.plan);
  if (STATE.compare.data) renderCompareResults(STATE.compare.data);
  renderRulesTable();
}}

function switchView(viewId) {{
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + viewId));
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === viewId));
}}

function wireDropzone(dzEl, inputEl, onFiles) {{
  dzEl.addEventListener("click", () => inputEl.click());
  dzEl.addEventListener("dragover", (e) => {{ e.preventDefault(); dzEl.classList.add("dragover"); }});
  dzEl.addEventListener("dragleave", () => dzEl.classList.remove("dragover"));
  dzEl.addEventListener("drop", (e) => {{
    e.preventDefault();
    dzEl.classList.remove("dragover");
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {{
      onFiles(Array.from(e.dataTransfer.files));
    }}
  }});
  inputEl.addEventListener("change", () => {{
    if (inputEl.files && inputEl.files.length) {{
      onFiles(Array.from(inputEl.files));
    }}
  }});
}}

function setBusy(btn, busy, label) {{
  if (!btn) return;
  if (busy) {{
    btn.dataset.origText = btn.textContent;
    btn.textContent = label || (STATE.lang === "zh" ? "处理中..." : "Working...");
    btn.disabled = true;
  }} else {{
    const key = btn.getAttribute("data-i18n");
    btn.textContent = (key && t(key)) || btn.dataset.origText || btn.textContent;
    btn.disabled = false;
  }}
}}

/* ---- Initial bootstrap ---- */
async function loadCatalogAndDoctor() {{
  try {{
    const [profRes, rulesRes] = await Promise.all([apiJson("/api/profiles"), apiJson("/api/rules")]);
    STATE.profiles = profRes.profiles || [];
    STATE.rules = rulesRes.rules || [];
    updateSidebarCounts();
    populateProfileSelects();
    renderProfileList();
    renderRulesTable();
    if (STATE.profiles.length) selectProfile(STATE.profiles[0].id);
  }} catch (err) {{
    toast("Failed to load catalog: " + err.message, "err");
  }}
  refreshDoctor(false);
  generateStarterConfig(false);
}}

function populateProfileSelects() {{
  const fillSelect = (selId, includeAuto, defaultVal) => {{
    const sel = $(selId);
    sel.innerHTML = "";
    if (includeAuto) {{
      const autoOpt = document.createElement("option");
      autoOpt.value = "AUTO";
      autoOpt.textContent = "Auto (.blendgate.yaml / default)";
      sel.appendChild(autoOpt);
    }}
    STATE.profiles.forEach((p) => {{
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = `${{p.id}} — ${{p.name}}`;
      sel.appendChild(opt);
    }});
    sel.value = defaultVal;
  }};
  fillSelect("scan-profile", true, "generic-static-prop");
  fillSelect("batch-profile", true, "AUTO");
  fillSelect("repair-profile", false, "unreal-static-prop");
  fillSelect("cmp-profile", false, "generic-static-prop");
}}

/* ---- Global Quick Search ---- */
function updateGlobalSearch() {{
  const q = ($("global-search").value || "").trim().toLowerCase();
  const box = $("global-search-results");
  if (!q) {{ box.classList.remove("open"); box.innerHTML = ""; return; }}

  const items = [];
  const views = [
    {{ kind: "view", id: "scan", label: "Single Asset Scan / 单资产检测" }},
    {{ kind: "view", id: "batch", label: "Batch Directory Audit / 批量目录验收" }},
    {{ kind: "view", id: "repair", label: "Safe R2 Repair Studio / 安全自动修复" }},
    {{ kind: "view", id: "compare", label: "Version Regression Diff / 版本回归对比" }},
    {{ kind: "view", id: "catalog", label: "Profiles & Rules Explorer / 策略与规则库" }},
    {{ kind: "view", id: "tools", label: "VLM Visual Judge & Doctor / 视觉评审与工具" }}
  ];
  views.forEach((v) => {{ if (v.label.toLowerCase().includes(q)) items.push(v); }});
  STATE.profiles.forEach((p) => {{
    if ((p.id + " " + p.name + " " + p.target_engine).toLowerCase().includes(q)) {{
      items.push({{ kind: "profile", id: p.id, label: p.id + " — " + p.name }});
    }}
  }});
  STATE.rules.forEach((r) => {{
    if ((r.rule_id + " " + r.formats.join(" ") + " " + r.scope).toLowerCase().includes(q)) {{
      items.push({{ kind: "rule", id: r.rule_id, label: r.rule_id + " [" + r.formats.join(",") + "]" }});
    }}
  }});

  const top = items.slice(0, 12);
  if (!top.length) {{
    box.innerHTML = `<div class="cmd-item"><span style="color:var(--text-muted)">No matches for "${{esc(q)}}"</span></div>`;
  }} else {{
    box.innerHTML = top.map((it, idx) =>
      `<div class="cmd-item" data-idx="${{idx}}"><span>${{esc(it.label)}}</span><span class="cmd-item-tag">${{esc(it.kind)}}</span></div>`
    ).join("");
    box.querySelectorAll(".cmd-item").forEach((el) => {{
      el.addEventListener("click", () => {{
        const chosen = top[Number(el.dataset.idx)];
        box.classList.remove("open");
        $("global-search").value = "";
        if (chosen.kind === "view") {{
          switchView(chosen.id);
        }} else if (chosen.kind === "profile") {{
          switchView("catalog");
          selectProfile(chosen.id);
        }} else if (chosen.kind === "rule") {{
          switchView("catalog");
          $("catalog-search").value = chosen.id;
          renderRulesTable();
        }}
      }});
    }});
  }}
  box.classList.add("open");
}}

/* ---- VIEW 1: SINGLE ASSET SCAN ---- */
async function runSingleScan() {{
  showErr("scan-error", "");
  const btn = $("btn-scan-run");
  const pathVal = ($("scan-path-input").value || "").trim();
  if (!STATE.scan.file && !STATE.scan.uploadId && !pathVal) {{
    showErr("scan-error", "Please drop/select a 3D file or enter a local file path.");
    return;
  }}
  setBusy(btn, true, "Scanning...");
  try {{
    const body = {{
      profile: $("scan-profile").value,
      fail_on: $("scan-fail-on").value || null,
      rules_dir: ($("scan-rules-dir").value || "").trim() || null,
      render_thumbs: $("scan-render-thumbs").checked || $("scan-turntable").checked,
      turntable_4view: $("scan-turntable").checked
    }};
    if (STATE.scan.file) {{
      body.filename = STATE.scan.file.name;
      body.file_b64 = await readFileAsBase64(STATE.scan.file);
    }} else if (STATE.scan.uploadId) {{
      body.upload_id = STATE.scan.uploadId;
    }} else {{
      body.asset_path = pathVal;
    }}
    const resp = await apiJson("/api/scan", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(body)
    }});
    STATE.scan.reportId = resp.report_id;
    STATE.scan.uploadId = resp.upload_id;
    STATE.scan.assetPath = resp.asset_path;
    STATE.scan.data = resp.result;
    renderScanResults(resp.result);
    toast("Scan complete: " + String(resp.result.status || "").toUpperCase(), resp.result.status === "pass" ? "ok" : "err");
  }} catch (err) {{
    showErr("scan-error", err.message);
  }} finally {{
    setBusy(btn, false);
  }}
}}

function renderScanResults(res) {{
  $("scan-results").classList.remove("hidden");
  $("scan-pr-drawer").classList.add("hidden");
  const s = res.summary || {{}};
  const inv = res.inventory || [];
  const totalTris = inv.reduce((acc, o) => acc + Number(o.triangles || 0), 0);
  const st = String(res.status || "unknown");
  const score = Number(s.quality_score != null ? s.quality_score : 0);
  const grade = String(s.quality_grade || "F");

  const effErrors = (res.error && !(s.errors > 0)) ? 1 : (s.errors || 0);
  const objUnit = STATE.lang === "zh" ? "个对象" : "object(s)";
  const fileLbl = STATE.lang === "zh" ? "文件" : "File";
  const waivedLbl = STATE.lang === "zh" ? "豁免" : "Waived";
  $("scan-meta-line").textContent = `${{res.asset_format || ""}} · ${{res.policy_id || ""}} · ${{Number(res.duration_ms || 0).toFixed(1)}} ms`;

  $("scan-kpis").innerHTML = [
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_status"))}}</div><div class="k-val"><span class="badge badge-${{esc(st)}}" style="font-size:13px">${{esc(st)}}</span></div><div class="k-sub">${{esc(res.blender_version || "")}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_score"))}}</div><div class="k-val">${{score.toFixed(1)}} <span style="font-size:13px;color:var(--text-muted)">(${{esc(grade)}})</span></div><div class="k-sub">${{esc(t("kpi_score_sub"))}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_err_warn"))}}</div><div class="k-val"><span style="color:var(--fail)">${{effErrors}}</span> / <span style="color:var(--warn)">${{s.warnings || 0}}</span></div><div class="k-sub">${{waivedLbl}}: ${{s.waived || 0}} · NC: ${{s.not_checked || 0}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_tris"))}}</div><div class="k-val">${{totalTris.toLocaleString()}}</div><div class="k-sub">${{inv.length}} ${{objUnit}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_vram_size"))}}</div><div class="k-val">${{Number(s.estimated_vram_mb || 0).toFixed(2)}} MB</div><div class="k-sub">${{fileLbl}}: ${{Number(s.file_size_mb || 0).toFixed(2)}} MB</div></div>`
  ].join("");

  // Thumbnails
  const thumbs = res.thumbnails || [];
  if (thumbs.length) {{
    $("scan-thumbs-panel").classList.remove("hidden");
    $("scan-thumbs-strip").innerHTML = thumbs.map((th) =>
      `<div class="thumb-item"><img src="${{esc(th.data_uri || th.path || "")}}" alt="${{esc(th.label)}}" /><div class="cap">${{esc(th.label || "view")}}</div></div>`
    ).join("");
  }} else {{
    $("scan-thumbs-panel").classList.add("hidden");
  }}

  // Populate rule filter dropdown (preserve active selection)
  const findings = res.findings || [];
  const rules = Array.from(new Set(findings.map((f) => f.rule_id))).sort();
  const prevRule = $("scan-flt-rule").value;
  $("scan-flt-rule").innerHTML = `<option value="">${{esc(t("opt_all_rules"))}} (${{rules.length}})</option>` + rules.map((r) => `<option value="${{esc(r)}}">${{esc(r)}}</option>`).join("");
  if (rules.includes(prevRule)) $("scan-flt-rule").value = prevRule;
  renderScanFindingsTable();

  // Inventory table
  $("scan-inventory-tbody").innerHTML = inv.length
    ? inv.map((o) => `<tr>
        <td><strong>${{esc(o.name)}}</strong></td>
        <td class="mono">${{esc(o.type)}}</td>
        <td class="mono">${{Number(o.triangles || 0).toLocaleString()}}</td>
        <td class="mono">${{Number(o.vertices || 0).toLocaleString()}}</td>
        <td class="mono">${{esc((o.uv_layers || []).join(", ") || "-")}}</td>
        <td class="mono">${{(o.material_slots || []).length}}</td>
        <td class="mono">${{(o.textures || []).length}}</td>
      </tr>`).join("")
    : `<tr><td colspan="7" style="color:var(--text-muted)">${{esc(t("empty_inventory"))}}</td></tr>`;

  // Enable/disable repair shortcut for .blend files
  const isBlend = String(res.asset_format || "").toLowerCase() === "blend";
  const toRepairBtn = $("btn-scan-to-repair");
  toRepairBtn.disabled = !isBlend;
  toRepairBtn.title = isBlend ? "" : t("tip_repair_blend_only");
}}

function renderScanFindingsTable() {{
  const res = STATE.scan.data;
  if (!res) return;
  const all = res.findings || [];
  const sev = $("scan-flt-sev").value;
  const rule = $("scan-flt-rule").value;
  const q = ($("scan-flt-search").value || "").trim().toLowerCase();

  if (res.error) {{
    $("scan-finding-count").textContent = "1 / 1";
    $("scan-findings-tbody").innerHTML = `<tr><td><span class="badge badge-error">error</span></td><td class="mono">File</td><td class="mono">blendgate.error</td><td colspan="2">${{esc(res.error)}}</td></tr>`;
    return;
  }}

  const filtered = all.filter((f) => {{
    if (sev === "not_checked" && f.status !== "not_checked") return false;
    if (sev === "waived" && f.status !== "waived") return false;
    if (sev && sev !== "not_checked" && sev !== "waived" && (f.status === "not_checked" || f.status === "waived" || f.severity !== sev)) return false;
    if (rule && f.rule_id !== rule) return false;
    if (q) {{
      const hay = `${{f.rule_id}} ${{f.object_path}} ${{f.summary}} ${{(f.fix && f.fix.hint) || ""}}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  $("scan-finding-count").textContent = `${{filtered.length}} / ${{all.length}}`;
  if (!filtered.length) {{
    $("scan-findings-tbody").innerHTML = `<tr><td colspan="5" style="color:var(--text-muted)">${{esc(all.length ? t("empty_findings_flt") : t("empty_findings_ok"))}}</td></tr>`;
    return;
  }}
  $("scan-findings-tbody").innerHTML = filtered.map((f) => {{
    const cls = f.status === "waived" ? "waived" : (f.status === "not_checked" ? "not_checked" : f.severity);
    const lbl = f.status === "waived" ? "waived" : (f.status === "not_checked" ? "not_checked" : f.severity);
    const hint = f.fix && f.fix.hint ? `<div style="font-size:11.5px;color:var(--text-muted);margin-top:3px">Fix: ${{esc(f.fix.hint)}}</div>` : "";
    const r2 = f.fix && f.fix.available ? ` <span class="badge badge-info">R2 auto</span>` : "";
    const obs = typeof f.observed === "object" ? JSON.stringify(f.observed) : String(f.observed ?? "");
    return `<tr>
      <td><span class="badge badge-${{esc(cls)}}">${{esc(lbl)}}</span></td>
      <td class="mono">${{esc(f.object_path || "Scene")}}</td>
      <td class="mono">${{esc(f.rule_id)}}${{r2}}</td>
      <td>${{esc(f.summary)}}${{hint}}</td>
      <td><code style="word-break:break-all">${{esc(obs.slice(0, 140))}}</code></td>
    </tr>`;
  }}).join("");
}}

/* ---- VIEW 2: BATCH AUDIT ---- */
async function runBatchAudit() {{
  showErr("batch-error", "");
  const dirVal = ($("batch-dir-input").value || "").trim();
  if (!STATE.batch.files.length && !dirVal) {{
    showErr("batch-error", "Please enter a local directory path or select/drop 3D asset files.");
    return;
  }}
  const btn = $("btn-batch-run");
  setBusy(btn, true, "Auditing...");
  try {{
    const body = {{
      profile: $("batch-profile").value,
      workers: Number($("batch-workers").value || 1),
      incremental: $("batch-incremental").checked,
      staged: $("batch-staged").checked,
      fail_fast: $("batch-fail-fast").checked,
      render_thumbs: $("batch-thumbs").checked,
      changed_since: ($("batch-changed-since").value || "").trim() || null
    }};
    if (STATE.batch.files.length) {{
      body.files = [];
      for (const f of STATE.batch.files) {{
        body.files.push({{
          filename: f.name,
          relative_path: f.webkitRelativePath || f.name,
          file_b64: await readFileAsBase64(f)
        }});
      }}
    }} else {{
      body.directory = dirVal;
    }}
    const resp = await apiJson("/api/batch", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(body)
    }});
    STATE.batch.reportId = resp.report_id;
    STATE.batch.data = resp.result;
    renderBatchResults(resp.result);
    toast(
      STATE.lang === "zh"
        ? `批量验收完成：共 ${{resp.result.summary.total_assets}} 个资产`
        : `Batch audited ${{resp.result.summary.total_assets}} asset(s)`,
      resp.result.status === "pass" ? "ok" : "err"
    );
  }} catch (err) {{
    showErr("batch-error", err.message);
  }} finally {{
    setBusy(btn, false);
  }}
}}

function renderBatchResults(rep) {{
  $("batch-results").classList.remove("hidden");
  $("batch-pr-drawer").classList.add("hidden");
  const s = rep.summary || {{}};
  const passedTxt = STATE.lang === "zh" ? "通过" : "passed";
  const cacheTxt = STATE.lang === "zh" ? "缓存命中" : "Cache hits";
  const waivedTxt = STATE.lang === "zh" ? "豁免" : "Waived";
  const modeTxt = STATE.lang === "zh" ? "模式" : "Mode";
  const totalErrs = Number(s.total_errors || 0) + ((s.error_assets || 0) > 0 && !(s.total_errors > 0) ? (s.error_assets || 0) : 0);
  $("batch-kpis").innerHTML = [
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_status"))}}</div><div class="k-val"><span class="badge badge-${{esc(rep.status)}}" style="font-size:13px">${{esc(rep.status)}}</span></div><div class="k-sub">${{Number(rep.duration_ms || 0).toFixed(1)}} ms · ${{esc(rep.worker_mode || "warm")}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_pass_rate"))}}</div><div class="k-val">${{Number(s.pass_rate_pct || 0).toFixed(1)}}%</div><div class="k-sub">${{s.passed_assets || 0}} / ${{s.total_assets || 0}} ${{passedTxt}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_avg_score"))}}</div><div class="k-val">${{Number(s.average_quality_score || 0).toFixed(1)}}</div><div class="k-sub">${{cacheTxt}}: ${{s.cached_assets || 0}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_err_warn"))}}</div><div class="k-val"><span style="color:var(--fail)">${{totalErrs}}</span> / <span style="color:var(--warn)">${{s.total_warnings || 0}}</span></div><div class="k-sub">${{waivedTxt}}: ${{s.total_waived || 0}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_total_vram"))}}</div><div class="k-val">${{Number(s.total_estimated_vram_mb || 0).toFixed(2)}} MB</div><div class="k-sub">${{modeTxt}}: ${{esc(rep.git_diff_mode || "full")}}</div></div>`
  ].join("");
  renderBatchTable();
}}

function renderBatchTable() {{
  const rep = STATE.batch.data;
  if (!rep) return;
  const stFlt = $("batch-flt-status").value;
  const q = ($("batch-flt-search").value || "").trim().toLowerCase();
  const assets = (rep.assets || []).filter((a) => {{
    if (stFlt && a.status !== stFlt) return false;
    if (q) {{
      const hay = `${{a.asset_path || ""}} ${{a.policy_id || ""}} ${{a.asset_format || ""}}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  if (!assets.length) {{
    $("batch-assets-tbody").innerHTML = `<tr><td colspan="8" style="color:var(--text-muted)">${{esc(t("empty_batch_flt"))}}</td></tr>`;
    return;
  }}

  const rows = [];
  assets.forEach((a, idx) => {{
    const name = String(a.asset_path || "").split(/[\\\\/]/).pop();
    const s = a.summary || {{}};
    const effErrs = (a.error && !(s.errors > 0)) ? 1 : (s.errors || 0);
    const cached = a.from_cache ? ` <span class="badge badge-info">cached</span>` : "";
    rows.push(`<tr class="clickable" data-bidx="${{idx}}">
      <td><strong>${{esc(name)}}</strong>${{cached}}</td>
      <td><span class="badge badge-${{esc(a.status)}}">${{esc(a.status)}}</span></td>
      <td class="mono">${{Number(s.quality_score || 0).toFixed(0)}} (${{esc(s.quality_grade || "-")}})</td>
      <td class="mono">${{esc(a.policy_id || "")}}</td>
      <td class="mono">${{effErrs}}</td>
      <td class="mono">${{s.warnings || 0}}</td>
      <td class="mono">${{Number(s.estimated_vram_mb || 0).toFixed(2)}} MB</td>
      <td class="mono">${{Number(a.duration_ms || 0).toFixed(1)}} ms</td>
    </tr>`);
    const flist = (a.findings || []).map((f) => {{
      const bCls = f.status === "waived" ? "waived" : (f.status === "not_checked" ? "not_checked" : f.severity);
      const bLbl = f.status === "waived" ? "waived" : (f.status === "not_checked" ? "not_checked" : f.severity);
      return `<div style="margin:3px 0"><span class="badge badge-${{esc(bCls)}}">${{esc(bLbl)}}</span> <code>${{esc(f.rule_id)}}</code> @ <code>${{esc(f.object_path)}}</code> — ${{esc(f.summary)}}</div>`;
    }}).join("")
      || (a.error ? `<div style="color:#f87171">${{esc(a.error)}}</div>` : `<div style="color:var(--text-muted)">${{esc(t("empty_findings_ok"))}}</div>`);
    rows.push(`<tr id="batch-detail-${{idx}}" class="hidden"><td colspan="8" style="background:var(--bg-input);padding:10px 14px">${{flist}}</td></tr>`);
  }});
  $("batch-assets-tbody").innerHTML = rows.join("");
  $("batch-assets-tbody").querySelectorAll("tr.clickable").forEach((tr) => {{
    tr.addEventListener("click", () => {{
      const d = $("batch-detail-" + tr.dataset.bidx);
      if (d) d.classList.toggle("hidden");
    }});
  }});
}}

/* ---- VIEW 3: SAFE REPAIR ---- */
function _isBlendFilename(name) {{
  return String(name || "").trim().toLowerCase().endsWith(".blend");
}}

async function previewRepairPlan() {{
  showErr("repair-error", "");
  $("repair-confirm-bar").classList.remove("show");
  $("repair-apply-box").classList.add("hidden");
  const pathVal = ($("repair-path-input").value || "").trim();
  if (!STATE.repair.file && !STATE.repair.uploadId && !pathVal) {{
    showErr("repair-error", STATE.lang === "zh" ? "请先拖入 .blend 文件或输入本地 .blend 路径。" : "Drop a .blend file or enter a local .blend path first.");
    return;
  }}
  const candidateName = STATE.repair.file ? STATE.repair.file.name : (STATE.repair.uploadId ? (STATE.repair.assetPath || "") : pathVal);
  if (candidateName && !_isBlendFilename(candidateName)) {{
    showErr("repair-error", t("err_repair_blend_only"));
    $("btn-repair-apply-ask").disabled = true;
    return;
  }}
  const btn = $("btn-repair-plan");
  setBusy(btn, true, STATE.lang === "zh" ? "分析中..." : "Planning...");
  try {{
    const body = {{ profile: $("repair-profile").value }};
    if (STATE.repair.file) {{
      body.filename = STATE.repair.file.name;
      body.file_b64 = await readFileAsBase64(STATE.repair.file);
    }} else if (STATE.repair.uploadId) {{
      body.upload_id = STATE.repair.uploadId;
    }} else {{
      body.asset_path = pathVal;
    }}
    const resp = await apiJson("/api/repair/plan", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(body)
    }});
    STATE.repair.uploadId = resp.upload_id;
    STATE.repair.assetPath = resp.asset_path;
    STATE.repair.file = null; // staged on server now
    STATE.repair.plan = resp.plan;
    renderRepairPlan(resp.plan);
    if (!resp.plan.error) {{
      toast(
        STATE.lang === "zh"
          ? `修复计划就绪：${{resp.plan.auto_fixable_count}} 项 R2 可自动修复`
          : `Repair plan ready: ${{resp.plan.auto_fixable_count}} R2 auto-fixable`,
        "ok"
      );
    }}
  }} catch (err) {{
    showErr("repair-error", err.message);
  }} finally {{
    setBusy(btn, false);
  }}
}}

function renderRepairPlan(plan) {{
  if (plan.error) {{
    showErr("repair-error", plan.error);
    $("repair-plan-box").classList.add("hidden");
    $("btn-repair-apply-ask").disabled = true;
    return;
  }}
  $("repair-plan-box").classList.remove("hidden");
  $("repair-kpis").innerHTML = [
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_r2_auto"))}}</div><div class="k-val" style="color:var(--info)">${{plan.auto_fixable_count || 0}}</div><div class="k-sub">${{esc(t("kpi_r2_sub"))}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_r3_manual"))}}</div><div class="k-val" style="color:var(--warn)">${{plan.manual_count || 0}}</div><div class="k-sub">${{esc(t("kpi_r3_sub"))}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_source_file"))}}</div><div class="k-val" style="font-size:14px">${{esc(t("kpi_untouched"))}}</div><div class="k-sub">${{esc(t("kpi_dry_sub"))}}</div></div>`
  ].join("");

  const r2Rows = (plan.actions || []).map((a) => `<tr>
    <td><span class="badge badge-info">R2 Auto</span></td>
    <td class="mono">${{esc(a.action)}}</td>
    <td class="mono">${{esc(a.object_path || "Scene")}}</td>
    <td class="mono">${{esc(a.rule_id)}}</td>
    <td>${{esc(a.description || a.summary || "")}}</td>
  </tr>`);
  const r3Rows = (plan.manual_items || []).map((m) => `<tr>
    <td><span class="badge badge-warning">R3 Manual</span></td>
    <td class="mono">-</td>
    <td class="mono">${{esc(m.object_path || "Scene")}}</td>
    <td class="mono">${{esc(m.rule_id)}}</td>
    <td>${{esc(m.summary || "")}}</td>
  </tr>`);
  const allRows = r2Rows.concat(r3Rows);
  $("repair-plan-tbody").innerHTML = allRows.length
    ? allRows.join("")
    : `<tr><td colspan="5" style="color:var(--text-muted)">${{esc(t("empty_repair_plan"))}}</td></tr>`;

  $("btn-repair-apply-ask").disabled = !(plan.auto_fixable_count > 0);
}}

async function applyApprovedRepair() {{
  showErr("repair-error", "");
  const btn = $("btn-repair-apply-confirm");
  setBusy(btn, true, STATE.lang === "zh" ? "修复中..." : "Applying...");
  try {{
    const body = {{ profile: $("repair-profile").value, approved: true }};
    if (STATE.repair.uploadId) body.upload_id = STATE.repair.uploadId;
    else body.asset_path = STATE.repair.assetPath || ($("repair-path-input").value || "").trim();

    const resp = await apiJson("/api/repair/apply", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(body)
    }});
    $("repair-confirm-bar").classList.remove("show");
    const r = resp.result || {{}};
    if (r.status === "error" || r.error) {{
      showErr("repair-error", r.error || "Repair execution failed.");
      $("btn-repair-dl-file").disabled = true;
      return;
    }}
    STATE.repair.repairedArtId = resp.repaired_artifact_id;
    STATE.repair.postReportId = resp.report_id;

    const post = r.post_scan || {{}};
    const ps = post.summary || {{}};
    const st = String(r.status || post.status || "pass");
    const saved = Boolean(r.saved);
    $("repair-apply-box").classList.remove("hidden");
    $("repair-outcome-badge").innerHTML = `<span class="badge badge-${{esc(st)}}">${{esc(st)}}</span>`;
    if (st === "no_op") {{
      $("repair-outcome-summary").innerHTML = `<div>${{esc(r.message || "No R2 repairs applied; source file untouched.")}}</div>`;
    }} else {{
      const skippedCnt = (r.skipped || []).length;
      const skippedHtml = skippedCnt
        ? `<div style="margin-top:4px;color:var(--warn)">Skipped ${{skippedCnt}} action(s): ${{esc((r.skipped || []).map((x) => x.detail).join(" | "))}}</div>`
        : "";
      const rawBk = String(r.backup_path || "n/a");
      const bkDisplay = STATE.repair.uploadId ? rawBk.split(/[\\\\/]/).pop() : rawBk;
      $("repair-outcome-summary").innerHTML = `
        <div>Applied <strong>${{(r.applied || []).length}}</strong> R2 action(s). Backup saved: <code title="${{esc(rawBk)}}">${{esc(bkDisplay)}}</code></div>
        ${{skippedHtml}}
        <div style="margin-top:6px;color:var(--text-muted)">Post-repair re-scan: Score <strong>${{Number(ps.quality_score || 0).toFixed(1)}} (${{esc(ps.quality_grade || "-")}})</strong> · Errors: <strong>${{ps.errors || 0}}</strong> · Warnings: <strong>${{ps.warnings || 0}}</strong></div>
      `;
    }}
    $("btn-repair-dl-file").disabled = !saved;
    $("btn-repair-dl-html").disabled = !resp.report_id;
    toast(
      STATE.lang === "zh" ? "R2 安全修复已执行并复检" : "Safe R2 repairs applied & verified",
      st === "pass" ? "ok" : "err"
    );
  }} catch (err) {{
    showErr("repair-error", err.message);
  }} finally {{
    setBusy(btn, false);
  }}
}}

/* ---- VIEW 4: VERSION DIFF ---- */
async function runCompareDiff() {{
  showErr("cmp-error", "");
  const v1Path = ($("cmp-v1-path").value || "").trim();
  const v2Path = ($("cmp-v2-path").value || "").trim();
  if ((!STATE.compare.v1File && !v1Path) || (!STATE.compare.v2File && !v2Path)) {{
    showErr("cmp-error", "Provide both a v1 baseline (.json or v1 3D asset) and a v2 candidate 3D asset.");
    return;
  }}
  const btn = $("btn-cmp-run");
  setBusy(btn, true, "Comparing...");
  try {{
    const body = {{
      profile: $("cmp-profile").value,
      render_thumbs: $("cmp-thumbs").checked
    }};
    if (STATE.compare.v1File) {{
      body.baseline_filename = STATE.compare.v1File.name;
      body.baseline_b64 = await readFileAsBase64(STATE.compare.v1File);
    }} else {{
      body.baseline_path = v1Path;
    }}
    if (STATE.compare.v2File) {{
      body.candidate_filename = STATE.compare.v2File.name;
      body.candidate_b64 = await readFileAsBase64(STATE.compare.v2File);
    }} else {{
      body.candidate_path = v2Path;
    }}
    const resp = await apiJson("/api/compare", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(body)
    }});
    STATE.compare.reportId = resp.report_id;
    STATE.compare.data = resp.result;
    renderCompareResults(resp.result);
    toast(
      (STATE.lang === "zh" ? "回归对比完成：" : "Regression diff complete: ") + String(resp.result.status || "").toUpperCase(),
      resp.result.status === "pass" ? "ok" : "err"
    );
  }} catch (err) {{
    showErr("cmp-error", err.message);
  }} finally {{
    setBusy(btn, false);
  }}
}}

function renderCompareResults(diff) {{
  $("cmp-results").classList.remove("hidden");
  const s = diff.summary || {{}};
  const regs = diff.regressions || [];
  const objs = diff.object_diffs || [];
  $("cmp-kpis").innerHTML = [
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_status"))}}</div><div class="k-val"><span class="badge badge-${{esc(diff.status)}}" style="font-size:13px">${{esc(diff.status)}}</span></div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_regressions"))}}</div><div class="k-val" style="color:${{regs.length ? "var(--fail)" : "var(--pass)"}}">${{regs.length}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_matched"))}}</div><div class="k-val">${{objs.length}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_tri_delta"))}}</div><div class="k-val">${{Number(s.total_triangle_delta_pct || 0).toFixed(1)}}%</div><div class="k-sub">${{s.baseline_triangles || 0}} -> ${{s.candidate_triangles || 0}}</div></div>`,
    `<div class="kpi-card"><div class="k-lbl">${{esc(t("kpi_hash_changed"))}}</div><div class="k-val">${{esc(diff.file_hash_changed ? t("yes") : t("no"))}}</div></div>`
  ].join("");

  $("cmp-regs-tbody").innerHTML = regs.length
    ? regs.map((r) => `<tr>
        <td><span class="badge badge-${{esc(r.severity || "error")}}">${{esc(r.severity || "error")}}</span></td>
        <td class="mono">${{esc(r.object_name || "Scene")}}</td>
        <td class="mono">${{esc(r.dimension || "")}}</td>
        <td>${{esc(r.summary || "")}}</td>
        <td><code>${{esc(JSON.stringify(r.baseline))}}</code></td>
        <td><code>${{esc(JSON.stringify(r.candidate))}}</code></td>
      </tr>`).join("")
    : `<tr><td colspan="6" style="color:var(--text-muted)">${{esc(t("empty_regs"))}}</td></tr>`;

  $("cmp-objs-tbody").innerHTML = objs.length
    ? objs.map((o) => `<tr>
        <td><strong>${{esc(o.baseline_name)}}</strong> &rarr; <strong>${{esc(o.candidate_name)}}</strong> <span style="color:var(--text-dim)">(${{esc(o.match_method)}})</span></td>
        <td class="mono">${{o.triangles.baseline}} &rarr; ${{o.triangles.candidate}}</td>
        <td class="mono">${{Number(o.pivot_shift || 0).toFixed(4)}} m</td>
        <td class="mono">${{esc((o.uv_layers_removed || []).join(", ") || "none")}}</td>
        <td class="mono">${{(o.texture_changes || []).length}}</td>
      </tr>`).join("")
    : `<tr><td colspan="5" style="color:var(--text-muted)">${{esc(t("empty_matched"))}}</td></tr>`;

  renderCompareVisualDiff();
}}

function renderCompareVisualDiff() {{
  const diff = STATE.compare.data;
  if (!diff) return;
  const bMap = Object.fromEntries((diff.baseline_thumbnails || []).map((t) => [t.label, t.data_uri || t.path || ""]));
  const cMap = Object.fromEntries((diff.candidate_thumbnails || []).map((t) => [t.label, t.data_uri || t.path || ""]));
  const labels = Array.from(new Set([...Object.keys(bMap), ...Object.keys(cMap)])).filter((l) => bMap[l] || cMap[l]);
  if (!labels.length) {{
    $("cmp-vdiff-panel").classList.add("hidden");
    return;
  }}
  $("cmp-vdiff-panel").classList.remove("hidden");
  if (!STATE.compare.overlayMode) {{
    $("cmp-vdiff-body").innerHTML = labels.map((l) => `<div style="margin-bottom:10px">
      <div class="mono" style="font-size:11.5px;color:var(--text-muted);margin-bottom:4px">${{esc(l)}}</div>
      <div class="split-2">
        <div><img src="${{esc(bMap[l] || "")}}" style="width:100%;border:1px solid var(--border);border-radius:4px" /><div class="mono" style="font-size:11px;color:var(--text-dim)">v1 Baseline</div></div>
        <div><img src="${{esc(cMap[l] || "")}}" style="width:100%;border:1px solid var(--border);border-radius:4px" /><div class="mono" style="font-size:11px;color:var(--text-dim)">v2 Candidate</div></div>
      </div>
    </div>`).join("");
  }} else {{
    $("cmp-vdiff-body").innerHTML = labels.map((l, i) => `<div style="margin-bottom:12px">
      <div class="mono" style="font-size:11.5px;color:var(--text-muted);margin-bottom:4px">${{esc(l)}} (Overlay)</div>
      <div class="vdiff-stage"><img src="${{esc(bMap[l] || "")}}" /><img id="vdiff-top-${{i}}" src="${{esc(cMap[l] || "")}}" style="opacity:0.5" /></div>
      <div style="display:flex;align-items:center;gap:8px;margin-top:6px"><span style="font-size:12px;color:var(--text-muted)">v1 -> v2</span><input type="range" min="0" max="100" value="50" oninput="document.getElementById('vdiff-top-${{i}}').style.opacity=this.value/100" style="flex:1" /></div>
    </div>`).join("");
  }}
}}

/* ---- VIEW 5: PROFILES & RULES ---- */
function renderProfileList() {{
  $("profile-list").innerHTML = STATE.profiles.map((p) => `<div class="profile-item ${{p.id === STATE.selectedProfileId ? "active" : ""}}" data-pid="${{esc(p.id)}}">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
      <strong class="mono" style="font-size:12px">${{esc(p.id)}}</strong>
      <span class="cmd-item-tag">${{esc(p.target_engine)}}</span>
    </div>
    <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px">${{esc(p.name)}}</div>
  </div>`).join("");
  $("profile-list").querySelectorAll(".profile-item").forEach((el) => {{
    el.addEventListener("click", () => selectProfile(el.dataset.pid));
  }});
}}

async function selectProfile(pid) {{
  STATE.selectedProfileId = pid;
  renderProfileList();
  try {{
    const data = await apiJson("/api/profiles/" + encodeURIComponent(pid));
    STATE.selectedProfileYaml = data.yaml || "";
    $("profile-detail-title").textContent = data.policy_id;
    const inc = (data.included_paths || []).length ? ` · includes: ${{data.included_paths.length}} pack(s)` : "";
    $("profile-detail-meta").textContent = `SHA-256: ${{(data.policy_hash || "").slice(0, 16)}}${{inc}}`;
    $("profile-detail-yaml").textContent = STATE.selectedProfileYaml;
  }} catch (err) {{
    toast("Failed to load profile: " + err.message, "err");
  }}
}}

function renderRulesTable() {{
  const q = ($("catalog-search").value || "").trim().toLowerCase();
  const fmt = $("catalog-flt-format").value;
  const scope = $("catalog-flt-scope").value;

  const filtered = STATE.rules.filter((r) => {{
    if (fmt && !(r.formats || []).includes(fmt)) return false;
    if (scope && r.scope !== scope) return false;
    if (q) {{
      const hay = `${{r.rule_id}} ${{r.family}} ${{r.scope}} ${{(r.formats || []).join(" ")}} ${{(r.object_types || []).join(" ")}}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  $("catalog-rule-count").textContent = `${{filtered.length}} / ${{STATE.rules.length}}`;
  $("catalog-rules-tbody").innerHTML = filtered.length
    ? filtered.map((r) => `<tr>
        <td class="mono"><strong>${{esc(r.rule_id)}}</strong></td>
        <td class="mono">${{esc(r.scope)}}</td>
        <td><span class="badge badge-${{esc(r.default_severity)}}">${{esc(r.default_severity)}}</span></td>
        <td class="mono">${{r.default_enabled ? "on" : "off"}}</td>
        <td class="mono">${{esc((r.formats || []).join(", "))}}</td>
        <td class="mono">${{esc((r.object_types || []).join(", "))}}</td>
        <td class="mono">${{esc(r.plugin_source === "builtin" ? "builtin" : r.plugin_source)}}</td>
      </tr>`).join("")
    : `<tr><td colspan="7" style="color:var(--text-muted)">${{esc(t("empty_rules_flt"))}}</td></tr>`;
}}

/* ---- VIEW 6: DOCTOR, VLM JUDGE & INIT CONFIG ---- */
async function refreshDoctor(showToast = true) {{
  try {{
    const d = await apiJson("/api/doctor");
    const ok = Boolean(d.found && !d.error);
    $("top-doctor-dot").className = "dot " + (ok ? "ok" : "warn");
    $("top-doctor-label").textContent = ok ? (d.version_string || "Blender Ready") : "Blender Not Found (GLB/3DGS Active)";

    const pool = d.worker_pool || {{}};
    $("doctor-grid").innerHTML = [
      `<div class="kpi-card"><div class="k-lbl">Blender Runtime</div><div class="k-val" style="font-size:14px">${{esc(d.version_string || "Not Found")}}</div><div class="k-sub">${{esc(d.compatibility || "")}}</div></div>`,
      `<div class="kpi-card"><div class="k-lbl">Host OS</div><div class="k-val" style="font-size:14px">${{esc(d.os_info || "")}}</div><div class="k-sub">BlendGate v${{esc(d.blendgate_version)}}</div></div>`,
      `<div class="kpi-card"><div class="k-lbl">glTF / OpenUSD</div><div class="k-val" style="font-size:14px">Native Active</div><div class="k-sub">3DGS .ply/.spz active</div></div>`,
      `<div class="kpi-card"><div class="k-lbl">Warm Pool</div><div class="k-val" style="font-size:14px">${{pool.jobs_completed || 0}} jobs</div><div class="k-sub">Respawns: ${{pool.respawns || 0}}</div></div>`
    ].join("");
    if (showToast) toast("Runtime diagnostics refreshed", "ok");
  }} catch (err) {{
    $("top-doctor-dot").className = "dot err";
    $("top-doctor-label").textContent = "Doctor Error";
    if (showToast) toast(err.message, "err");
  }}
}}

function updateJudgeModelPresets() {{
  const prov = $("judge-provider").value || "gemini";
  const presets = (BOOT.vlmModels && BOOT.vlmModels[prov]) || [];
  const defModel = (BOOT.vlmDefaults && BOOT.vlmDefaults[prov]) || "";
  $("judge-model").placeholder = defModel || "default for provider";
  const dl = $("judge-model-presets");
  if (!dl) return;
  dl.innerHTML = "";
  presets.forEach((m) => {{
    const opt = document.createElement("option");
    opt.value = m.id;
    opt.label = m.label;
    dl.appendChild(opt);
  }});
}}

async function runJudge(dryRun) {{
  showErr("judge-error", "");
  if (!STATE.judge.file && !STATE.scan.reportId && !STATE.scan.assetPath) {{
    showErr("judge-error", "Drop an asset here or scan a 3D asset in Single Asset first.");
    return;
  }}
  const btn = dryRun ? $("btn-judge-dry") : $("btn-judge-live");
  setBusy(btn, true, dryRun ? "Building Rubric..." : "Calling VLM...");
  try {{
    const body = {{
      provider: $("judge-provider").value,
      model: ($("judge-model").value || "").trim() || null,
      reasoning_effort: $("judge-effort").value || "medium",
      base_url: ($("judge-base-url").value || "").trim() || null,
      api_key: ($("judge-api-key").value || "").trim() || null,
      prompt: ($("judge-prompt").value || "").trim(),
      lang: STATE.lang,
      dry_run: dryRun
    }};
    if (STATE.judge.file) {{
      body.filename = STATE.judge.file.name;
      body.file_b64 = await readFileAsBase64(STATE.judge.file);
    }} else if (STATE.scan.assetPath && !STATE.scan.data?.thumbnails?.length) {{
      body.asset_path = STATE.scan.assetPath;
    }} else if (STATE.scan.reportId) {{
      body.report_id = STATE.scan.reportId;
    }}
    if (STATE.judge.refFile) {{
      body.reference_image_filename = STATE.judge.refFile.name;
      body.reference_image_b64 = await readFileAsBase64(STATE.judge.refFile);
    }}
    const resp = await apiJson("/api/judge", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(body)
    }});
    $("judge-output-box").classList.remove("hidden");
    const thumbs = resp.thumbnails || (resp.result && resp.result.thumbnails) || [];
    $("judge-thumbs").innerHTML = thumbs.map((th) =>
      `<div class="thumb-item"><img src="${{esc(th.data_uri || th.path || "")}}" /><div class="cap">${{esc(th.label)}}</div></div>`
    ).join("");
    $("judge-output-pre").textContent = JSON.stringify(resp.vlm_result || resp, null, 2);
    toast(dryRun ? "VLM dry-run rubric ready" : "VLM visual review complete", "ok");
  }} catch (err) {{
    showErr("judge-error", err.message);
  }} finally {{
    setBusy(btn, false);
  }}
}}

async function generateStarterConfig(notify = true) {{
  try {{
    const resp = await apiJson("/api/init-config", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ preset: $("init-preset").value }})
    }});
    STATE.initYaml = resp.yaml || "";
    $("init-yaml-pre").textContent = STATE.initYaml;
    if (notify) toast("Generated .blendgate.yaml for preset: " + resp.preset, "ok");
  }} catch (err) {{
    toast(err.message, "err");
  }}
}}

async function loadAndRunScanDemo(kind) {{
  showErr("scan-error", "");
  const btn = kind === "splat" ? $("btn-scan-demo-spz") : $("btn-scan-demo-glb");
  setBusy(btn, true, STATE.lang === "zh" ? "加载示例中..." : "Loading Demo...");
  try {{
    const d = await apiJson("/api/demo/prepare", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ kind }})
    }});
    STATE.scan.file = null;
    STATE.scan.uploadId = d.upload_id;
    STATE.scan.assetPath = d.asset_path;
    $("scan-file-input").value = "";
    $("scan-path-input").value = "";
    $("scan-file-pill").textContent = `${{d.filename}} (demo)`;
    $("scan-file-pill").classList.remove("hidden");
    if (d.recommended_profile && Array.from($("scan-profile").options).some((o) => o.value === d.recommended_profile)) {{
      $("scan-profile").value = d.recommended_profile;
    }}
    await runSingleScan();
  }} catch (err) {{
    showErr("scan-error", err.message);
  }} finally {{
    setBusy(btn, false);
  }}
}}

async function loadAndPreviewRepairDemo() {{
  showErr("repair-error", "");
  const btn = $("btn-repair-demo-blend");
  setBusy(btn, true, STATE.lang === "zh" ? "生成示例 .blend..." : "Building Demo .blend...");
  try {{
    const d = await apiJson("/api/demo/prepare", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ kind: "blend" }})
    }});
    STATE.repair = {{ file: null, uploadId: d.upload_id, assetPath: d.asset_path, plan: null, repairedArtId: null, postReportId: null }};
    $("repair-file-input").value = "";
    $("repair-path-input").value = "";
    $("repair-file-pill").textContent = `${{d.filename}} (demo)`;
    $("repair-file-pill").classList.remove("hidden");
    $("repair-apply-box").classList.add("hidden");
    $("repair-confirm-bar").classList.remove("show");
    if (d.recommended_profile && Array.from($("repair-profile").options).some((o) => o.value === d.recommended_profile)) {{
      $("repair-profile").value = d.recommended_profile;
    }}
    await previewRepairPlan();
  }} catch (err) {{
    showErr("repair-error", err.message);
  }} finally {{
    setBusy(btn, false);
  }}
}}

/* ---- Event Wiring ---- */
window.addEventListener("DOMContentLoaded", () => {{
  // Language & Navigation
  $("btn-lang-en").addEventListener("click", () => setLang("en"));
  $("btn-lang-zh").addEventListener("click", () => setLang("zh"));
  $("btn-top-doctor").addEventListener("click", () => {{ switchView("tools"); refreshDoctor(true); }});
  document.querySelectorAll(".nav-btn").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));

  // Global quick search + '/' and Escape shortcuts
  $("global-search").addEventListener("input", updateGlobalSearch);
  $("global-search").addEventListener("keydown", (e) => {{
    if (e.key === "Escape") {{
      $("global-search-results").classList.remove("open");
      $("global-search").blur();
    }}
  }});
  document.addEventListener("click", (e) => {{
    if (!e.target.closest(".cmd-search-wrap")) $("global-search-results").classList.remove("open");
  }});
  document.addEventListener("keydown", (e) => {{
    if (e.key === "Escape") {{
      $("global-search-results").classList.remove("open");
      return;
    }}
    if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {{
      e.preventDefault();
      e.stopPropagation();
      setTimeout(() => {{
        const gs = $("global-search");
        gs.focus();
        gs.select();
      }}, 0);
    }}
  }});

  // Scan wiring
  wireDropzone($("scan-dropzone"), $("scan-file-input"), (files) => {{
    STATE.scan.file = files[0];
    STATE.scan.uploadId = null;
    $("scan-path-input").value = "";
    $("scan-file-pill").textContent = `${{files[0].name}} (${{(files[0].size / 1024).toFixed(1)}} KB)`;
    $("scan-file-pill").classList.remove("hidden");
  }});
  $("scan-path-input").addEventListener("input", () => {{
    if ($("scan-path-input").value.trim()) {{
      STATE.scan.file = null;
      STATE.scan.uploadId = null;
      $("scan-file-input").value = "";
      $("scan-file-pill").classList.add("hidden");
    }}
  }});
  $("btn-scan-browse").addEventListener("click", () => $("scan-file-input").click());
  $("btn-scan-demo-glb").addEventListener("click", () => loadAndRunScanDemo("glb"));
  $("btn-scan-demo-spz").addEventListener("click", () => loadAndRunScanDemo("splat"));
  $("btn-scan-run").addEventListener("click", runSingleScan);
  $("scan-path-input").addEventListener("keydown", (e) => {{ if (e.key === "Enter") runSingleScan(); }});
  $("btn-scan-clear").addEventListener("click", () => {{
    STATE.scan = {{ file: null, uploadId: null, assetPath: null, reportId: null, data: null }};
    $("scan-file-input").value = "";
    $("scan-path-input").value = "";
    $("scan-rules-dir").value = "";
    $("scan-file-pill").classList.add("hidden");
    $("scan-results").classList.add("hidden");
    showErr("scan-error", "");
  }});
  ["scan-flt-sev", "scan-flt-rule"].forEach((id) => $(id).addEventListener("change", renderScanFindingsTable));
  $("scan-flt-search").addEventListener("input", renderScanFindingsTable);

  $("btn-scan-dl-json").addEventListener("click", () => STATE.scan.reportId && triggerUrlDownload(`/api/reports/${{STATE.scan.reportId}}/json`));
  $("btn-scan-dl-html").addEventListener("click", () => STATE.scan.reportId && triggerUrlDownload(`/api/reports/${{STATE.scan.reportId}}/html?lang=${{STATE.lang}}`));
  $("btn-scan-dl-sarif").addEventListener("click", () => STATE.scan.reportId && triggerUrlDownload(`/api/reports/${{STATE.scan.reportId}}/sarif`));
  $("btn-scan-dl-badge").addEventListener("click", () => STATE.scan.reportId && triggerUrlDownload(`/api/reports/${{STATE.scan.reportId}}/badge`));
  $("btn-scan-pr-md").addEventListener("click", async () => {{
    if (!STATE.scan.reportId) return;
    try {{
      const d = await apiJson(`/api/reports/${{STATE.scan.reportId}}/pr?lang=${{STATE.lang}}`);
      $("scan-pr-text").textContent = d.markdown || "";
      $("scan-pr-drawer").classList.remove("hidden");
      await copyClipboard(d.markdown || "", "PR Markdown copied");
    }} catch (err) {{ toast(err.message, "err"); }}
  }});
  $("btn-scan-pr-copy").addEventListener("click", () => copyClipboard($("scan-pr-text").textContent || "", "PR Markdown copied"));
  $("btn-scan-baseline").addEventListener("click", async () => {{
    if (!STATE.scan.uploadId && !STATE.scan.assetPath) return;
    const btn = $("btn-scan-baseline");
    setBusy(btn, true, "Snapshotting...");
    try {{
      const body = {{ profile: $("scan-profile").value === "AUTO" ? "generic-static-prop" : $("scan-profile").value }};
      if (STATE.scan.uploadId) body.upload_id = STATE.scan.uploadId;
      else body.asset_path = STATE.scan.assetPath;
      const resp = await apiJson("/api/baseline/create", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify(body)
      }});
      triggerUrlDownload(`/api/artifacts/${{resp.baseline_artifact_id}}`);
      STATE.compare.v1File = null;
      $("cmp-v1-input").value = "";
      $("cmp-v1-pill").classList.add("hidden");
      $("cmp-v1-path").value = resp.baseline_path;
      toast("Baseline created & preloaded into Version Diff", "ok");
    }} catch (err) {{ toast(err.message, "err"); }}
    finally {{ setBusy(btn, false); }}
  }});
  $("btn-scan-to-repair").addEventListener("click", () => {{
    // Clear prior repair state completely so we never preview/mutate a stale file
    STATE.repair = {{ file: null, uploadId: null, assetPath: null, plan: null, repairedArtId: null, postReportId: null }};
    $("repair-file-input").value = "";
    $("repair-path-input").value = "";
    $("repair-file-pill").classList.add("hidden");
    $("repair-plan-box").classList.add("hidden");
    $("repair-apply-box").classList.add("hidden");
    $("repair-confirm-bar").classList.remove("show");
    showErr("repair-error", "");
    const activePid = STATE.scan.data?.policy_id;
    if (activePid && Array.from($("repair-profile").options).some((o) => o.value === activePid)) {{
      $("repair-profile").value = activePid;
    }}
    if (STATE.scan.uploadId) {{
      STATE.repair.uploadId = STATE.scan.uploadId;
      STATE.repair.assetPath = STATE.scan.assetPath;
      $("repair-file-pill").textContent = String(STATE.scan.assetPath || "").split(/[\\\\/]/).pop();
      $("repair-file-pill").classList.remove("hidden");
    }} else if (STATE.scan.assetPath) {{
      $("repair-path-input").value = STATE.scan.assetPath;
    }}
    switchView("repair");
    previewRepairPlan();
  }});

  // Batch wiring
  const onBatchFiles = (files) => {{
    STATE.batch.files = files;
    $("batch-dir-input").value = "";
    $("batch-files-pill").textContent = STATE.lang === "zh" ? `已选 ${{files.length}} 个文件` : `${{files.length}} file(s) staged`;
    $("batch-files-pill").classList.remove("hidden");
  }};
  wireDropzone($("batch-dropzone"), $("batch-files-input"), onBatchFiles);
  $("batch-dir-input").addEventListener("input", () => {{
    if ($("batch-dir-input").value.trim()) {{
      STATE.batch.files = [];
      $("batch-files-input").value = "";
      $("batch-folder-input").value = "";
      $("batch-files-pill").classList.add("hidden");
    }}
  }});
  $("batch-folder-input").addEventListener("change", () => {{
    if ($("batch-folder-input").files && $("batch-folder-input").files.length) {{
      onBatchFiles(Array.from($("batch-folder-input").files));
    }}
  }});
  $("btn-batch-browse-files").addEventListener("click", () => $("batch-files-input").click());
  $("btn-batch-browse-dir").addEventListener("click", () => $("batch-folder-input").click());
  $("btn-batch-run").addEventListener("click", runBatchAudit);
  $("btn-batch-clear").addEventListener("click", () => {{
    STATE.batch = {{ files: [], reportId: null, data: null }};
    $("batch-dir-input").value = "";
    $("batch-changed-since").value = "";
    $("batch-files-input").value = "";
    $("batch-folder-input").value = "";
    $("batch-files-pill").classList.add("hidden");
    $("batch-results").classList.add("hidden");
    showErr("batch-error", "");
  }});
  $("batch-flt-status").addEventListener("change", renderBatchTable);
  $("batch-flt-search").addEventListener("input", renderBatchTable);
  $("btn-batch-dl-json").addEventListener("click", () => STATE.batch.reportId && triggerUrlDownload(`/api/reports/${{STATE.batch.reportId}}/json`));
  $("btn-batch-dl-html").addEventListener("click", () => STATE.batch.reportId && triggerUrlDownload(`/api/reports/${{STATE.batch.reportId}}/html?lang=${{STATE.lang}}`));
  $("btn-batch-dl-sarif").addEventListener("click", () => STATE.batch.reportId && triggerUrlDownload(`/api/reports/${{STATE.batch.reportId}}/sarif`));
  $("btn-batch-dl-badge").addEventListener("click", () => STATE.batch.reportId && triggerUrlDownload(`/api/reports/${{STATE.batch.reportId}}/badge`));
  $("btn-batch-pr-md").addEventListener("click", async () => {{
    if (!STATE.batch.reportId) return;
    try {{
      const d = await apiJson(`/api/reports/${{STATE.batch.reportId}}/pr?lang=${{STATE.lang}}`);
      $("batch-pr-text").textContent = d.markdown || "";
      $("batch-pr-drawer").classList.remove("hidden");
      await copyClipboard(d.markdown || "", "Batch PR Markdown copied");
    }} catch (err) {{ toast(err.message, "err"); }}
  }});
  $("btn-batch-pr-copy").addEventListener("click", () => copyClipboard($("batch-pr-text").textContent || "", "Batch PR Markdown copied"));

  // Repair wiring
  wireDropzone($("repair-dropzone"), $("repair-file-input"), (files) => {{
    const f = files[0];
    if (!f) return;
    if (!_isBlendFilename(f.name)) {{
      showErr("repair-error", t("err_repair_blend_only"));
      $("repair-file-input").value = "";
      return;
    }}
    showErr("repair-error", "");
    STATE.repair.file = f;
    STATE.repair.uploadId = null;
    STATE.repair.assetPath = null;
    $("repair-path-input").value = "";
    $("repair-file-pill").textContent = f.name;
    $("repair-file-pill").classList.remove("hidden");
  }});
  $("repair-path-input").addEventListener("input", () => {{
    if ($("repair-path-input").value.trim()) {{
      STATE.repair.file = null;
      STATE.repair.uploadId = null;
      STATE.repair.assetPath = null;
      $("repair-file-input").value = "";
      $("repair-file-pill").classList.add("hidden");
    }}
  }});
  $("btn-repair-browse").addEventListener("click", () => $("repair-file-input").click());
  $("btn-repair-demo-blend").addEventListener("click", loadAndPreviewRepairDemo);
  $("btn-repair-plan").addEventListener("click", previewRepairPlan);
  $("btn-repair-clear").addEventListener("click", () => {{
    STATE.repair = {{ file: null, uploadId: null, assetPath: null, plan: null, repairedArtId: null, postReportId: null }};
    $("repair-file-input").value = "";
    $("repair-path-input").value = "";
    $("repair-file-pill").classList.add("hidden");
    $("repair-plan-box").classList.add("hidden");
    $("repair-apply-box").classList.add("hidden");
    $("repair-confirm-bar").classList.remove("show");
    $("btn-repair-apply-ask").disabled = true;
    showErr("repair-error", "");
  }});
  $("btn-repair-apply-ask").addEventListener("click", () => $("repair-confirm-bar").classList.add("show"));
  $("btn-repair-apply-cancel").addEventListener("click", () => $("repair-confirm-bar").classList.remove("show"));
  $("btn-repair-apply-confirm").addEventListener("click", applyApprovedRepair);
  $("btn-repair-dl-file").addEventListener("click", () => STATE.repair.repairedArtId && triggerUrlDownload(`/api/artifacts/${{STATE.repair.repairedArtId}}`));
  $("btn-repair-dl-html").addEventListener("click", () => STATE.repair.postReportId && triggerUrlDownload(`/api/reports/${{STATE.repair.postReportId}}/html?lang=${{STATE.lang}}`));

  // Compare wiring
  wireDropzone($("cmp-v1-dropzone"), $("cmp-v1-input"), (files) => {{
    STATE.compare.v1File = files[0];
    $("cmp-v1-path").value = "";
    $("cmp-v1-pill").textContent = files[0].name;
    $("cmp-v1-pill").classList.remove("hidden");
  }});
  wireDropzone($("cmp-v2-dropzone"), $("cmp-v2-input"), (files) => {{
    STATE.compare.v2File = files[0];
    $("cmp-v2-path").value = "";
    $("cmp-v2-pill").textContent = files[0].name;
    $("cmp-v2-pill").classList.remove("hidden");
  }});
  $("cmp-v1-path").addEventListener("input", () => {{
    if ($("cmp-v1-path").value.trim()) {{
      STATE.compare.v1File = null;
      $("cmp-v1-input").value = "";
      $("cmp-v1-pill").classList.add("hidden");
    }}
  }});
  $("cmp-v2-path").addEventListener("input", () => {{
    if ($("cmp-v2-path").value.trim()) {{
      STATE.compare.v2File = null;
      $("cmp-v2-input").value = "";
      $("cmp-v2-pill").classList.add("hidden");
    }}
  }});
  $("btn-cmp-v1-browse").addEventListener("click", () => $("cmp-v1-input").click());
  $("btn-cmp-v2-browse").addEventListener("click", () => $("cmp-v2-input").click());
  $("btn-cmp-run").addEventListener("click", runCompareDiff);
  $("btn-cmp-clear").addEventListener("click", () => {{
    STATE.compare = {{ v1File: null, v2File: null, reportId: null, data: null, overlayMode: false }};
    $("cmp-v1-input").value = "";
    $("cmp-v2-input").value = "";
    $("cmp-v1-path").value = "";
    $("cmp-v2-path").value = "";
    $("cmp-v1-pill").classList.add("hidden");
    $("cmp-v2-pill").classList.add("hidden");
    $("cmp-results").classList.add("hidden");
    showErr("cmp-error", "");
  }});
  $("btn-cmp-toggle-vdiff").addEventListener("click", () => {{ STATE.compare.overlayMode = !STATE.compare.overlayMode; renderCompareVisualDiff(); }});
  $("btn-cmp-dl-json").addEventListener("click", () => STATE.compare.reportId && triggerUrlDownload(`/api/reports/${{STATE.compare.reportId}}/json`));
  $("btn-cmp-dl-html").addEventListener("click", () => STATE.compare.reportId && triggerUrlDownload(`/api/reports/${{STATE.compare.reportId}}/html?lang=${{STATE.lang}}`));

  // Catalog wiring
  $("catalog-search").addEventListener("input", renderRulesTable);
  $("catalog-flt-format").addEventListener("change", renderRulesTable);
  $("catalog-flt-scope").addEventListener("change", renderRulesTable);
  $("btn-profile-use-scan").addEventListener("click", () => {{
    if (!STATE.selectedProfileId) return;
    $("scan-profile").value = STATE.selectedProfileId;
    switchView("scan");
    toast("Selected profile: " + STATE.selectedProfileId, "ok");
  }});
  $("btn-profile-copy-yaml").addEventListener("click", () => copyClipboard(STATE.selectedProfileYaml, "Profile YAML copied"));
  $("btn-profile-dl-yaml").addEventListener("click", () => downloadBlob(STATE.selectedProfileYaml, `${{STATE.selectedProfileId || "policy"}}.yaml`, "text/yaml;charset=utf-8"));

  // Tools wiring
  $("btn-doctor-refresh").addEventListener("click", () => refreshDoctor(true));
  $("judge-provider").addEventListener("change", () => {{
    $("judge-model").value = "";
    updateJudgeModelPresets();
  }});
  updateJudgeModelPresets();
  wireDropzone($("judge-dropzone"), $("judge-file-input"), (files) => {{
    STATE.judge.file = files[0];
    $("judge-file-pill").textContent = files[0].name;
    $("judge-file-pill").classList.remove("hidden");
  }});
  $("btn-judge-browse").addEventListener("click", () => $("judge-file-input").click());
  $("btn-judge-ref-browse").addEventListener("click", () => $("judge-ref-input").click());
  $("judge-ref-input").addEventListener("change", () => {{
    if ($("judge-ref-input").files && $("judge-ref-input").files.length) {{
      STATE.judge.refFile = $("judge-ref-input").files[0];
      $("judge-ref-name").textContent = STATE.judge.refFile.name;
    }}
  }});
  $("btn-judge-dry").addEventListener("click", () => runJudge(true));
  $("btn-judge-live").addEventListener("click", () => runJudge(false));
  $("btn-judge-clear").addEventListener("click", () => {{
    STATE.judge = {{ file: null, refFile: null }};
    $("judge-file-input").value = "";
    $("judge-ref-input").value = "";
    $("judge-file-pill").classList.add("hidden");
    $("judge-ref-name").textContent = "";
    $("judge-prompt").value = "";
    $("judge-output-box").classList.add("hidden");
    showErr("judge-error", "");
  }});

  $("btn-init-gen").addEventListener("click", () => generateStarterConfig(true));
  $("init-preset").addEventListener("change", () => generateStarterConfig(false));
  $("btn-init-copy").addEventListener("click", () => copyClipboard(STATE.initYaml, ".blendgate.yaml copied"));
  $("btn-init-dl").addEventListener("click", () => downloadBlob(STATE.initYaml, ".blendgate.yaml", "text/yaml;charset=utf-8"));

  loadCatalogAndDoctor();
}});
</script>
</body>
</html>
"""

"""Zero-external-dependency, bilingual (EN/ZH) single-file HTML Acceptance & Visual Diff Report."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from blendgate import __version__


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""), quote=True)


def _fmt_json_compact(val: Any) -> str:
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    return str(val if val is not None else "")


_I18N: dict[str, dict[str, str]] = {
    "en": {
        "report_title": "BlendGate Acceptance Report",
        "reg_title": "BlendGate Regression Diff Report",
        "kpi_pass_rate": "Pass Rate",
        "kpi_score": "Health Score",
        "kpi_score_meta": "0–100 deterministic score",
        "kpi_vram": "Est. GPU VRAM",
        "kpi_vram_meta": "BCn/ASTC + mipmaps",
        "kpi_errors": "Errors (Blocking)",
        "kpi_errors_meta": "Gate fail_on threshold",
        "kpi_warnings": "Warnings",
        "kpi_warnings_meta": "Advisory findings",
        "kpi_nc": "Not Checked / Waived",
        "kpi_nc_meta": "Explicitly skipped or waived",
        "kpi_runtime": "Runtime",
        "sec_assets": "Asset Summary",
        "sec_thumbs": "Visual Evidence Thumbnails",
        "sec_vlm": "Frontier VLM Visual Critique (Gen3DEval 4-Axis Rubric)",
        "sec_findings": "Revision Checklist & Findings",
        "sec_policy": "Resolved Policy Snapshot",
        "th_asset": "Asset",
        "th_status": "Status",
        "th_score": "Score",
        "th_objects": "Objects",
        "th_triangles": "Triangles",
        "th_vram": "Est. VRAM",
        "th_errors": "Errors",
        "th_warnings": "Warnings",
        "th_nc": "NC / Waived",
        "th_duration": "Duration",
        "th_severity": "Severity",
        "th_asset_obj": "Asset / Object",
        "th_rule": "Rule ID",
        "th_summary": "Summary & Fix Hint",
        "th_observed": "Observed",
        "th_expected": "Expected",
        "flt_all_assets": "All Assets",
        "flt_all_sevs": "All Severities",
        "flt_error": "Error",
        "flt_warning": "Warning",
        "flt_waived": "Waived",
        "flt_nc": "Not Checked",
        "flt_info": "Info",
        "flt_all_rules": "All Rules",
        "flt_search_ph": "Search object, rule, or summary...",
        "btn_copy_md": "Copy Markdown Revision Checklist",
        "btn_copy_reg": "Copy Regression Summary (MD)",
        "empty_assets": "No assets discovered.",
        "empty_findings": "Zero findings — asset(s) fully compliant!",
        "toast_copied": "Copied Markdown revision checklist!",
        "toast_reg_copied": "Copied Markdown regression report!",
        "kpi_regressions": "Regressions",
        "kpi_regressions_meta": "Blocking quality regressions",
        "kpi_matched": "Matched Objects",
        "kpi_total_tris": "Total Triangles",
        "kpi_hash_changed": "File Hash Changed",
        "kpi_hash_meta": "Hash change alone never fails gate",
        "sec_visual_diff": "Visual Diff (v1 Baseline vs v2 Candidate)",
        "sec_regressions": "Detected Regressions",
        "sec_obj_diffs": "Matched Object Metric Diffs",
        "th_object": "Object",
        "th_dimension": "Dimension",
        "th_desc": "Summary",
        "th_v1": "Baseline (v1)",
        "th_v2": "Candidate (v2)",
        "th_obj_match": "Object Match",
        "th_pivot_shift": "Pivot Shift",
        "th_uv_lost": "UV Layers Lost",
        "th_tex_changes": "Texture Changes",
        "empty_regressions": "No structural regressions detected!",
        "empty_matched": "No matched objects.",
        "mode_side_by_side": "Side-by-Side",
        "mode_overlay": "Overlay Slider",
        "lbl_v1": "v1 Baseline",
        "lbl_v2": "v2 Candidate",
        "lbl_blend": "Blend v1 -> v2:",
        "md_header": "# BlendGate Revision Checklist",
        "md_policy": "- Policy:",
        "md_count": "- Filtered Items:",
        "md_fix": "Fix:",
        "md_reg_header": "# BlendGate Regression Diff Summary",
        "yes": "Yes",
        "no": "No",
    },
    "zh": {
        "report_title": "BlendGate 资产质量验收单",
        "reg_title": "BlendGate 版本回归对比报告",
        "kpi_pass_rate": "通过率",
        "kpi_score": "健康评分",
        "kpi_score_meta": "0–100 确定性质量分",
        "kpi_vram": "预估显存 (VRAM)",
        "kpi_vram_meta": "按 BCn/ASTC + Mipmap 估算",
        "kpi_errors": "阻断错误 (Error)",
        "kpi_errors_meta": "门禁阻断阈值",
        "kpi_warnings": "警告 (Warning)",
        "kpi_warnings_meta": "建议优化项",
        "kpi_nc": "未检查 / 已豁免",
        "kpi_nc_meta": "显式跳过或审核豁免项",
        "kpi_runtime": "运行环境",
        "sec_assets": "资产总览",
        "sec_thumbs": "多视角证据缩略图",
        "sec_vlm": "前沿多模态 VLM 视觉评审（Gen3DEval 四维量表）",
        "sec_findings": "返修清单与详细问题",
        "sec_policy": "生效策略快照",
        "th_asset": "资产文件",
        "th_status": "状态",
        "th_score": "评分",
        "th_objects": "检查对象",
        "th_triangles": "三角面数",
        "th_vram": "预估显存",
        "th_errors": "错误",
        "th_warnings": "警告",
        "th_nc": "未检/豁免",
        "th_duration": "耗时",
        "th_severity": "严重级别",
        "th_asset_obj": "资产 / 对象路径",
        "th_rule": "规则 ID",
        "th_summary": "问题描述与修复建议",
        "th_observed": "实测值",
        "th_expected": "规范要求",
        "flt_all_assets": "全部资产",
        "flt_all_sevs": "全部严重级别",
        "flt_error": "阻断错误 (Error)",
        "flt_warning": "警告 (Warning)",
        "flt_waived": "已豁免 (Waived)",
        "flt_nc": "未检查 (Not Checked)",
        "flt_info": "信息 (Info)",
        "flt_all_rules": "全部规则",
        "flt_search_ph": "搜索对象名、规则 ID 或问题关键词...",
        "btn_copy_md": "一键复制 Markdown 返修清单",
        "btn_copy_reg": "一键复制回归对比清单 (MD)",
        "empty_assets": "未发现可扫描的 3D 资产。",
        "empty_findings": "零违规项 — 资产完全符合交付规范！",
        "toast_copied": "已复制中文 Markdown 返修清单到剪贴板！",
        "toast_reg_copied": "已复制 Markdown 回归对比报告到剪贴板！",
        "kpi_regressions": "回归退化项",
        "kpi_regressions_meta": "触发门禁阻断的退化",
        "kpi_matched": "匹配对象数",
        "kpi_total_tris": "总三角面变化",
        "kpi_hash_changed": "文件 Hash 变化",
        "kpi_hash_meta": "仅重存导致的 Hash 变化绝不误报",
        "sec_visual_diff": "视觉并排 / 叠层对比（v1 基线 vs v2 候选）",
        "sec_regressions": "检测到的结构回归",
        "sec_obj_diffs": "匹配对象量化指标差异",
        "th_object": "对象名称",
        "th_dimension": "退化维度",
        "th_desc": "回归说明",
        "th_v1": "基线值 (v1)",
        "th_v2": "候选值 (v2)",
        "th_obj_match": "对象匹配关系",
        "th_pivot_shift": "原点偏移",
        "th_uv_lost": "丢失 UV 层",
        "th_tex_changes": "贴图变更",
        "empty_regressions": "未检测到结构性质量退化！",
        "empty_matched": "无匹配对象。",
        "mode_side_by_side": "并排对比",
        "mode_overlay": "叠层滑动对比",
        "lbl_v1": "v1 基线版",
        "lbl_v2": "v2 候选版",
        "lbl_blend": "叠层透明度 (v1 -> v2)：",
        "md_header": "# BlendGate 资产返修清单",
        "md_policy": "- 验收策略：",
        "md_count": "- 当前筛选问题数：",
        "md_fix": "修复建议：",
        "md_reg_header": "# BlendGate 版本回归对比清单",
        "yes": "是",
        "no": "否",
    },
}


_BASE_CSS = """
:root {
  color-scheme: dark;
  --bg: #101215;
  --surface: #181c21;
  --surface-alt: #14171b;
  --border: #272d36;
  --text: #e6eaf0;
  --muted: #8b95a5;
  --pass: #2ea043;
  --pass-bg: rgba(46,160,67,0.14);
  --fail: #dc4646;
  --fail-bg: rgba(220,70,70,0.15);
  --warn: #d29922;
  --warn-bg: rgba(210,153,34,0.15);
  --info: #58a6ff;
  --info-bg: rgba(88,166,255,0.13);
  --nc: #9ca3af;
  --nc-bg: rgba(156,163,175,0.14);
  --accent: #2f6feb;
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
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", Roboto, Arial, sans-serif;
  background: var(--bg);
  color: var(--text);
  font-size: 13px;
  line-height: 1.48;
  padding: 20px;
}
.container { max-width: 1340px; margin: 0 auto; }
header {
  display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
  gap: 14px; border-bottom: 1px solid var(--border); padding-bottom: 14px; margin-bottom: 18px;
}
.brand h1 { margin: 0; font-size: 20px; font-weight: 600; letter-spacing: -0.01em; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.brand .sub { color: var(--muted); font-size: 12.5px; margin-top: 3px; }
.studio-pill {
  font-size: 11.5px; font-weight: 600; padding: 2px 8px; border-radius: 3px;
  background: #1e232a; color: var(--text); border: 1px solid #38414e;
}
.header-actions { display: flex; align-items: center; gap: 8px; }
.lang-toggle {
  display: inline-flex; background: #111418; border: 1px solid var(--border);
  border-radius: 4px; overflow: hidden;
}
.lang-toggle button {
  background: transparent; color: var(--muted); border: none; padding: 5px 10px;
  font-size: 11.5px; font-weight: 600; cursor: pointer;
}
.lang-toggle button.active { background: #1e232a; color: #fff; }
.badge {
  display: inline-flex; align-items: center; padding: 2px 8px; border-radius: 3px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.03em;
}
.badge-pass { background: var(--pass-bg); color: #4ade80; border: 1px solid rgba(46,160,67,0.35); }
.badge-fail, .badge-error, .badge-regression_fail { background: var(--fail-bg); color: #f87171; border: 1px solid rgba(220,70,70,0.35); }
.badge-warning { background: var(--warn-bg); color: #fbbf24; border: 1px solid rgba(210,153,34,0.35); }
.badge-incomplete, .badge-not_checked { background: var(--nc-bg); color: var(--nc); border: 1px solid rgba(156,163,175,0.35); }
.badge-waived { background: rgba(20,184,166,0.14); color: #2dd4bf; border: 1px solid rgba(20,184,166,0.35); }
.badge-info { background: var(--info-bg); color: var(--info); border: 1px solid rgba(88,166,255,0.3); }

.kpi-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 8px; margin-bottom: 18px;
}
.kpi {
  background: var(--surface); border: 1px solid var(--border); border-radius: 4px; padding: 11px 13px;
}
.kpi .label { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
.kpi .value { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-variant-numeric: tabular-nums; font-size: 20px; font-weight: 700; margin-top: 4px; }
.kpi .meta { font-size: 11.5px; color: var(--muted); margin-top: 3px; word-break: break-all; }

.toolbar {
  display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
  background: var(--surface); border: 1px solid var(--border); border-radius: 4px;
  padding: 10px 12px; margin-bottom: 14px;
}
.toolbar select, .toolbar input[type="text"] {
  background: #111418; color: var(--text); border: 1px solid var(--border);
  border-radius: 4px; padding: 6px 9px; font-size: 12.5px;
}
.toolbar input[type="text"] { flex: 1; min-width: 180px; }
.btn {
  background: var(--accent); color: #fff; border: 1px solid var(--accent); border-radius: 4px;
  padding: 6px 12px; font-size: 12.5px; font-weight: 500; cursor: pointer;
}
.btn:hover { filter: brightness(1.08); }
.btn-secondary { background: #1e232a; border: 1px solid #38414e; color: var(--text); }

.section-title { font-size: 14px; font-weight: 600; margin: 20px 0 8px; display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 4px;
  overflow: hidden; margin-bottom: 14px;
}
table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
th { background: var(--surface-alt); color: var(--muted); font-weight: 600; font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; }
tr:last-child td { border-bottom: none; }
code {
  background: #111418; border: 1px solid var(--border); border-radius: 3px;
  padding: 1px 4px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11.5px;
}
.thumbs-grid { display: flex; flex-wrap: wrap; gap: 10px; padding: 12px; }
.thumb-card {
  background: #111418; border: 1px solid var(--border); border-radius: 4px; padding: 6px; width: 210px;
}
.thumb-card img { width: 100%; height: auto; border-radius: 2px; display: block; }
.thumb-card .cap { font-size: 11.5px; color: var(--muted); margin-top: 5px; word-break: break-all; }

.vdiff-wrap { padding: 14px; display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 14px; }
.vdiff-card { background: #111418; border: 1px solid var(--border); border-radius: 4px; padding: 10px; }
.vdiff-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; gap: 8px; }
.vdiff-sbs { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.vdiff-sbs figure { margin: 0; }
.vdiff-sbs img { width: 100%; border-radius: 3px; border: 1px solid var(--border); display: block; }
.vdiff-sbs figcaption { font-size: 11.5px; color: var(--muted); margin-top: 4px; text-align: center; }
.vdiff-overlay { display: none; }
.vdiff-stage { position: relative; width: 100%; aspect-ratio: 4/3; border-radius: 3px; overflow: hidden; border: 1px solid var(--border); background: #000; }
.vdiff-stage img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
.vdiff-slider-row { display: flex; align-items: center; gap: 8px; margin-top: 6px; font-size: 12px; color: var(--muted); }
.vdiff-slider-row input[type="range"] { flex: 1; }

details { background: var(--surface); border: 1px solid var(--border); border-radius: 4px; padding: 10px 12px; margin-bottom: 12px; }
summary { cursor: pointer; font-weight: 600; }
pre {
  background: #111418; border: 1px solid var(--border); border-radius: 4px;
  padding: 10px; overflow-x: auto; font-size: 11.5px; color: #cbd5e1;
}
.toast {
  position: fixed; bottom: 18px; right: 18px; background: #1e232a; color: var(--text);
  border: 1px solid var(--pass); padding: 8px 14px; border-radius: 4px; font-weight: 600; display: none; box-shadow: 0 8px 24px rgba(0,0,0,0.45); z-index: 99;
}
.delta-pos { color: var(--fail); font-weight: 700; }
.delta-neg { color: var(--pass); font-weight: 700; }
.muted { color: var(--muted); }
"""


def _resolve_initial_lang(report: dict[str, Any], lang: str | None) -> str:
    if lang in {"en", "zh"}:
        return lang
    pol_lang = (report.get("resolved_policy") or {}).get("report", {}).get("language")
    if pol_lang in {"en", "zh"}:
        return str(pol_lang)
    return "en"


def _i18n_script_block(initial_lang: str) -> str:
    i18n_json = json.dumps(_I18N, ensure_ascii=False).replace("</", "<\\/")
    return f"""
const BG_I18N = {i18n_json};
let BG_LANG = {json.dumps(initial_lang)};

function t(key) {{
  return (BG_I18N[BG_LANG] && BG_I18N[BG_LANG][key]) || BG_I18N.en[key] || key;
}}

function setLang(lang) {{
  BG_LANG = (lang === 'zh') ? 'zh' : 'en';
  document.documentElement.lang = BG_LANG;
  document.querySelectorAll('[data-i18n]').forEach(el => {{
    const k = el.getAttribute('data-i18n');
    if (k) el.textContent = t(k);
  }});
  document.querySelectorAll('[data-i18n-ph]').forEach(el => {{
    const k = el.getAttribute('data-i18n-ph');
    if (k) el.setAttribute('placeholder', t(k));
  }});
  document.querySelectorAll('.lang-toggle button').forEach(btn => {{
    btn.classList.toggle('active', btn.dataset.lang === BG_LANG);
  }});
}}

function showToast(msg) {{
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = msg;
  el.style.display = 'block';
  setTimeout(() => el.style.display = 'none', 2600);
}}

function copyText(text, successMsg) {{
  if (navigator.clipboard && navigator.clipboard.writeText) {{
    navigator.clipboard.writeText(text).then(() => showToast(successMsg)).catch(() => fallbackCopy(text, successMsg));
  }} else {{
    fallbackCopy(text, successMsg);
  }}
}}

function fallbackCopy(text, successMsg) {{
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  try {{ document.execCommand('copy'); showToast(successMsg); }}
  catch (e) {{ prompt('Copy Markdown below:', text); }}
  document.body.removeChild(ta);
}}
"""


def _json_for_script(obj: Any) -> str:
    """Serialize any Python object into an HTML `<script>`-safe JSON literal."""
    from blendgate.reports.json_report import sanitize_json_value

    raw = json.dumps(sanitize_json_value(obj), ensure_ascii=False, allow_nan=False)
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _render_findings_script(findings_json: str, title: str, policy_id: str, initial_lang: str) -> str:
    safe_json = findings_json.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f"""
<script>
{_i18n_script_block(initial_lang)}
const BG_FINDINGS = {safe_json};
const BG_REPORT_TITLE = {_json_for_script(title)};
const BG_POLICY_ID = {_json_for_script(policy_id)};

function getFiltered() {{
  const asset = document.getElementById('flt-asset')?.value || '';
  const sev = document.getElementById('flt-sev')?.value || '';
  const rule = document.getElementById('flt-rule')?.value || '';
  const q = (document.getElementById('flt-search')?.value || '').trim().toLowerCase();
  return BG_FINDINGS.filter(f => {{
    if (asset && f.asset !== asset) return false;
    if (sev === 'not_checked' && f.status !== 'not_checked') return false;
    if (sev === 'waived' && f.status !== 'waived') return false;
    if (sev && sev !== 'not_checked' && sev !== 'waived' && (f.status === 'not_checked' || f.status === 'waived' || f.severity !== sev)) return false;
    if (rule && f.rule_id !== rule) return false;
    if (q) {{
      const hay = (f.asset + ' ' + f.object_path + ' ' + f.rule_id + ' ' + f.summary + ' ' + (f.hint || '')).toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});
}}

function applyFilters() {{
  const rows = document.querySelectorAll('#findings-table tbody tr[data-idx]');
  const matched = new Set(getFiltered().map(f => String(f._idx)));
  let visible = 0;
  rows.forEach(tr => {{
    const show = matched.has(tr.dataset.idx);
    tr.style.display = show ? '' : 'none';
    if (show) visible++;
  }});
  const countEl = document.getElementById('visible-count');
  if (countEl) countEl.textContent = visible + ' / ' + BG_FINDINGS.length;
}}

function copyMarkdownChecklist() {{
  const items = getFiltered().filter(f => f.status !== 'pass' && f.status !== 'waived');
  const grouped = {{}};
  items.forEach(f => {{
    if (!grouped[f.asset]) grouped[f.asset] = [];
    grouped[f.asset].push(f);
  }});
  const lines = [
    t('md_header') + ' — ' + BG_REPORT_TITLE,
    t('md_policy') + ' `' + BG_POLICY_ID + '`',
    t('md_count') + ' ' + items.length,
    ''
  ];
  Object.keys(grouped).sort().forEach(asset => {{
    lines.push('## ' + asset);
    grouped[asset].forEach(f => {{
      const tag = f.status === 'not_checked' ? 'NOT_CHECKED' : f.severity.toUpperCase();
      lines.push('- [ ] **[' + tag + ']** `' + f.rule_id + '` @ `' + f.object_path + '`: ' + f.summary);
      if (f.hint) lines.push('  - _' + t('md_fix') + '_ ' + f.hint);
    }});
    lines.push('');
  }});
  copyText(lines.join('\\n'), t('toast_copied'));
}}

window.addEventListener('DOMContentLoaded', () => {{
  setLang(BG_LANG);
  ['flt-asset', 'flt-sev', 'flt-rule'].forEach(id => {{
    const el = document.getElementById(id);
    if (el) el.addEventListener('change', applyFilters);
  }});
  const s = document.getElementById('flt-search');
  if (s) s.addEventListener('input', applyFilters);
  applyFilters();
}});
</script>
"""


def _render_scan_or_batch_html(report: dict[str, Any], *, is_batch: bool, lang: str | None = None) -> str:
    init_lang = _resolve_initial_lang(report, lang)
    tr = _I18N[init_lang]

    if is_batch:
        assets = report.get("assets", []) or []
        title = Path(str(report.get("root_directory", ""))).name or "Assets"
        generated_at = report.get("generated_at", "")
        summary = report.get("summary", {}) or {}
        total_assets = int(summary.get("total_assets", len(assets)))
        passed_assets = int(summary.get("passed_assets", 0))
        pass_rate = summary.get("pass_rate_pct", 100.0 if total_assets == 0 else round(passed_assets / total_assets * 100, 1))
        total_errors = int(summary.get("total_errors", 0))
        total_warnings = int(summary.get("total_warnings", 0))
        total_nc = int(summary.get("total_not_checked", 0))
        total_waived = int(summary.get("total_waived", 0))
        avg_score = float(summary.get("average_quality_score", 100.0 if total_errors == 0 else 0.0))
        score_grade = "A" if (avg_score >= 90 and total_errors == 0) else ("B" if (avg_score >= 75 and total_errors == 0) else ("C" if avg_score >= 60 else ("D" if avg_score >= 40 else "F")))
        total_vram_mb = float(summary.get("total_estimated_vram_mb", 0.0))
        blender_ver = report.get("blender_version", "unknown")
    else:
        assets = [report]
        title = Path(str(report.get("asset_path", ""))).name
        generated_at = report.get("scanned_at", "")
        total_assets = 1
        passed_assets = 1 if report.get("status") == "pass" else 0
        pass_rate = 100.0 if passed_assets == 1 else 0.0
        s = report.get("summary", {}) or {}
        total_errors = int(s.get("errors", 0))
        total_warnings = int(s.get("warnings", 0))
        total_nc = int(s.get("not_checked", 0))
        total_waived = int(s.get("waived", 0))
        avg_score = float(s.get("quality_score", 100.0 if total_errors == 0 else 0.0))
        score_grade = str(s.get("quality_grade", "A" if total_errors == 0 else "F"))
        total_vram_mb = float(s.get("estimated_vram_mb", 0.0))
        blender_ver = report.get("blender_version", "unknown")

    overall_status = str(report.get("status", "unknown"))
    policy_id = str(report.get("policy_id", "unknown"))
    policy_hash = str(report.get("policy_hash", ""))
    short_hash = policy_hash[:12] if policy_hash else "n/a"
    studio_name = str((report.get("resolved_policy") or {}).get("report", {}).get("studio_name") or "")
    studio_pill = f"<span class='studio-pill'>{_esc(studio_name)}</span>" if studio_name else ""

    flat_findings: list[dict[str, Any]] = []
    thumbs_html_blocks: list[str] = []
    asset_rows_html: list[str] = []

    for a in assets:
        a_name = Path(str(a.get("asset_path", ""))).name
        a_status = str(a.get("status", "unknown"))
        a_sum = a.get("summary", {}) or {}
        cached_badge = ' <span class="badge badge-info">cached</span>' if a.get("from_cache") else ""
        inv = a.get("inventory") or []
        base_tris = sum(int(obj.get("triangles", 0)) for obj in inv)
        eval_tris = sum(max(int(obj.get("triangles", 0)), int(obj.get("evaluated_triangles", 0))) for obj in inv)
        tri_display = f"{base_tris:,}" if eval_tris == base_tris else f"{base_tris:,} <span class='muted'>(eval: {eval_tris:,})</span>"
        a_score = float(a_sum.get("quality_score", 100.0 if a_status == "pass" else 0.0))
        a_grade = str(a_sum.get("quality_grade", "A" if a_status == "pass" else "F"))
        a_vram = float(a_sum.get("estimated_vram_mb", 0.0))
        a_waived = int(a_sum.get("waived", 0))
        a_nc_waived = f"{int(a_sum.get('not_checked', 0))} / {a_waived}" if a_waived > 0 else f"{int(a_sum.get('not_checked', 0))}"
        asset_rows_html.append(
            f"<tr>"
            f"<td><strong>{_esc(a_name)}</strong>{cached_badge}<div class='muted' style='font-size:11px'>{_esc(a.get('asset_format', ''))} · {_esc(a.get('policy_id', ''))}</div></td>"
            f"<td><span class='badge badge-{_esc(a_status)}'>{_esc(a_status)}</span></td>"
            f"<td><strong>{a_score:.0f}</strong> <span class='muted'>({ _esc(a_grade) })</span></td>"
            f"<td>{int(a_sum.get('inspected_objects', 0))}</td>"
            f"<td>{tri_display}</td>"
            f"<td>{a_vram:.2f} MB</td>"
            f"<td>{int(a_sum.get('errors', 0))}</td>"
            f"<td>{int(a_sum.get('warnings', 0))}</td>"
            f"<td>{a_nc_waived}</td>"
            f"<td>{float(a.get('duration_ms', 0.0)):.1f} ms</td>"
            f"</tr>"
        )

        if a.get("status") == "error" and a.get("error"):
            flat_findings.append(
                {
                    "_idx": len(flat_findings),
                    "asset": a_name,
                    "object_path": "File",
                    "rule_id": "blendgate.execution_error",
                    "severity": "error",
                    "status": "fail",
                    "summary": str(a["error"]),
                    "observed": a.get("stderr_tail", "")[:200],
                    "expected": "Valid readable asset",
                    "hint": "Verify file integrity or Blender compatibility.",
                }
            )

        for f in a.get("findings", []) or []:
            flat_findings.append(
                {
                    "_idx": len(flat_findings),
                    "asset": a_name,
                    "object_path": str(f.get("object_path", "Scene")),
                    "rule_id": str(f.get("rule_id", "")),
                    "severity": str(f.get("severity", "info")),
                    "status": str(f.get("status", "fail")),
                    "summary": str(f.get("summary", "")),
                    "observed": _fmt_json_compact(f.get("observed")),
                    "expected": _fmt_json_compact(f.get("expected")),
                    "hint": str((f.get("fix") or {}).get("hint", "")),
                    "waiver": f.get("waiver"),
                }
            )

        for th in a.get("thumbnails", []) or []:
            src_uri = th.get("data_uri") or th.get("path") or ""
            if src_uri:
                thumbs_html_blocks.append(
                    f"<div class='thumb-card'>"
                    f"<img src='{_esc(src_uri)}' alt='{_esc(a_name)} {_esc(th.get('label', ''))}' />"
                    f"<div class='cap'><strong>{_esc(a_name)}</strong> · {_esc(th.get('label', 'view'))}</div>"
                    f"</div>"
                )

    unique_assets = sorted({f["asset"] for f in flat_findings})
    unique_rules = sorted({f["rule_id"] for f in flat_findings})

    asset_opts = "\n".join(f"<option value='{_esc(x)}'>{_esc(x)}</option>" for x in unique_assets)
    rule_opts = "\n".join(f"<option value='{_esc(x)}'>{_esc(x)}</option>" for x in unique_rules)

    finding_rows: list[str] = []
    for f in flat_findings:
        if f["status"] == "not_checked":
            sev_cls = "not_checked"
            sev_lbl = "not_checked"
        elif f["status"] == "waived":
            sev_cls = "waived"
            sev_lbl = "waived"
        else:
            sev_cls = f["severity"]
            sev_lbl = f["severity"]
        hint_html = f"<div class='muted' style='margin-top:4px;font-size:12px'>Fix: {_esc(f['hint'])}</div>" if f["hint"] else ""
        waiver = f.get("waiver")
        waiver_html = ""
        if isinstance(waiver, dict):
            exp_part = f" · expires {waiver.get('expires')}" if waiver.get("expires") else ""
            waiver_html = (
                f"<div style='margin-top:4px;font-size:12px;color:#2dd4bf'>"
                f"Waived: {_esc(waiver.get('reason', ''))} (by {_esc(waiver.get('approved_by', 'unspecified'))}{_esc(exp_part)})"
                f"</div>"
            )
        finding_rows.append(
            f"<tr data-idx='{f['_idx']}'>"
            f"<td><span class='badge badge-{_esc(sev_cls)}'>{_esc(sev_lbl)}</span></td>"
            f"<td><strong>{_esc(f['asset'])}</strong><div class='muted' style='font-size:12px'><code>{_esc(f['object_path'])}</code></div></td>"
            f"<td><code>{_esc(f['rule_id'])}</code></td>"
            f"<td>{_esc(f['summary'])}{waiver_html}{hint_html}</td>"
            f"<td><code>{_esc(f['observed'])}</code></td>"
            f"<td><code>{_esc(f['expected'])}</code></td>"
            f"</tr>"
        )

    vlm_section = ""
    vlm_rev = report.get("vlm_review")
    if isinstance(vlm_rev, dict):
        rubric = vlm_rev.get("rubric_scores") or {}
        rubric_pills = "".join(
            f"<div class='kpi'><div class='label'>{_esc(k.replace('_', ' '))}</div>"
            f"<div class='value' style='font-size:20px'>{_esc(v)} / 5</div></div>"
            for k, v in rubric.items()
        )
        verdict = str(vlm_rev.get("overall_verdict", "pass")).lower()
        v_cls = "pass" if verdict == "pass" else ("warning" if verdict == "warn" else "fail")
        vlm_section = (
            f"<div class='section-title'><span data-i18n='sec_vlm'>{_esc(tr['sec_vlm'])}</span>"
            f"<span class='badge badge-{v_cls}'>{_esc(verdict)} · {_esc(vlm_rev.get('overall_score', 0))}/100</span></div>"
            f"<div class='card' style='padding:16px'>"
            f"<div class='muted' style='font-size:12px;margin-bottom:8px'>Model: <code>{_esc(vlm_rev.get('provider'))}/{_esc(vlm_rev.get('model'))}</code> · Views: <code>{_esc(', '.join(vlm_rev.get('evaluated_views') or []))}</code></div>"
            f"<div style='margin-bottom:12px'>{_esc(vlm_rev.get('summary', ''))}</div>"
            f"<div class='kpi-grid' style='margin-bottom:0'>{rubric_pills}</div>"
            f"</div>"
        )

    thumbs_section = ""
    if thumbs_html_blocks:
        thumbs_section = (
            f"<div class='section-title'><span data-i18n='sec_thumbs'>{_esc(tr['sec_thumbs'])}</span></div>"
            f"<div class='card'><div class='thumbs-grid'>{''.join(thumbs_html_blocks)}</div></div>"
        )

    resolved_policy_section = ""
    if report.get("resolved_policy"):
        pretty_policy = json.dumps(report["resolved_policy"], indent=2, ensure_ascii=False)
        resolved_policy_section = (
            f"<details><summary><span data-i18n='sec_policy'>{_esc(tr['sec_policy'])}</span> (SHA-256: "
            f"<code>{_esc(short_hash)}</code>)</summary><pre>{_esc(pretty_policy)}</pre></details>"
        )

    og_desc = (
        f"BlendGate 3D Quality Gate ({overall_status.upper()}): score {avg_score:.1f}/100 ({score_grade}), "
        f"{total_errors} error(s), {total_warnings} warning(s) under policy {policy_id}."
    )
    return f"""<!DOCTYPE html>
<html lang="{_esc(init_lang)}">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>BlendGate — {_esc(title)}</title>
<meta name="description" content="{_esc(og_desc)}" />
<meta property="og:type" content="article" />
<meta property="og:site_name" content="BlendGate" />
<meta property="og:title" content="BlendGate — {_esc(title)}" />
<meta property="og:description" content="{_esc(og_desc)}" />
<meta name="twitter:card" content="summary" />
<meta name="twitter:title" content="BlendGate — {_esc(title)}" />
<meta name="twitter:description" content="{_esc(og_desc)}" />
<style>{_BASE_CSS}</style>
</head>
<body>
<div class="container">
  <header>
    <div class="brand">
      <h1><span data-i18n="report_title">{_esc(tr['report_title'])}</span> {studio_pill}</h1>
      <div class="sub">{_esc(title)} · Policy <code>{_esc(policy_id)}</code> (<code>{_esc(short_hash)}</code>) · {_esc(generated_at)}</div>
    </div>
    <div class="header-actions">
      <div class="lang-toggle">
        <button type="button" data-lang="en" class="{'active' if init_lang == 'en' else ''}" onclick="setLang('en')">EN</button>
        <button type="button" data-lang="zh" class="{'active' if init_lang == 'zh' else ''}" onclick="setLang('zh')">中文</button>
      </div>
      <span class="badge badge-{_esc(overall_status)}" style="font-size:14px;padding:6px 16px;">{_esc(overall_status)}</span>
    </div>
  </header>

  <div class="kpi-grid">
    <div class="kpi"><div class="label" data-i18n="kpi_pass_rate">{_esc(tr['kpi_pass_rate'])}</div><div class="value">{pass_rate:.1f}%</div><div class="meta">{passed_assets} / {total_assets}</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_score">{_esc(tr['kpi_score'])}</div><div class="value" style="color:{'var(--pass)' if score_grade in {'A','B'} else ('var(--warn)' if score_grade == 'C' else 'var(--fail)')}">{avg_score:.1f} <span style="font-size:16px">({_esc(score_grade)})</span></div><div class="meta" data-i18n="kpi_score_meta">{_esc(tr['kpi_score_meta'])}</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_errors">{_esc(tr['kpi_errors'])}</div><div class="value" style="color:var(--fail)">{total_errors}</div><div class="meta" data-i18n="kpi_errors_meta">{_esc(tr['kpi_errors_meta'])}</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_warnings">{_esc(tr['kpi_warnings'])}</div><div class="value" style="color:var(--warn)">{total_warnings}</div><div class="meta" data-i18n="kpi_warnings_meta">{_esc(tr['kpi_warnings_meta'])}</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_nc">{_esc(tr['kpi_nc'])}</div><div class="value" style="color:var(--nc)">{total_nc} / {total_waived}</div><div class="meta" data-i18n="kpi_nc_meta">{_esc(tr['kpi_nc_meta'])}</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_vram">{_esc(tr['kpi_vram'])}</div><div class="value" style="color:var(--info)">{total_vram_mb:.2f} MB</div><div class="meta" data-i18n="kpi_vram_meta">{_esc(tr['kpi_vram_meta'])}</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_runtime">{_esc(tr['kpi_runtime'])}</div><div class="value" style="font-size:15px;margin-top:8px;">{_esc(blender_ver)}</div><div class="meta">BlendGate v{_esc(__version__)}</div></div>
  </div>

  <div class="section-title"><span><span data-i18n="sec_assets">{_esc(tr['sec_assets'])}</span> ({total_assets})</span></div>
  <div class="card">
    <table>
      <thead><tr>
        <th data-i18n="th_asset">{_esc(tr['th_asset'])}</th>
        <th data-i18n="th_status">{_esc(tr['th_status'])}</th>
        <th data-i18n="th_score">{_esc(tr['th_score'])}</th>
        <th data-i18n="th_objects">{_esc(tr['th_objects'])}</th>
        <th data-i18n="th_triangles">{_esc(tr['th_triangles'])}</th>
        <th data-i18n="th_vram">{_esc(tr['th_vram'])}</th>
        <th data-i18n="th_errors">{_esc(tr['th_errors'])}</th>
        <th data-i18n="th_warnings">{_esc(tr['th_warnings'])}</th>
        <th data-i18n="th_nc">{_esc(tr['th_nc'])}</th>
        <th data-i18n="th_duration">{_esc(tr['th_duration'])}</th>
      </tr></thead>
      <tbody>{''.join(asset_rows_html) if asset_rows_html else f'<tr><td colspan="10" class="muted" data-i18n="empty_assets">{_esc(tr["empty_assets"])}</td></tr>'}</tbody>
    </table>
  </div>

  {thumbs_section}

  {vlm_section}

  <div class="section-title"><span><span data-i18n="sec_findings">{_esc(tr['sec_findings'])}</span> (<span id="visible-count">{len(flat_findings)}</span>)</span></div>
  <div class="toolbar">
    <select id="flt-asset"><option value="" data-i18n="flt_all_assets">{_esc(tr['flt_all_assets'])}</option>{asset_opts}</select>
    <select id="flt-sev">
      <option value="" data-i18n="flt_all_sevs">{_esc(tr['flt_all_sevs'])}</option>
      <option value="error" data-i18n="flt_error">{_esc(tr['flt_error'])}</option>
      <option value="warning" data-i18n="flt_warning">{_esc(tr['flt_warning'])}</option>
      <option value="waived" data-i18n="flt_waived">{_esc(tr['flt_waived'])}</option>
      <option value="not_checked" data-i18n="flt_nc">{_esc(tr['flt_nc'])}</option>
      <option value="info" data-i18n="flt_info">{_esc(tr['flt_info'])}</option>
    </select>
    <select id="flt-rule"><option value="" data-i18n="flt_all_rules">{_esc(tr['flt_all_rules'])}</option>{rule_opts}</select>
    <input id="flt-search" type="text" placeholder="{_esc(tr['flt_search_ph'])}" data-i18n-ph="flt_search_ph" />
    <button class="btn" type="button" onclick="copyMarkdownChecklist()" data-i18n="btn_copy_md">{_esc(tr['btn_copy_md'])}</button>
  </div>

  <div class="card">
    <table id="findings-table">
      <thead><tr>
        <th data-i18n="th_severity">{_esc(tr['th_severity'])}</th>
        <th data-i18n="th_asset_obj">{_esc(tr['th_asset_obj'])}</th>
        <th data-i18n="th_rule">{_esc(tr['th_rule'])}</th>
        <th data-i18n="th_summary">{_esc(tr['th_summary'])}</th>
        <th data-i18n="th_observed">{_esc(tr['th_observed'])}</th>
        <th data-i18n="th_expected">{_esc(tr['th_expected'])}</th>
      </tr></thead>
      <tbody>{''.join(finding_rows) if finding_rows else f'<tr><td colspan="6" class="muted" data-i18n="empty_findings">{_esc(tr["empty_findings"])}</td></tr>'}</tbody>
    </table>
  </div>

  {resolved_policy_section}
</div>
<div id="toast" class="toast"></div>
{_render_findings_script(json.dumps(flat_findings, ensure_ascii=False), title, policy_id, init_lang)}
</body>
</html>
"""


def render_scan_html(scan_report: dict[str, Any], *, lang: str | None = None) -> str:
    """Render a standalone zero-dependency bilingual HTML report for a single asset scan."""
    return _render_scan_or_batch_html(scan_report, is_batch=False, lang=lang)


def render_batch_html(batch_report: dict[str, Any], *, lang: str | None = None) -> str:
    """Render a standalone zero-dependency bilingual HTML delivery report for a batch audit."""
    return _render_scan_or_batch_html(batch_report, is_batch=True, lang=lang)


def _build_visual_diff_section(diff_report: dict[str, Any], tr: dict[str, str]) -> str:
    base_thumbs = {str(t.get("label", idx)): (t.get("data_uri") or t.get("path") or "") for idx, t in enumerate(diff_report.get("baseline_thumbnails") or [])}
    cand_thumbs = {str(t.get("label", idx)): (t.get("data_uri") or t.get("path") or "") for idx, t in enumerate(diff_report.get("candidate_thumbnails") or [])}
    all_labels = [lb for lb in list(dict.fromkeys([*base_thumbs.keys(), *cand_thumbs.keys()])) if base_thumbs.get(lb) or cand_thumbs.get(lb)]
    if not all_labels:
        return ""

    cards_html: list[str] = []
    for idx, label in enumerate(all_labels):
        u1 = base_thumbs.get(label, "")
        u2 = cand_thumbs.get(label, "")
        card_id = f"vdiff-{idx}"
        img1_sbs = f"<img src='{_esc(u1)}' alt='v1 {_esc(label)}' />" if u1 else "<div class='muted' style='padding:24px;text-align:center'>n/a</div>"
        img2_sbs = f"<img src='{_esc(u2)}' alt='v2 {_esc(label)}' />" if u2 else "<div class='muted' style='padding:24px;text-align:center'>n/a</div>"

        overlay_block = ""
        mode_btn = ""
        if u1 and u2:
            mode_btn = (
                f"<button type='button' class='btn btn-secondary' style='padding:4px 10px;font-size:12px;' "
                f"onclick=\"toggleVdiff('{card_id}', this)\" data-mode='sbs' data-i18n='mode_overlay'>{_esc(tr['mode_overlay'])}</button>"
            )
            overlay_block = (
                f"<div class='vdiff-overlay' id='{card_id}-ov'>"
                f"  <div class='vdiff-stage'>"
                f"    <img src='{_esc(u1)}' alt='v1 {_esc(label)}' />"
                f"    <img src='{_esc(u2)}' alt='v2 {_esc(label)}' id='{card_id}-top' style='opacity:0.5;' />"
                f"  </div>"
                f"  <div class='vdiff-slider-row'>"
                f"    <span data-i18n='lbl_blend'>{_esc(tr['lbl_blend'])}</span>"
                f"    <input type='range' min='0' max='100' value='50' oninput=\"setOverlayOpacity('{card_id}-top', this.value)\" />"
                f"    <span id='{card_id}-pct'>50%</span>"
                f"  </div>"
                f"</div>"
            )

        cards_html.append(
            f"<div class='vdiff-card' id='{card_id}'>"
            f"  <div class='vdiff-head'><strong>{_esc(label)}</strong>{mode_btn}</div>"
            f"  <div class='vdiff-sbs' id='{card_id}-sbs'>"
            f"    <figure>{img1_sbs}<figcaption data-i18n='lbl_v1'>{_esc(tr['lbl_v1'])}</figcaption></figure>"
            f"    <figure>{img2_sbs}<figcaption data-i18n='lbl_v2'>{_esc(tr['lbl_v2'])}</figcaption></figure>"
            f"  </div>"
            f"  {overlay_block}"
            f"</div>"
        )

    return (
        f"<div class='section-title'><span data-i18n='sec_visual_diff'>{_esc(tr['sec_visual_diff'])}</span></div>"
        f"<div class='card'><div class='vdiff-wrap'>{''.join(cards_html)}</div></div>"
    )


def render_regression_html(diff_report: dict[str, Any], *, lang: str | None = None) -> str:
    """Render a standalone zero-dependency bilingual HTML report for a v1 vs v2 regression diff."""
    init_lang = _resolve_initial_lang(diff_report, lang)
    tr = _I18N[init_lang]

    status = str(diff_report.get("status", "unknown"))
    base_name = Path(str(diff_report.get("baseline_asset", "v1"))).name
    cand_name = Path(str(diff_report.get("candidate_asset", "v2"))).name
    summary = diff_report.get("summary", {}) or {}
    regressions = diff_report.get("regressions", []) or []
    object_diffs = diff_report.get("object_diffs", []) or []

    reg_rows = []
    for r in regressions:
        reg_rows.append(
            f"<tr>"
            f"<td><span class='badge badge-{_esc(r.get('severity', 'error'))}'>{_esc(r.get('severity', 'error'))}</span></td>"
            f"<td><code>{_esc(r.get('object_name', 'Scene'))}</code></td>"
            f"<td><code>{_esc(r.get('dimension', ''))}</code></td>"
            f"<td>{_esc(r.get('summary', ''))}</td>"
            f"<td><code>{_esc(_fmt_json_compact(r.get('baseline')))}</code></td>"
            f"<td><code>{_esc(_fmt_json_compact(r.get('candidate')))}</code></td>"
            f"</tr>"
        )

    diff_rows = []
    for od in object_diffs:
        tri_d = od.get("triangles", {})
        tri_pct = tri_d.get("delta_pct")
        pct_str = f"{tri_pct:+.1f}%" if isinstance(tri_pct, (int, float)) else "n/a"
        cls = "delta-pos" if isinstance(tri_pct, (int, float)) and tri_pct > 0 else ("delta-neg" if isinstance(tri_pct, (int, float)) and tri_pct < 0 else "")
        pivot_shift = float(od.get("pivot_shift") or 0.0)
        method = od.get("match_method", "")
        raw_conf = od.get("confidence")
        conf = float(raw_conf) if isinstance(raw_conf, (int, float)) else 1.0
        diff_rows.append(
            f"<tr>"
            f"<td><strong>{_esc(od.get('baseline_name'))}</strong> &rarr; <strong>{_esc(od.get('candidate_name'))}</strong>"
            f"<div class='muted' style='font-size:11px'>{_esc(method)} (conf={conf:.2f})</div></td>"
            f"<td>{int(tri_d.get('baseline') or 0):,} &rarr; {int(tri_d.get('candidate') or 0):,} <span class='{cls}'>({pct_str})</span></td>"
            f"<td>{pivot_shift:.4f} m</td>"
            f"<td>{_esc(', '.join(od.get('uv_layers_removed', [])) or 'none')}</td>"
            f"<td>{_esc(len(od.get('texture_changes', [])))}</td>"
            f"</tr>"
        )

    visual_diff_section = _build_visual_diff_section(diff_report, tr)
    regs_json = _json_for_script(regressions)
    hash_key = "yes" if diff_report.get("file_hash_changed") else "no"
    total_tri_delta_pct = float(summary.get("total_triangle_delta_pct") or 0.0)

    return f"""<!DOCTYPE html>
<html lang="{_esc(init_lang)}">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>BlendGate Regression Diff — {_esc(base_name)} vs {_esc(cand_name)}</title>
<style>{_BASE_CSS}</style>
</head>
<body>
<div class="container">
  <header>
    <div class="brand">
      <h1 data-i18n="reg_title">{_esc(tr['reg_title'])}</h1>
      <div class="sub"><code>{_esc(base_name)}</code> &rarr; <code>{_esc(cand_name)}</code> · {_esc(diff_report.get('compared_at', ''))}</div>
    </div>
    <div class="header-actions">
      <div class="lang-toggle">
        <button type="button" data-lang="en" class="{'active' if init_lang == 'en' else ''}" onclick="setLang('en')">EN</button>
        <button type="button" data-lang="zh" class="{'active' if init_lang == 'zh' else ''}" onclick="setLang('zh')">中文</button>
      </div>
      <span class="badge badge-{_esc(status)}" style="font-size:14px;padding:6px 16px;">{_esc(status)}</span>
    </div>
  </header>

  <div class="kpi-grid">
    <div class="kpi"><div class="label" data-i18n="kpi_regressions">{_esc(tr['kpi_regressions'])}</div><div class="value" style="color:var(--fail)">{len(regressions)}</div><div class="meta" data-i18n="kpi_regressions_meta">{_esc(tr['kpi_regressions_meta'])}</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_matched">{_esc(tr['kpi_matched'])}</div><div class="value">{int(summary.get('matched_objects', len(object_diffs)))}</div><div class="meta">+{int(summary.get('added_objects', 0))} / -{int(summary.get('removed_objects', 0))}</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_total_tris">{_esc(tr['kpi_total_tris'])}</div><div class="value">{int(summary.get('baseline_triangles') or 0):,} &rarr; {int(summary.get('candidate_triangles') or 0):,}</div><div class="meta">{total_tri_delta_pct:+.1f}%</div></div>
    <div class="kpi"><div class="label" data-i18n="kpi_hash_changed">{_esc(tr['kpi_hash_changed'])}</div><div class="value" style="font-size:18px;margin-top:6px;" data-i18n="{hash_key}">{_esc(tr[hash_key])}</div><div class="meta" data-i18n="kpi_hash_meta">{_esc(tr['kpi_hash_meta'])}</div></div>
  </div>

  {visual_diff_section}

  <div class="section-title">
    <span><span data-i18n="sec_regressions">{_esc(tr['sec_regressions'])}</span> ({len(regressions)})</span>
    <button class="btn" type="button" onclick="copyRegressionMd()" data-i18n="btn_copy_reg">{_esc(tr['btn_copy_reg'])}</button>
  </div>
  <div class="card">
    <table>
      <thead><tr>
        <th data-i18n="th_severity">{_esc(tr['th_severity'])}</th>
        <th data-i18n="th_object">{_esc(tr['th_object'])}</th>
        <th data-i18n="th_dimension">{_esc(tr['th_dimension'])}</th>
        <th data-i18n="th_desc">{_esc(tr['th_desc'])}</th>
        <th data-i18n="th_v1">{_esc(tr['th_v1'])}</th>
        <th data-i18n="th_v2">{_esc(tr['th_v2'])}</th>
      </tr></thead>
      <tbody>{''.join(reg_rows) if reg_rows else f'<tr><td colspan="6" class="muted" data-i18n="empty_regressions">{_esc(tr["empty_regressions"])}</td></tr>'}</tbody>
    </table>
  </div>

  <div class="section-title"><span><span data-i18n="sec_obj_diffs">{_esc(tr['sec_obj_diffs'])}</span> ({len(object_diffs)})</span></div>
  <div class="card">
    <table>
      <thead><tr>
        <th data-i18n="th_obj_match">{_esc(tr['th_obj_match'])}</th>
        <th data-i18n="th_triangles">{_esc(tr['th_triangles'])}</th>
        <th data-i18n="th_pivot_shift">{_esc(tr['th_pivot_shift'])}</th>
        <th data-i18n="th_uv_lost">{_esc(tr['th_uv_lost'])}</th>
        <th data-i18n="th_tex_changes">{_esc(tr['th_tex_changes'])}</th>
      </tr></thead>
      <tbody>{''.join(diff_rows) if diff_rows else f'<tr><td colspan="5" class="muted" data-i18n="empty_matched">{_esc(tr["empty_matched"])}</td></tr>'}</tbody>
    </table>
  </div>
</div>
<div id="toast" class="toast"></div>
<script>
{_i18n_script_block(init_lang)}
const BG_REGRESSIONS = {regs_json};
const BG_BASE_NAME = {_json_for_script(base_name)};
const BG_CAND_NAME = {_json_for_script(cand_name)};

function toggleVdiff(cardId, btn) {{
  const sbs = document.getElementById(cardId + '-sbs');
  const ov = document.getElementById(cardId + '-ov');
  if (!sbs || !ov) return;
  const toOverlay = btn.dataset.mode === 'sbs';
  sbs.style.display = toOverlay ? 'none' : 'grid';
  ov.style.display = toOverlay ? 'block' : 'none';
  btn.dataset.mode = toOverlay ? 'overlay' : 'sbs';
  btn.setAttribute('data-i18n', toOverlay ? 'mode_side_by_side' : 'mode_overlay');
  btn.textContent = t(toOverlay ? 'mode_side_by_side' : 'mode_overlay');
}}

function setOverlayOpacity(imgId, val) {{
  const img = document.getElementById(imgId);
  if (img) img.style.opacity = String(Number(val) / 100.0);
  const pct = document.getElementById(imgId.replace('-top', '-pct'));
  if (pct) pct.textContent = val + '%';
}}

function copyRegressionMd() {{
  const lines = [
    t('md_reg_header') + ' (`' + BG_BASE_NAME + '` -> `' + BG_CAND_NAME + '`)',
    ''
  ];
  if (BG_REGRESSIONS.length === 0) {{
    lines.push('- ' + t('empty_regressions'));
  }} else {{
    BG_REGRESSIONS.forEach(r => {{
      lines.push('- [ ] **[' + (r.severity || 'ERROR').toUpperCase() + ']** `' + r.dimension + '` @ `' + r.object_name + '`: ' + r.summary);
    }});
  }}
  copyText(lines.join('\\n'), t('toast_reg_copied'));
}}

window.addEventListener('DOMContentLoaded', () => setLang(BG_LANG));
</script>
</body>
</html>
"""


def write_html_report(
    report: dict[str, Any],
    out_path: Path,
    *,
    kind: str = "auto",
    lang: str | None = None,
) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "auto":
        if "regressions" in report and "object_diffs" in report:
            kind = "regression"
        elif "assets" in report:
            kind = "batch"
        else:
            kind = "scan"

    if kind == "regression":
        content = render_regression_html(report, lang=lang)
    elif kind == "batch":
        content = render_batch_html(report, lang=lang)
    else:
        content = render_scan_html(report, lang=lang)

    out_path.write_text(content, encoding="utf-8")
    return out_path

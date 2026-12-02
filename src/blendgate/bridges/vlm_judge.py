"""Pluggable Frontier VLM-as-a-Judge Visual QA Engine (Gemini / OpenAI-Compatible / Anthropic / Local Ollama).

Complements BlendGate's deterministic mathematical/topological engine with opt-in multimodal
perceptual inspection (Gen3DEval 4-axis rubric: geometric fidelity, surface texturing,
semantic alignment, multi-view consistency).

Design invariants:
- Strictly opt-in (`blendgate judge`): NEVER called silently during deterministic `scan` / `batch`.
- Zero third-party SDK dependencies (stdlib `urllib.request`, `base64`, `json`).
- Grounded in deterministic BlendGate telemetry (polycount, UV, existing findings) to prevent
  numerical hallucination.
- Supports `--dry-run` for offline inspection or handing renders + rubric to IDE Agents.
"""

from __future__ import annotations

import base64
import copy
import json
import os
import re
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from blendgate.core.scanner import evaluate_gate
from blendgate.engine.ir import make_finding

SUPPORTED_VLM_PROVIDERS = ("gemini", "openai", "anthropic")

VALID_REASONING_EFFORTS = ("low", "medium", "high")

# Verified December 2026 flagship & production multimodal API defaults
DEFAULT_VLM_MODELS: dict[str, str] = {
    "gemini": "gemini-4-neon",
    "openai": "gpt-6.2-sol",
    "anthropic": "claude-sonnet-5-5",
}

RECOMMENDED_VLM_MODELS: dict[str, tuple[dict[str, str], ...]] = {
    "gemini": (
        {"id": "gemini-4-neon", "label": "Gemini 4 Neon (Default · Balanced Frontier)", "tier": "default"},
        {"id": "gemini-4-carbon", "label": "Gemini 4 Carbon (Deepest Frontier Reasoning)", "tier": "frontier"},
        {"id": "gemini-4-argon", "label": "Gemini 4 Argon (Fast Frontier Reasoning)", "tier": "fast"},
        {"id": "gemini-4-hydrogen", "label": "Gemini 4 Hydrogen (Everyday Agentic)", "tier": "balanced"},
        {"id": "gemini-3.8-flash", "label": "Gemini 3.8 Flash (High-Throughput Thinking)", "tier": "flash"},
        {"id": "gemini-3.6-flash", "label": "Gemini 3.6 Flash (Stable Production)", "tier": "flash"},
        {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite (Ultra-Low Cost)", "tier": "lite"},
    ),
    "openai": (
        {"id": "gpt-6.2-sol", "label": "GPT-6.2 Sol (Default · Enterprise Vision)", "tier": "default"},
        {"id": "gpt-6.2-astra", "label": "GPT-6.2 Astra (Flagship 3D / Multi-View)", "tier": "frontier"},
        {"id": "gpt-6.1-terra", "label": "GPT-6.1 Terra (Fast Visual Reasoning)", "tier": "fast"},
        {"id": "gpt-6-luna", "label": "GPT-6 Luna (High-Volume Cost-Efficient)", "tier": "lite"},
        {"id": "qwen3-vl-235b-a22b", "label": "Qwen3-VL 235B A22B (Open-Weights / vLLM / OpenRouter)", "tier": "open"},
        {"id": "qwen3-vl", "label": "Qwen3-VL (Local Ollama / Self-Hosted)", "tier": "local"},
    ),
    "anthropic": (
        {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5 (Default · Speed + Intelligence)", "tier": "default"},
        {"id": "claude-opus-5-5", "label": "Claude Opus 5.5 (Complex Technical Baseline)", "tier": "frontier"},
        {"id": "claude-fable-5-2", "label": "Claude Fable 5.2 (Deepest Frontier Reasoning)", "tier": "frontier"},
        {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5 (Fastest High-Volume)", "tier": "fast"},
    ),
}

_GEMINI_4_PLUS_RE = re.compile(r"(?:^|/)gemini-(?:[4-9]|[1-9]\d)(?:[.\-]|$)", re.IGNORECASE)
_GEMINI_THINKING_RE = re.compile(r"(?:^|/)gemini-(?:[3-9]|[1-9]\d)(?:[.\-]|$)", re.IGNORECASE)
_OPENAI_REASONING_RE = re.compile(r"^(?:openai/)?(?:gpt-(?:[5-9]|[1-9]\d)(?:[.\-]|$)|o[134](?:[.\-]|$))", re.IGNORECASE)
_ANTHROPIC_ADAPTIVE_RE = re.compile(
    r"(?:claude-(?:fable|mythos)|claude-(?:opus|sonnet|haiku)-(?:[5-9]|[1-9]\d)(?:[.\-]|$)|claude-(?:opus|sonnet|haiku)-4[.\-][789](?:[.\-]|$))",
    re.IGNORECASE,
)


def _normalize_reasoning_effort(effort: str | None) -> str:
    val = (effort or "medium").strip().lower()
    if val not in VALID_REASONING_EFFORTS:
        raise ValueError(
            f"Unsupported reasoning_effort '{effort}'. Choose from: {', '.join(VALID_REASONING_EFFORTS)} "
            "(note: 'none' is rejected by GPT-6.2 and Claude 5 adaptive-thinking models)."
        )
    return val


def _is_gemini_4_plus(model_id: str) -> bool:
    return bool(_GEMINI_4_PLUS_RE.search(model_id))


def _is_gemini_thinking_model(model_id: str) -> bool:
    return bool(_GEMINI_THINKING_RE.search(model_id))


def _is_openai_reasoning_model(model_id: str) -> bool:
    return bool(_OPENAI_REASONING_RE.search(model_id))


def _is_anthropic_adaptive_model(model_id: str) -> bool:
    return bool(_ANTHROPIC_ADAPTIVE_RE.search(model_id))

_ENV_KEY_MAP: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}

_VALID_DEFECT_CATEGORIES = {
    "visual_defect",
    "semantic_mismatch",
    "surface_artifact",
    "multiview_inconsistency",
}

TransportFn = Callable[[str, dict[str, str], dict[str, Any], int], dict[str, Any]]


def _guess_mime(path: Path) -> str:
    suf = path.suffix.lower()
    if suf in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if suf == ".webp":
        return "image/webp"
    return "image/png"


def _load_image_b64(item: dict[str, Any] | Path) -> tuple[str, str, str] | None:
    """Return (label, mime_type, base64_payload) from a thumbnail dict or image Path."""
    if isinstance(item, Path):
        if not item.is_file():
            return None
        b64 = base64.b64encode(item.read_bytes()).decode("ascii")
        return (item.stem, _guess_mime(item), b64)

    label = str(item.get("label") or "view")
    data_uri = str(item.get("data_uri") or "")
    if data_uri.startswith("data:") and ";base64," in data_uri:
        header, payload = data_uri.split(";base64,", 1)
        mime = header[5:] or "image/png"
        return (label, mime, payload)

    raw_path = item.get("path")
    if raw_path:
        p = Path(str(raw_path))
        if p.is_file():
            b64 = base64.b64encode(p.read_bytes()).decode("ascii")
            return (label, _guess_mime(p), b64)
    return None


def _build_rubric_prompt(
    scan_report: dict[str, Any],
    *,
    asset_brief: str = "",
    has_reference_image: bool = False,
    lang: str = "en",
) -> str:
    """Build a deterministic-telemetry-grounded Gen3DEval 4-axis VLM judge prompt."""
    asset_name = Path(str(scan_report.get("asset_path", "asset"))).name
    inv = scan_report.get("inventory") or []
    total_tris = sum(int(o.get("triangles", 0)) for o in inv)
    summary = scan_report.get("summary") or {}
    existing_rules = sorted(
        {
            str(f.get("rule_id"))
            for f in (scan_report.get("findings") or [])
            if f.get("status") == "fail"
        }
    )

    lang_instr = "Write summary and defect descriptions in Simplified Chinese (简体中文)." if lang.startswith("zh") else "Write summary and defect descriptions in concise technical English."
    brief_block = f"Target asset design brief / prompt: {asset_brief}\n" if asset_brief.strip() else ""
    ref_block = "The final attached image is the target concept art / reference image; compare silhouette, proportions, and material look against it.\n" if has_reference_image else ""

    return (
        "You are a Lead 3D Technical Artist & QA Judge evaluating a 3D game/spatial asset from multi-angle turntable renders.\n"
        f"Asset file: {asset_name}\n"
        f"Deterministic BlendGate measurements (GROUND TRUTH — do NOT contradict or guess polycounts): "
        f"objects={len(inv)}, triangles={total_tris:,}, est_vram_mb={summary.get('estimated_vram_mb', 0)}, "
        f"existing_rule_failures={existing_rules or ['none']}.\n"
        f"{brief_block}{ref_block}"
        "Inspect the rendered views carefully for defects that pure math rules miss:\n"
        "1. geometric_fidelity (1-5): melted/fused parts, unnatural anatomy, floating debris, broken silhouette, self-clipping.\n"
        "2. surface_texturing (1-5): visible UV seam breaks, smeared/stretched textures, baked harsh directional shadows/highlights in albedo, noisy AI artifacts.\n"
        "3. semantic_alignment (1-5): matches the target brief/reference (or coherent real-world object identity if no brief given).\n"
        "4. multiview_consistency (1-5): back/side/top views stay geometrically and stylistically coherent with front view (no Janus/hallucinated backside).\n\n"
        f"{lang_instr}\n"
        "Return ONLY valid JSON matching this exact structure (no markdown fences):\n"
        "{\n"
        '  "overall_verdict": "pass" | "warn" | "fail",\n'
        '  "overall_score": 0-100,\n'
        '  "rubric_scores": {\n'
        '    "geometric_fidelity": 1-5,\n'
        '    "surface_texturing": 1-5,\n'
        '    "semantic_alignment": 1-5,\n'
        '    "multiview_consistency": 1-5\n'
        "  },\n"
        '  "summary": "1-2 sentence executive visual QA verdict",\n'
        '  "defects": [\n'
        "    {\n"
        '      "category": "visual_defect" | "semantic_mismatch" | "surface_artifact" | "multiview_inconsistency",\n'
        '      "severity": "error" | "warning" | "info",\n'
        '      "confidence": 0.0-1.0,\n'
        '      "view": "iso_front" | "iso_back" | "side_left" | "top_down" | "all",\n'
        '      "summary": "concise defect description",\n'
        '      "fix_hint": "actionable artist fix"\n'
        "    }\n"
        "  ]\n"
        "}\n"
    )


def build_vlm_request(
    scan_report: dict[str, Any],
    *,
    provider: str = "gemini",
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    asset_brief: str = "",
    reference_image: Path | None = None,
    extra_images: list[Path] | None = None,
    lang: str = "en",
    reasoning_effort: str = "medium",
) -> tuple[str, dict[str, str], dict[str, Any], list[str]]:
    """Build native REST URL, headers, JSON body, and evaluated view labels for Gemini / OpenAI / Anthropic."""
    prov = provider.strip().lower()
    if prov not in SUPPORTED_VLM_PROVIDERS:
        raise ValueError(f"Unsupported VLM provider '{provider}'. Choose from: {', '.join(SUPPORTED_VLM_PROVIDERS)}")

    eff_effort = _normalize_reasoning_effort(reasoning_effort)
    resolved_model = (model or DEFAULT_VLM_MODELS[prov]).strip()
    clean_base_url = base_url.strip() if isinstance(base_url, str) and base_url.strip() else None
    if clean_base_url is not None and not clean_base_url.lower().startswith(("http://", "https://")):
        raise ValueError("Custom VLM base_url must start with 'http://' or 'https://'.")
    # Never leak host provider API keys to an arbitrary custom base_url unless explicitly supplied.
    resolved_key = api_key if api_key is not None else ("" if clean_base_url else os.environ.get(_ENV_KEY_MAP[prov], ""))

    images: list[tuple[str, str, str]] = []
    for th in scan_report.get("thumbnails") or []:
        loaded = _load_image_b64(th)
        if loaded is not None:
            images.append(loaded)
    for img_p in extra_images or []:
        loaded = _load_image_b64(Path(img_p))
        if loaded is not None:
            images.append(loaded)

    has_ref = False
    if reference_image is not None:
        loaded_ref = _load_image_b64(Path(reference_image))
        if loaded_ref is not None:
            images.append(("reference_concept", loaded_ref[1], loaded_ref[2]))
            has_ref = True

    if not images:
        raise ValueError(
            "No rendered thumbnails or image inputs available for VLM visual review. "
            "Run with --render-thumbs or provide --image paths."
        )

    prompt_text = _build_rubric_prompt(
        scan_report,
        asset_brief=asset_brief,
        has_reference_image=has_ref,
        lang=lang,
    )
    view_labels = [lbl for lbl, _, _ in images]

    if prov == "gemini":
        root = (clean_base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        url = f"{root}/models/{resolved_model}:generateContent"
        headers = {"Content-Type": "application/json"}
        if resolved_key:
            headers["x-goog-api-key"] = resolved_key
        parts: list[dict[str, Any]] = [{"text": prompt_text}]
        for lbl, mime, b64 in images:
            parts.append({"text": f"[View: {lbl}]"})
            parts.append({"inline_data": {"mime_type": mime, "data": b64}})
        gen_cfg: dict[str, Any] = {
            "responseMimeType": "application/json",
            "maxOutputTokens": 8192,
        }
        if _is_gemini_thinking_model(resolved_model):
            gen_cfg["thinkingConfig"] = {"thinkingLevel": eff_effort}
        if not _is_gemini_4_plus(resolved_model):
            gen_cfg["temperature"] = 0.1
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": gen_cfg,
        }
        return (url, headers, body, view_labels)

    if prov == "anthropic":
        root = (clean_base_url or "https://api.anthropic.com/v1").rstrip("/")
        url = f"{root}/messages"
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if resolved_key:
            headers["x-api-key"] = resolved_key
        content_blocks: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
        for lbl, mime, b64 in images:
            content_blocks.append({"type": "text", "text": f"[View: {lbl}]"})
            content_blocks.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": mime, "data": b64},
                }
            )
        if _is_anthropic_adaptive_model(resolved_model):
            # Claude 4.7+ / 5.x models run adaptive thinking by default and reject temperature/top_p/budget_tokens.
            body = {
                "model": resolved_model,
                "max_tokens": 8192,
                "output_config": {"effort": eff_effort},
                "messages": [{"role": "user", "content": content_blocks}],
            }
        else:
            body = {
                "model": resolved_model,
                "max_tokens": 2048,
                "temperature": 0.1,
                "messages": [{"role": "user", "content": content_blocks}],
            }
        return (url, headers, body, view_labels)

    # OpenAI & OpenAI-compatible (GPT-6.2, OpenRouter, Qwen3-VL, local Ollama / vLLM)
    root = (clean_base_url or "https://api.openai.com/v1").rstrip("/")
    url = f"{root}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if resolved_key:
        headers["Authorization"] = f"Bearer {resolved_key}"
    oai_content: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
    for lbl, mime, b64 in images:
        oai_content.append({"type": "text", "text": f"[View: {lbl}]"})
        oai_content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    if _is_openai_reasoning_model(resolved_model):
        # GPT-6 / GPT-5 / o-series reasoning models reject temperature and require max_completion_tokens + effort != none.
        body = {
            "model": resolved_model,
            "max_completion_tokens": 8192,
            "reasoning_effort": eff_effort,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": oai_content}],
        }
    else:
        body = {
            "model": resolved_model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": oai_content}],
        }
    return (url, headers, body, view_labels)


def _default_http_transport(
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout_sec: int,
) -> dict[str, Any]:
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=encoded, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:  # noqa: S310
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw)


def _extract_provider_text(provider: str, response_json: dict[str, Any]) -> str:
    prov = provider.strip().lower()
    if prov == "gemini":
        cands = response_json.get("candidates") or []
        if cands:
            parts = (cands[0].get("content") or {}).get("parts") or []
            # Skip internal thinking/thought parts emitted by Gemini 3/4 reasoning models.
            answer_parts = [str(p.get("text", "")) for p in parts if "text" in p and not p.get("thought")]
            if answer_parts:
                return "\n".join(answer_parts)
            return "\n".join(str(p.get("text", "")) for p in parts if "text" in p)
    elif prov == "anthropic":
        content = response_json.get("content") or []
        return "\n".join(str(c.get("text", "")) for c in content if c.get("type") == "text")
    else:
        choices = response_json.get("choices") or []
        if choices:
            msg = choices[0].get("message") or {}
            msg_content = msg.get("content")
            if isinstance(msg_content, list):
                return "\n".join(
                    str(item.get("text", ""))
                    for item in msg_content
                    if isinstance(item, dict) and item.get("type") in {"text", "output_text"}
                )
            return str(msg_content or "")
        if isinstance(response_json.get("output_text"), str):
            return response_json["output_text"]
        output_items = response_json.get("output") or []
        if isinstance(output_items, list) and output_items:
            chunks: list[str] = []
            for item in output_items:
                if not isinstance(item, dict):
                    continue
                for blk in item.get("content") or []:
                    if isinstance(blk, dict) and blk.get("type") in {"output_text", "text"}:
                        chunks.append(str(blk.get("text", "")))
            if chunks:
                return "\n".join(chunks)
    return json.dumps(response_json)


def _parse_json_payload(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("VLM response JSON root must be an object.")
    return parsed


def run_vlm_visual_judge(
    scan_report: dict[str, Any],
    *,
    provider: str = "gemini",
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    asset_brief: str = "",
    reference_image: Path | None = None,
    extra_images: list[Path] | None = None,
    lang: str = "en",
    reasoning_effort: str = "medium",
    min_confidence: float = 0.60,
    advisory_only: bool = True,
    timeout_sec: int = 90,
    dry_run: bool = False,
    transport: TransportFn | None = None,
) -> dict[str, Any]:
    """Run opt-in Frontier VLM visual evaluation and return structured review + canonical BlendGate findings."""
    prov = provider.strip().lower()
    eff_effort = _normalize_reasoning_effort(reasoning_effort)
    resolved_model = (model or DEFAULT_VLM_MODELS.get(prov, "")).strip()
    url, headers, body, view_labels = build_vlm_request(
        scan_report,
        provider=prov,
        model=resolved_model,
        api_key=api_key,
        base_url=base_url,
        asset_brief=asset_brief,
        reference_image=reference_image,
        extra_images=extra_images,
        lang=lang,
        reasoning_effort=eff_effort,
    )

    if dry_run:
        # Redact API keys before returning dry-run payload preview
        safe_headers = {
            k: ("***REDACTED***" if "key" in k.lower() or "auth" in k.lower() else v)
            for k, v in headers.items()
        }
        return {
            "dry_run": True,
            "provider": prov,
            "model": resolved_model,
            "reasoning_effort": eff_effort,
            "endpoint": url,
            "headers": safe_headers,
            "evaluated_views": view_labels,
            "prompt": _build_rubric_prompt(
                scan_report,
                asset_brief=asset_brief,
                has_reference_image=reference_image is not None,
                lang=lang,
            ),
            "findings": [],
        }

    # Require API key unless calling a custom local endpoint (e.g. Ollama / vLLM) or injected mock transport
    if transport is None and not base_url:
        env_name = _ENV_KEY_MAP[prov]
        if not (api_key or os.environ.get(env_name)):
            raise ValueError(
                f"Missing API key for VLM provider '{prov}'. Set {env_name} or pass --api-key (or --dry-run)."
            )

    send = transport or _default_http_transport
    raw_resp = send(url, headers, body, timeout_sec)
    raw_text = _extract_provider_text(prov, raw_resp)
    parsed = _parse_json_payload(raw_text)

    asset_name = Path(str(scan_report.get("asset_path", "asset"))).name
    rubric = parsed.get("rubric_scores") if isinstance(parsed.get("rubric_scores"), dict) else {}
    overall_score = float(parsed.get("overall_score", 100.0))
    overall_verdict = str(parsed.get("overall_verdict", "pass")).lower()
    summary_text = str(parsed.get("summary", ""))

    findings: list[dict[str, Any]] = []
    for item in parsed.get("defects") or []:
        if not isinstance(item, dict):
            continue
        conf = float(item.get("confidence", 1.0))
        if conf < min_confidence:
            continue
        cat = str(item.get("category") or "visual_defect").strip().lower()
        if cat not in _VALID_DEFECT_CATEGORIES:
            cat = "visual_defect"
        raw_sev = str(item.get("severity") or "warning").strip().lower()
        if raw_sev not in {"error", "warning", "info"}:
            raw_sev = "warning"
        eff_sev = "warning" if (advisory_only and raw_sev == "error") else raw_sev
        view_name = str(item.get("view") or "all")
        findings.append(
            make_finding(
                rule_id=f"vlm.{cat}",
                severity=eff_sev,
                asset=asset_name,
                object_path=f"Visual/{view_name}",
                summary=str(item.get("summary") or "VLM detected a visual quality defect."),
                observed={
                    "category": cat,
                    "confidence": round(conf, 3),
                    "view": view_name,
                    "provider": prov,
                    "model": resolved_model,
                },
                expected={"rubric_score_min": 4, "overall_verdict": "pass"},
                hint=str(item.get("fix_hint") or "Inspect rendered angles and resolve the visual defect."),
                extra_evidence=[
                    {"type": "vlm_judge", "key": "rubric_scores", "value": rubric},
                ],
            )
        )

    return {
        "dry_run": False,
        "provider": prov,
        "model": resolved_model,
        "reasoning_effort": eff_effort,
        "overall_verdict": overall_verdict,
        "overall_score": round(max(0.0, min(100.0, overall_score)), 1),
        "rubric_scores": rubric,
        "summary": summary_text,
        "evaluated_views": view_labels,
        "advisory_only": advisory_only,
        "findings": findings,
    }


def merge_vlm_into_report(
    scan_report: dict[str, Any],
    vlm_result: dict[str, Any],
    *,
    fail_on: str | None = None,
) -> dict[str, Any]:
    """Merge VLM-as-a-Judge review and findings into a BlendGate scan report and recompute gate status."""
    merged = copy.deepcopy(scan_report)
    vlm_findings = list(vlm_result.get("findings") or [])
    merged["findings"] = list(merged.get("findings") or []) + vlm_findings
    merged["vlm_review"] = {
        "provider": vlm_result.get("provider"),
        "model": vlm_result.get("model"),
        "overall_verdict": vlm_result.get("overall_verdict"),
        "overall_score": vlm_result.get("overall_score"),
        "rubric_scores": vlm_result.get("rubric_scores") or {},
        "summary": vlm_result.get("summary", ""),
        "evaluated_views": vlm_result.get("evaluated_views") or [],
        "advisory_only": bool(vlm_result.get("advisory_only", True)),
    }
    policy = merged.get("resolved_policy") or {}
    status, exit_code = evaluate_gate(merged, policy, fail_on_override=fail_on)
    merged["status"] = status
    merged["exit_code"] = int(exit_code)
    return merged

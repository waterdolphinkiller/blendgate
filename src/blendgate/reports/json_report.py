"""JSON report writer for BlendGate scan, batch, and regression outputs."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def sanitize_json_value(obj: Any) -> Any:
    """Recursively convert non-finite floats (NaN/Inf) to None for strict RFC 8259 JSON."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: sanitize_json_value(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [sanitize_json_value(v) for v in obj]
    if isinstance(obj, tuple):
        return [sanitize_json_value(v) for v in obj]
    return obj


def serialize_json(data: Any, *, indent: int | None = 2) -> str:
    clean = sanitize_json_value(data)
    return json.dumps(clean, indent=indent, ensure_ascii=False, allow_nan=False) + "\n"


def write_json_report(data: dict[str, Any], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(serialize_json(data), encoding="utf-8")
    return out_path

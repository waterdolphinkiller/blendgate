"""Schema loading helpers for BlendGate versioned JSON contracts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMAS_DIR = Path(__file__).resolve().parent


def load_schema(schema_filename: str) -> dict[str, Any]:
    """Load a bundled BlendGate JSON schema by filename."""
    path = SCHEMAS_DIR / schema_filename
    if not path.is_file():
        raise FileNotFoundError(f"Bundled schema not found: {schema_filename}")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def validate_against_schema(instance: dict[str, Any], schema_filename: str) -> list[str]:
    """Validate a dict against a bundled JSON schema if `jsonschema` is available.

    Returns a list of human-readable error strings (empty if valid or jsonschema absent).
    """
    try:
        import jsonschema  # type: ignore[import-untyped]
    except ImportError:
        return []

    schema = load_schema(schema_filename)
    validator_cls = jsonschema.validators.validator_for(schema)
    validator = validator_cls(schema)
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.path))
    messages: list[str] = []
    for err in errors:
        path = ".".join(str(p) for p in err.path) or "<root>"
        messages.append(f"{path}: {err.message}")
    return messages

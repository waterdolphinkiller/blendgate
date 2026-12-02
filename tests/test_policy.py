"""Tests for BlendGate Policy Engine: loading, single-level extends, schema validation, and hashing."""

from __future__ import annotations

from pathlib import Path

import pytest

from blendgate.policy import (
    PolicyError,
    list_builtin_profiles,
    load_policy,
    validate_policy,
)


def test_builtin_profiles_load_and_validate():
    profiles = list_builtin_profiles()
    ids = {p["id"] for p in profiles}
    assert {"unreal-static-prop", "unity-static-prop", "godot-static-prop", "generic-static-prop"}.issubset(ids)

    for p in profiles:
        resolved = load_policy(p["id"], validate=True)
        assert resolved.policy_id == p["id"]
        assert len(resolved.policy_hash) == 64
        assert validate_policy(resolved.data) == []


def test_single_level_extends_preserves_parent_rule_fields(tmp_path: Path):
    child = tmp_path / "studio-prop.yaml"
    child.write_text(
        """
schema_version: 1
extends: unreal-static-prop
profile:
  id: studio-unreal-prop
  name: Studio Custom Unreal Prop
rules:
  geometry.triangle_budget:
    max_triangles: 5000
""",
        encoding="utf-8",
    )

    resolved = load_policy(child, validate=True)
    assert resolved.policy_id == "studio-unreal-prop"
    assert resolved.parent_path is not None
    budget = resolved.data["rules"]["geometry.triangle_budget"]
    assert budget["max_triangles"] == 5000
    assert budget["severity"] == "error"
    assert budget["exclude_name_patterns"] == ["^(UCX|UBX|USP|UCP)_"]
    # Inherited unrelated rule stays intact
    assert resolved.data["rules"]["transform.negative_scale"]["enabled"] is True


def test_multi_level_extends_rejected(tmp_path: Path):
    grandchild = tmp_path / "grandchild.yaml"
    grandchild.write_text(
        """
schema_version: 1
extends: unity-static-prop
profile:
  id: illegal-grandchild
  name: Illegal Grandchild
""",
        encoding="utf-8",
    )
    with pytest.raises(PolicyError, match="Multi-level policy inheritance is not supported"):
        load_policy(grandchild)


def test_circular_extends_rejected(tmp_path: Path):
    self_ref = tmp_path / "self.yaml"
    self_ref.write_text(
        """
schema_version: 1
extends: ./self.yaml
profile:
  id: circular
  name: Circular
rules: {}
""",
        encoding="utf-8",
    )
    with pytest.raises(PolicyError, match="Circular policy inheritance"):
        load_policy(self_ref)


def test_invalid_regex_and_severity_rejected(tmp_path: Path):
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        """
schema_version: 1
profile:
  id: bad-policy
  name: Bad Policy
rules:
  naming.object_regex:
    enabled: true
    severity: critical
    pattern: '[unclosed'
""",
        encoding="utf-8",
    )
    with pytest.raises(PolicyError) as exc_info:
        load_policy(bad)
    msg = str(exc_info.value)
    assert "severity" in msg
    assert "invalid regular expression" in msg


def test_policy_hash_determinism(tmp_path: Path):
    p1 = load_policy("unreal-static-prop")
    p2 = load_policy("unreal-static-prop")
    assert p1.policy_hash == p2.policy_hash

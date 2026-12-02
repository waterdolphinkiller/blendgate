"""End-to-end tests for 2026-2027 Frontier Capabilities:
1. 3D Gaussian Splatting (.ply & Niantic .spz) zero-Blender validation
2. Blendshapes (Shape Keys / Morph Targets) & Animation Clip QA (Blender 5.3 Slotted Actions + zero-Blender GLB)
3. Pluggable Frontier VLM-as-a-Judge (Gemini / OpenAI / Anthropic) + 4-angle turntable + HTML/PR integration
"""

from __future__ import annotations

import copy
import gzip
import json
import math
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any

import pytest

from blendgate.bridges.vlm_judge import (
    build_vlm_request,
    merge_vlm_into_report,
    run_vlm_visual_judge,
)
from blendgate.bridges.webhooks import format_pr_comment_markdown
from blendgate.core.scanner import scan_asset
from blendgate.discovery import discover_blender
from blendgate.engine import build_rule_registry
from blendgate.exit_codes import ExitCode
from blendgate.policy import list_builtin_profiles, load_policy
from blendgate.reports.html_report import render_scan_html
from blendgate.schemas import validate_against_schema


def _write_binary_ply_3dgs(
    path: Path,
    splats: list[tuple[float, float, float, float, float, float, float]],
    *,
    sh_rest_count: int = 0,
) -> Path:
    """Write a binary little-endian 3DGS `.ply` with (x, y, z, opacity, s0, s1, s2) + optional f_rest_*."""
    lines = [
        "ply",
        "format binary_little_endian 1.0",
        f"element vertex {len(splats)}",
        "property float x",
        "property float y",
        "property float z",
        "property float opacity",
        "property float scale_0",
        "property float scale_1",
        "property float scale_2",
    ]
    for i in range(sh_rest_count):
        lines.append(f"property float f_rest_{i}")
    lines.append("end_header\n")
    header = "\n".join(lines).encode("ascii")

    extra = b"\x00\x00\x00\x00" * sh_rest_count
    body = bytearray()
    for row in splats:
        body.extend(struct.pack("<fffffff", *row))
        if extra:
            body.extend(extra)
    path.write_bytes(header + bytes(body))
    return path


def _encode_signed_24(val: int) -> bytes:
    v = val & 0xFFFFFF
    return bytes((v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF))


def _write_spz_v2(
    path: Path,
    splats: list[tuple[float, float, float, int, int, int, int]],
    *,
    sh_degree: int = 0,
    frac_bits: int = 12,
) -> Path:
    """Write a spec-compliant Niantic Scaniverse v2 gzipped `.spz` file.

    Each tuple is (x, y, z, alpha_u8, s0_u8, s1_u8, s2_u8).
    """
    n = len(splats)
    header = struct.pack("<IIIBBBB", 0x5053474E, 2, n, sh_degree, frac_bits, 0, 0)
    pos_buf = bytearray()
    alpha_buf = bytearray()
    color_buf = bytearray()
    scale_buf = bytearray()
    rot_buf = bytearray()
    scale_mult = float(1 << frac_bits)

    for x, y, z, alpha_u8, s0_u8, s1_u8, s2_u8 in splats:
        pos_buf.extend(_encode_signed_24(int(round(x * scale_mult))))
        pos_buf.extend(_encode_signed_24(int(round(y * scale_mult))))
        pos_buf.extend(_encode_signed_24(int(round(z * scale_mult))))
        alpha_buf.append(alpha_u8 & 0xFF)
        color_buf.extend(bytes((128, 128, 128)))
        scale_buf.extend(bytes((s0_u8 & 0xFF, s1_u8 & 0xFF, s2_u8 & 0xFF)))
        rot_buf.extend(bytes((128, 128, 128)))

    sh_rest_bytes = {0: 0, 1: 9, 2: 24, 3: 45}[sh_degree]
    sh_buf = bytes(n * sh_rest_bytes)
    raw = header + bytes(pos_buf) + bytes(alpha_buf) + bytes(color_buf) + bytes(scale_buf) + bytes(rot_buf) + sh_buf
    path.write_bytes(gzip.compress(raw))
    return path


def _make_png_bytes(width: int, height: int) -> bytes:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_rows = b"".join(b"\x00" + b"\x70\x80\x90" * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw_rows, 1)) + _chunk(b"IEND", b"")


def _pack_glb(doc: dict[str, Any], payload: bytes) -> bytes:
    jb = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    while len(jb) % 4 != 0:
        jb += b" "
    bb = payload
    while len(bb) % 4 != 0:
        bb += b"\x00"
    total = 12 + 8 + len(jb) + 8 + len(bb)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<II", len(jb), 0x4E4F534A)
        + jb
        + struct.pack("<II", len(bb), 0x004E4942)
        + bb
    )


# ---------------------------------------------------------------------------
# 1. Registry & Profile Catalog (55 Rules, 14 Profiles)
# ---------------------------------------------------------------------------


def test_55_rules_and_14_profiles_registered() -> None:
    reg = build_rule_registry(load_entry_points=False)
    ids = set(reg.rule_ids())
    assert len(ids) >= 55
    for r_id in (
        "splat.corrupt_values",
        "splat.point_budget",
        "splat.sh_degree_budget",
        "splat.scale_anomalies",
        "splat.opacity_bloat",
        "blendshape.max_count",
        "blendshape.naming_regex",
        "blendshape.modifier_conflict",
        "animation.clip_hygiene",
    ):
        assert r_id in ids

    profiles = list_builtin_profiles()
    assert len(profiles) >= 14
    assert "gaussian-splat-3dgs" in {p["id"] for p in profiles}
    assert load_policy("gaussian-splat-3dgs", validate=True).policy_id == "gaussian-splat-3dgs"


# ---------------------------------------------------------------------------
# 2. 3D Gaussian Splatting (.ply & .spz) Zero-Blender Validation
# ---------------------------------------------------------------------------


def test_3dgs_ply_and_spz_validation_without_blender(tmp_path: Path) -> None:
    # A. Clean PLY (100 valid Gaussians, SH0, compact log-scale -3.0 (~0.05m), high opacity +2.5)
    clean_splats = [(i * 0.01, 0.0, 0.0, 2.5, -3.0, -3.0, -3.0) for i in range(100)]
    clean_ply = _write_binary_ply_3dgs(tmp_path / "clean_scene.ply", clean_splats, sh_rest_count=0)
    res_ok = scan_asset(clean_ply, "gaussian-splat-3dgs")
    assert res_ok["status"] == "pass"
    assert res_ok["adapter"] == "3dgs"
    assert res_ok["summary"]["quality_score"] == 100.0
    assert res_ok["summary"]["estimated_vram_mb"] > 0.0
    assert validate_against_schema(res_ok, "worker-result.schema.json") == []

    # B. Dirty PLY triggering ALL 5 splat rules (NaN, SH3, oversized floaters, needles, >40% invisible bloat, >50 budget)
    bad_splats: list[tuple[float, float, float, float, float, float, float]] = []
    bad_splats.append((math.nan, 0.0, 0.0, 2.0, -3.0, -3.0, -3.0))  # NaN corrupt splat
    for i in range(30):
        # Near-invisible opacity (-8.0 -> sigmoid ~ 0.0003) + oversized floater scale (+2.0 -> 7.4m)
        bad_splats.append((float(i) * 0.1, 0.0, 0.0, -8.0, 2.0, -3.0, -3.0))
    for i in range(30):
        bad_splats.append((float(i) * 0.1, 1.0, 0.0, 2.0, -3.0, -3.0, -3.0))
    bad_ply = _write_binary_ply_3dgs(tmp_path / "dirty_scene.ply", bad_splats, sh_rest_count=45)

    tight_3dgs = tmp_path / "tight_3dgs.yaml"
    tight_3dgs.write_text(
        """schema_version: 1
extends: gaussian-splat-3dgs
profile:
  id: tight-3dgs
  name: Tight 3DGS Test
rules:
  splat.point_budget: { enabled: true, severity: error, max_splats: 50 }
  splat.sh_degree_budget: { enabled: true, severity: warning, max_sh_degree: 1 }
""",
        encoding="utf-8",
    )
    res_bad = scan_asset(bad_ply, tight_3dgs)
    found = {f["rule_id"] for f in res_bad["findings"] if f["status"] == "fail"}
    assert found >= {
        "splat.corrupt_values",
        "splat.point_budget",
        "splat.sh_degree_budget",
        "splat.scale_anomalies",
        "splat.opacity_bloat",
    }
    assert res_bad["status"] == "fail"

    # C. Niantic Scaniverse .spz v2 (clean vs bloated/oversized)
    # log_scale = (s_u8 / 16.0) - 10.0 => s_u8=112 -> -3.0 (~0.05m); s_u8=192 -> +2.0 (~7.4m)
    clean_spz = _write_spz_v2(
        tmp_path / "clean_scan.spz",
        [(i * 0.02, 0.0, 0.0, 220, 112, 112, 112) for i in range(40)],
        sh_degree=1,
    )
    spz_ok = scan_asset(clean_spz, "gaussian-splat-3dgs")
    assert spz_ok["status"] == "pass"
    assert spz_ok["inventory"][0]["splat_metrics"]["format_subtype"] == "spz_v2"

    bad_spz = _write_spz_v2(
        tmp_path / "bloated_scan.spz",
        [(i * 0.02, 0.0, 0.0, 1, 192, 112, 112) for i in range(40)],
        sh_degree=3,
    )
    spz_bad = scan_asset(bad_spz, "gaussian-splat-3dgs")
    spz_rules = {f["rule_id"] for f in spz_bad["findings"] if f["status"] == "fail"}
    assert {"splat.sh_degree_budget", "splat.scale_anomalies", "splat.opacity_bloat"} <= spz_rules


# ---------------------------------------------------------------------------
# 3. Blendshapes & Animation Clips (Zero-Blender GLB + Real Blender 5.3.0)
# ---------------------------------------------------------------------------


def test_blendshapes_and_animations_in_zero_blender_glb(tmp_path: Path) -> None:
    bin_buf = bytearray()
    bvs: list[dict[str, Any]] = []
    accs: list[dict[str, Any]] = []

    def _add(raw: bytes, comp_type: int, acc_type: str, count: int) -> int:
        while len(bin_buf) % 4 != 0:
            bin_buf.append(0)
        off = len(bin_buf)
        bin_buf.extend(raw)
        bv = len(bvs)
        bvs.append({"buffer": 0, "byteOffset": off, "byteLength": len(raw)})
        acc = len(accs)
        accs.append({"bufferView": bv, "componentType": comp_type, "type": acc_type, "count": count})
        return acc

    pos_acc = _add(struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0), 5126, "VEC3", 3)
    uv_acc = _add(struct.pack("<6f", 0.1, 0.1, 0.9, 0.1, 0.1, 0.9), 5126, "VEC2", 3)
    idx_acc = _add(struct.pack("<3H", 0, 1, 2), 5123, "SCALAR", 3)
    # 3 morph targets: valid delta, valid delta (bad name), zero no-op delta
    t0_acc = _add(struct.pack("<9f", 0, 0, 0.2, 0, 0, 0, 0, 0, 0), 5126, "VEC3", 3)
    t1_acc = _add(struct.pack("<9f", 0, 0.15, 0, 0, 0, 0, 0, 0, 0), 5126, "VEC3", 3)
    t2_acc = _add(struct.pack("<9f", 0, 0, 0, 0, 0, 0, 0, 0, 0), 5126, "VEC3", 3)

    # Animation 0: morph weight curve exceeding [0.0, 1.0] (1.6!)
    anim_t = _add(struct.pack("<2f", 0.0, 1.0), 5126, "SCALAR", 2)
    anim_w = _add(struct.pack("<6f", 0.0, 0.0, 0.0, 1.6, 0.5, 0.0), 5126, "SCALAR", 6)

    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "SK_Face", "mesh": 0}],
        "meshes": [
            {
                "name": "SK_Face",
                "extras": {"targetNames": ["bs_Smile", "BadKeyName", "bs_EmptyNoOp"]},
                "primitives": [
                    {
                        "attributes": {"POSITION": pos_acc, "TEXCOORD_0": uv_acc},
                        "indices": idx_acc,
                        "material": 0,
                        "targets": [{"POSITION": t0_acc}, {"POSITION": t1_acc}, {"POSITION": t2_acc}],
                    }
                ],
            }
        ],
        "materials": [{"name": "M_Face"}],
        "animations": [
            {
                "name": "BadAnimClip",
                "samplers": [{"input": anim_t, "output": anim_w}],
                "channels": [{"sampler": 0, "target": {"node": 0, "path": "weights"}}],
            },
            {"name": "A_EmptyClip", "samplers": [], "channels": []},
        ],
        "accessors": accs,
        "bufferViews": bvs,
        "buffers": [{"byteLength": len(bin_buf)}],
    }

    glb_path = tmp_path / "SK_Face.glb"
    glb_path.write_bytes(_pack_glb(doc, bytes(bin_buf)))

    pol = tmp_path / "facial_anim.yaml"
    pol.write_text(
        """schema_version: 1
profile:
  id: facial-anim-test
  name: Facial & Animation QA
rules:
  blendshape.max_count: { enabled: true, severity: warning, max_shape_keys: 2 }
  blendshape.naming_regex: { enabled: true, severity: warning, pattern: "^bs_[A-Z]", forbid_empty_targets: true }
  animation.clip_hygiene: { enabled: true, severity: warning, name_pattern: "^A_", check_morph_weight_bounds: true }
""",
        encoding="utf-8",
    )

    res = scan_asset(glb_path, pol)
    found = {f["rule_id"] for f in res["findings"] if f["status"] == "fail"}
    assert {"blendshape.max_count", "blendshape.naming_regex", "animation.clip_hygiene"} <= found
    bs_summaries = [f["summary"] for f in res["findings"] if f["rule_id"] == "blendshape.naming_regex"]
    assert any("BadKeyName" in s for s in bs_summaries)
    assert any("bs_EmptyNoOp" in s for s in bs_summaries)


@pytest.mark.blender
def test_real_blender_blendshapes_slotted_actions_and_4view_vlm_judge(tmp_path: Path) -> None:
    blender_bin = discover_blender()
    if blender_bin is None:
        pytest.skip("Blender executable not available")

    char_blend = tmp_path / "SK_FacialHead.blend"
    gen_script = tmp_path / "make_facial_blend.py"
    gen_script.write_text(
        f"""
import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1.0)
obj = bpy.context.active_object
obj.name = "SK_FacialHead"

mat = bpy.data.materials.new("M_Head")
obj.data.materials.append(mat)

# Add Basis + 3 shape keys (valid, bad name, empty no-op)
obj.shape_key_add(name="Basis", from_mix=False)
sk1 = obj.shape_key_add(name="bs_JawOpen", from_mix=False)
sk1.data[0].co.z -= 0.25
sk2 = obj.shape_key_add(name="InvalidMorph", from_mix=False)
sk2.data[1].co.x += 0.15
obj.shape_key_add(name="bs_ZeroNoOp", from_mix=False)

# Add topology-changing Subsurf modifier (conflicts with shape keys on export!)
sub = obj.modifiers.new("SubsurfConflict", "SUBSURF")
sub.levels = 1

# Animate sk1.value out of bounds (1.8) so Blender 5.x Slotted Action extractor catches it!
sk1.slider_max = 2.0
sk1.value = 0.0
obj.data.shape_keys.keyframe_insert(data_path='key_blocks["bs_JawOpen"].value', frame=1)
sk1.value = 1.8
obj.data.shape_keys.keyframe_insert(data_path='key_blocks["bs_JawOpen"].value', frame=24)

# Also add an empty zero-keyframe Action (mark fake user so Blender saves it)
empty_act = bpy.data.actions.new(name="A_ZeroAction")
empty_act.use_fake_user = True

bpy.ops.wm.save_as_mainfile(filepath=r"{str(char_blend)}")
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [str(blender_bin), "--background", "--factory-startup", "--python", str(gen_script)],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    pol_path = tmp_path / "blender_facial.yaml"
    pol_path.write_text(
        """schema_version: 1
profile:
  id: blender-facial-test
  name: Blender Facial & 4-View Test
rules:
  blendshape.max_count: { enabled: true, severity: warning, max_shape_keys: 2 }
  blendshape.naming_regex: { enabled: true, severity: warning, pattern: "^bs_[A-Z]", forbid_empty_targets: true }
  blendshape.modifier_conflict: { enabled: true, severity: error }
  animation.clip_hygiene: { enabled: true, severity: warning, check_morph_weight_bounds: true }
report:
  turntable_4view: true
""",
        encoding="utf-8",
    )

    thumb_dir = tmp_path / "thumbs"
    res = scan_asset(
        char_blend,
        pol_path,
        blender_bin=blender_bin,
        render_thumbs=True,
        always_thumbs=True,
        thumb_out_dir=thumb_dir,
    )
    found = {f["rule_id"] for f in res["findings"] if f["status"] == "fail"}
    assert {
        "blendshape.max_count",
        "blendshape.naming_regex",
        "blendshape.modifier_conflict",
        "animation.clip_hygiene",
    } <= found

    # Verify real 4-angle turntable rendered by Blender 5.3.0!
    thumb_labels = [t["label"] for t in res.get("thumbnails") or []]
    assert thumb_labels == ["iso_front", "iso_back", "side_left", "top_down"]

    # Verify Frontier VLM-as-a-Judge across ALL 3 providers (Gemini / OpenAI / Anthropic)
    ref_concept = tmp_path / "concept.png"
    ref_concept.write_bytes(_make_png_bytes(64, 64))

    for prov in ("gemini", "openai", "anthropic"):
        url, headers, body, views = build_vlm_request(
            res,
            provider=prov,
            api_key="test-secret-key",
            asset_brief="Stylized game hero character head with clean jaw morph",
            reference_image=ref_concept,
            lang="zh",
        )
        assert views == ["iso_front", "iso_back", "side_left", "top_down", "reference_concept"]
        assert url.startswith("https://")
        assert isinstance(body, dict)
        assert headers

    # Dry-run redacts API key cleanly
    dry = run_vlm_visual_judge(
        res,
        provider="gemini",
        api_key="super-secret-token",
        asset_brief="Hero head",
        dry_run=True,
    )
    assert dry["dry_run"] is True
    assert dry["headers"]["x-goog-api-key"] == "***REDACTED***"
    assert "triangles=" in dry["prompt"]

    # Injectable mock transport testing Gemini response parsing, confidence filtering, merge & HTML/PR rendering
    mock_vlm_json = {
        "overall_verdict": "warn",
        "overall_score": 76,
        "rubric_scores": {
            "geometric_fidelity": 4,
            "surface_texturing": 3,
            "semantic_alignment": 4,
            "multiview_consistency": 4,
        },
        "summary": "Overall silhouette is clean, with mild albedo seam visible on side_left.",
        "defects": [
            {
                "category": "surface_artifact",
                "severity": "error",
                "confidence": 0.91,
                "view": "side_left",
                "summary": "Visible UV seam discoloration along left temple.",
                "fix_hint": "Clone-stamp across UV seam in Substance/Blender Texture Paint.",
            },
            {
                "category": "visual_defect",
                "severity": "warning",
                "confidence": 0.25,  # Below 0.60 min_confidence -> MUST be filtered out!
                "view": "iso_back",
                "summary": "Speculative low-confidence noise.",
                "fix_hint": "Ignore.",
            },
        ],
    }

    def _mock_gemini_transport(_url: str, _hdrs: dict[str, str], _body: dict[str, Any], _to: int) -> dict[str, Any]:
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(mock_vlm_json)}]}}]}

    # Advisory mode downgrades VLM error -> warning (non-blocking)
    vlm_adv = run_vlm_visual_judge(
        res,
        provider="gemini",
        api_key="mock",
        min_confidence=0.60,
        advisory_only=True,
        transport=_mock_gemini_transport,
    )
    assert len(vlm_adv["findings"]) == 1
    assert vlm_adv["findings"][0]["rule_id"] == "vlm.surface_artifact"
    assert vlm_adv["findings"][0]["severity"] == "warning"

    # Strict mode preserves VLM error severity
    vlm_strict = run_vlm_visual_judge(
        res,
        provider="gemini",
        api_key="mock",
        min_confidence=0.60,
        advisory_only=False,
        transport=_mock_gemini_transport,
    )
    assert vlm_strict["findings"][0]["severity"] == "error"

    # Merge into a clean baseline report to verify advisory PASS vs strict FAIL + HTML & PR comment
    clean_base = copy.deepcopy(res)
    clean_base["findings"] = []
    clean_base["status"] = "pass"
    merged_adv = merge_vlm_into_report(clean_base, vlm_adv)
    assert merged_adv["status"] == "pass"
    assert merged_adv["vlm_review"]["overall_score"] == 76.0
    assert validate_against_schema(merged_adv, "worker-result.schema.json") == []

    merged_strict = merge_vlm_into_report(clean_base, vlm_strict)
    assert merged_strict["status"] == "fail"
    assert merged_strict["exit_code"] == int(ExitCode.FAIL)

    html_out = render_scan_html(merged_adv, lang="zh")
    assert "Gen3DEval" in html_out
    assert "gemini-4-neon" in html_out
    assert "76.0/100" in html_out

    pr_out = format_pr_comment_markdown(merged_adv, lang="zh")
    assert "VLM 76.0/100" in pr_out

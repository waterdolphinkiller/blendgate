"""Comprehensive real-Blender + zero-Blender GLB + Governance + Git test suite for 2026-2027 upgrades."""

from __future__ import annotations

import json
import math
import struct
import subprocess
import zlib
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from blendgate.bridges.webhooks import build_webhook_payload, format_pr_comment_markdown
from blendgate.core.batch import run_batch
from blendgate.core.git_diff import install_git_pre_commit_hook, is_git_lfs_pointer
from blendgate.core.project import discover_project_config, render_starter_config
from blendgate.core.scanner import scan_asset
from blendgate.discovery import discover_blender
from blendgate.engine import build_rule_registry
from blendgate.exit_codes import ExitCode
from blendgate.policy import list_builtin_profiles, load_policy
from blendgate.reports.html_report import render_batch_html, render_scan_html
from blendgate.schemas import validate_against_schema


def _make_png_bytes(width: int, height: int) -> bytes:
    """Build a minimal valid PNG header + 1-color payload with exact width x height."""
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw_rows = b"".join(b"\x00" + b"\x80\x80\x80" * width for _ in range(height))
    idat = zlib.compress(raw_rows, level=1)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _make_ktx2_header_bytes(width: int, height: int) -> bytes:
    """Build a minimal valid KTX2 header carrying pixelWidth and pixelHeight at offsets 20..28."""
    magic = b"\xabKTX 20\xbb\r\n\x1a\n"
    # vkFormat(4), typeSize(4), pixelWidth(4), pixelHeight(4), pixelDepth(4), layerCount(4), faceCount(4), levelCount(4), supercompression(4)
    fields = struct.pack("<IIIIIIIII", 0, 1, width, height, 0, 0, 1, 1, 1)
    return magic + fields + b"\x00" * 32


def _pack_glb(gltf_doc: dict[str, Any], bin_payload: bytes) -> bytes:
    """Assemble a spec-compliant GLB 2.0 binary container."""
    json_bytes = json.dumps(gltf_doc, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "
    bin_bytes = bin_payload
    while len(bin_bytes) % 4 != 0:
        bin_bytes += b"\x00"

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    chunk_json = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    chunk_bin = struct.pack("<II", len(bin_bytes), 0x004E4942) + bin_bytes
    return header + chunk_json + chunk_bin


def _build_custom_glb(
    out_path: Path,
    *,
    name: str = "SM_WebProp",
    mat_names: list[str] | None = None,
    positions: list[tuple[float, float, float]] | None = None,
    uvs: list[tuple[float, float]] | None = None,
    indices: list[int] | None = None,
    rotation_quat: list[float] | None = None,
    image_bytes: bytes | None = None,
    image_mime: str = "image/png",
    use_ktx2_ext: bool = False,
    weights_0: list[tuple[float, float, float, float]] | None = None,
    weights_1: list[tuple[float, float, float, float]] | None = None,
    extra_padding_bytes: int = 0,
) -> Path:
    """Construct a real binary `.glb` fixture for deterministic pure-Python adapter testing."""
    # Default: a clean 1x1m quad (2 triangles) covering [0.05, 0.95]^2 UV (81% UV coverage, 1x stretch)
    pos_list = positions or [
        (0.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (1.0, 1.0, 0.0),
        (0.0, 1.0, 0.0),
    ]
    uv_list = uvs or [
        (0.05, 0.05),
        (0.95, 0.05),
        (0.95, 0.95),
        (0.05, 0.95),
    ]
    idx_list = indices or [0, 1, 2, 0, 2, 3]
    mats = mat_names if mat_names is not None else ["M_WebProp"]

    bin_chunks = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []

    def _append_bv(raw: bytes) -> int:
        while len(bin_chunks) % 4 != 0:
            bin_chunks.append(0)
        off = len(bin_chunks)
        bin_chunks.extend(raw)
        bv_id = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": off, "byteLength": len(raw)})
        return bv_id

    # POSITION
    pos_raw = b"".join(struct.pack("<fff", *p) for p in pos_list)
    pos_bv = _append_bv(pos_raw)
    pos_acc = len(accessors)
    accessors.append(
        {
            "bufferView": pos_bv,
            "componentType": 5126,
            "count": len(pos_list),
            "type": "VEC3",
            "min": [min(p[i] for p in pos_list) for i in range(3)],
            "max": [max(p[i] for p in pos_list) for i in range(3)],
        }
    )

    # TEXCOORD_0
    uv_raw = b"".join(struct.pack("<ff", *u) for u in uv_list)
    uv_bv = _append_bv(uv_raw)
    uv_acc = len(accessors)
    accessors.append({"bufferView": uv_bv, "componentType": 5126, "count": len(uv_list), "type": "VEC2"})

    # INDICES
    idx_raw = b"".join(struct.pack("<H", int(i)) for i in idx_list)
    idx_bv = _append_bv(idx_raw)
    idx_acc = len(accessors)
    accessors.append({"bufferView": idx_bv, "componentType": 5123, "count": len(idx_list), "type": "SCALAR"})

    attrs: dict[str, int] = {"POSITION": pos_acc, "TEXCOORD_0": uv_acc}

    if weights_0 is not None:
        w0_raw = b"".join(struct.pack("<ffff", *w) for w in weights_0)
        w0_bv = _append_bv(w0_raw)
        w0_acc = len(accessors)
        accessors.append({"bufferView": w0_bv, "componentType": 5126, "count": len(weights_0), "type": "VEC4"})
        attrs["WEIGHTS_0"] = w0_acc

    if weights_1 is not None:
        w1_raw = b"".join(struct.pack("<ffff", *w) for w in weights_1)
        w1_bv = _append_bv(w1_raw)
        w1_acc = len(accessors)
        accessors.append({"bufferView": w1_bv, "componentType": 5126, "count": len(weights_1), "type": "VEC4"})
        attrs["WEIGHTS_1"] = w1_acc

    images: list[dict[str, Any]] = []
    textures: list[dict[str, Any]] = []
    extensions_used: list[str] = []
    extensions_required: list[str] = []

    if image_bytes is not None:
        img_bv = _append_bv(image_bytes)
        images.append({"name": "T_Prop_BC", "bufferView": img_bv, "mimeType": image_mime})
        if use_ktx2_ext:
            textures.append({"extensions": {"KHR_texture_basisu": {"source": 0}}})
            extensions_used.append("KHR_texture_basisu")
            extensions_required.append("KHR_texture_basisu")
        else:
            textures.append({"source": 0})

    if extra_padding_bytes > 0:
        _append_bv(b"\x01" * extra_padding_bytes)

    materials_doc: list[dict[str, Any]] = []
    primitives_doc: list[dict[str, Any]] = []
    for mi, mname in enumerate(mats):
        mat_entry: dict[str, Any] = {"name": mname, "pbrMetallicRoughness": {}}
        if mi == 0 and textures:
            mat_entry["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
        materials_doc.append(mat_entry)
        primitives_doc.append({"attributes": dict(attrs), "indices": idx_acc, "material": mi})

    node_doc: dict[str, Any] = {"name": name, "mesh": 0}
    if rotation_quat is not None:
        node_doc["rotation"] = rotation_quat
    if weights_0 is not None:
        node_doc["skin"] = 0

    doc: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "BlendGateTest"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [node_doc],
        "meshes": [{"name": name, "primitives": primitives_doc}],
        "materials": materials_doc,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_chunks)}],
    }
    if images:
        doc["images"] = images
    if textures:
        doc["textures"] = textures
    if extensions_used:
        doc["extensionsUsed"] = extensions_used
    if extensions_required:
        doc["extensionsRequired"] = extensions_required

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(_pack_glb(doc, bytes(bin_chunks)))
    return out_path


# ---------------------------------------------------------------------------
# 1. Built-in Registry & 13 Profiles / 46 Rules Sanity
# ---------------------------------------------------------------------------


def test_46_builtin_rules_and_13_profiles_valid() -> None:
    registry = build_rule_registry(load_entry_points=False)
    rule_ids = set(registry.rule_ids())
    assert len(rule_ids) >= 46
    for expected in (
        "texture.power_of_two",
        "texture.vram_budget",
        "material.max_slots",
        "material.naming_regex",
        "uv.distortion",
        "export.file_size_budget",
        "transform.unapplied_rotation",
    ):
        assert expected in rule_ids

    profiles = list_builtin_profiles()
    profile_ids = {p["id"] for p in profiles}
    assert len(profiles) >= 13
    for slug in ("unreal-nanite-asset", "web-mobile-glb", "spatial-visionos"):
        assert slug in profile_ids
        resolved = load_policy(slug, validate=True)
        assert resolved.policy_id == slug


# ---------------------------------------------------------------------------
# 2. Zero-Blender GLB Full Parity (AI 3D + WebGPU + Spatial + KTX2 + Skinning)
# ---------------------------------------------------------------------------


def test_zero_blender_glb_full_ai3d_webgpu_ktx2_and_skinning_parity(tmp_path: Path) -> None:
    # A. Clean WebGPU GLB (Po2 PNG 256x256, 1 slot, uniform UV, 81% coverage) -> PASS Grade A (100)
    clean_glb = _build_custom_glb(
        tmp_path / "SM_CleanWeb.glb",
        name="SM_CleanWeb",
        mat_names=["M_CleanWeb"],
        image_bytes=_make_png_bytes(256, 256),
    )
    res_clean = scan_asset(clean_glb, "web-mobile-glb")
    assert res_clean["status"] == "pass"
    assert res_clean["summary"]["quality_score"] == 100.0
    assert res_clean["summary"]["quality_grade"] == "A"
    assert res_clean["summary"]["estimated_vram_mb"] > 0.0
    assert validate_against_schema(res_clean, "worker-result.schema.json") == []

    # B. Dirty GLB with KTX2 non-Po2 4096x3000 texture, 3 material slots (incl. default 'Material'),
    #    45-deg unapplied rotation, floating micro-shell, shattered UV islands, stretched UV face,
    #    AND >4 bone influences + unweighted + unnormalized skinning weights — ALL WITHOUT BLENDER!
    # Main shell: 20 connected quads (40 tris) on a clean grid + 1 disconnected micro-triangle floating at x=10
    pos: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    idxs: list[int] = []
    w0_list: list[tuple[float, float, float, float]] = []
    w1_list: list[tuple[float, float, float, float]] = []

    # Build 20 disconnected-in-UV but welded-in-3D quads (40 tris -> 40 shattered UV islands!)
    # Make quad 0..18 tiny UV boxes, and quad 19 hugely stretched in UV to trigger uv.distortion!
    for q in range(20):
        x0 = float(q % 5) * 0.2
        y0 = float(q // 5) * 0.2
        base = len(pos)
        pos.extend(
            [
                (x0, y0, 0.0),
                (x0 + 0.2, y0, 0.0),
                (x0 + 0.2, y0 + 0.2, 0.0),
                (x0, y0 + 0.2, 0.0),
            ]
        )
        if q < 18:
            # Tiny non-touching UV patches (18 separate islands, tiny UV area)
            ux = 0.01 + (q % 6) * 0.03
            uy = 0.01 + (q // 6) * 0.03
            du = 0.01
        else:
            # Huge UV patches -> massive stretch disparity vs quads 0..17
            ux = 0.30 + (q - 18) * 0.32
            uy = 0.30
            du = 0.30
        uvs.extend([(ux, uy), (ux + du, uy), (ux + du, uy + du), (ux, uy + du)])
        idxs.extend([base, base + 1, base + 2, base, base + 2, base + 3])
        for v_local in range(4):
            if q == 0 and v_local == 0:
                # Unweighted vertex!
                w0_list.append((0.0, 0.0, 0.0, 0.0))
                w1_list.append((0.0, 0.0, 0.0, 0.0))
            elif q == 0 and v_local == 1:
                # 5 bone influences + unnormalized sum = 1.5!
                w0_list.append((0.3, 0.3, 0.3, 0.3))
                w1_list.append((0.3, 0.0, 0.0, 0.0))
            else:
                w0_list.append((1.0, 0.0, 0.0, 0.0))
                w1_list.append((0.0, 0.0, 0.0, 0.0))

    # Add 1 floating micro-triangle shell far away (x=10)
    f_base = len(pos)
    pos.extend([(10.0, 0.0, 0.0), (10.05, 0.0, 0.0), (10.0, 0.05, 0.0)])
    uvs.extend([(0.95, 0.95), (0.96, 0.95), (0.95, 0.96)])
    idxs.extend([f_base, f_base + 1, f_base + 2])
    for _ in range(3):
        w0_list.append((1.0, 0.0, 0.0, 0.0))
        w1_list.append((0.0, 0.0, 0.0, 0.0))

    angle = math.radians(45.0)
    rot_q = [0.0, 0.0, math.sin(angle / 2.0), math.cos(angle / 2.0)]

    dirty_glb = _build_custom_glb(
        tmp_path / "SM_DirtyAI.glb",
        name="SM_DirtyAI",
        mat_names=["Material", "M_Trim", "M_Glass"],
        positions=pos,
        uvs=uvs,
        indices=idxs,
        rotation_quat=rot_q,
        image_bytes=_make_ktx2_header_bytes(4096, 3000),  # Non-Po2 + >15 MB VRAM!
        image_mime="image/ktx2",
        use_ktx2_ext=True,
        weights_0=w0_list,
        weights_1=w1_list,
    )

    strict_policy = tmp_path / "strict_glb_all.yaml"
    strict_policy.write_text(
        """schema_version: 1
profile:
  id: strict-glb-all
  name: Strict GLB Parity Profile
rules:
  geometry.floating_fragments: { enabled: true, severity: warning, max_fragment_faces: 8, max_floating_fragments: 0 }
  uv.island_fragmentation: { enabled: true, severity: warning, max_islands: 10, min_faces_per_island: 5.0 }
  uv.packing_efficiency: { enabled: true, severity: warning, min_coverage: 0.70 }
  uv.texel_density: { enabled: true, severity: warning, min_px_per_cm: 100.0, max_variance_ratio: 2.0 }
  uv.distortion: { enabled: true, severity: warning, max_stretch_ratio: 2.0, max_stretched_face_ratio: 0.02 }
  material.max_slots: { enabled: true, severity: error, max_slots: 2 }
  material.naming_regex: { enabled: true, severity: warning, pattern: "^M_", forbid_default_names: true }
  texture.power_of_two: { enabled: true, severity: error }
  texture.vram_budget: { enabled: true, severity: error, max_vram_mb: 10.0, bytes_per_pixel: 1.0 }
  export.file_size_budget: { enabled: true, severity: warning, max_size_mb: 0.001 }
  transform.unapplied_rotation: { enabled: true, severity: warning, tolerance_deg: 0.05 }
  rig.max_bone_influences: { enabled: true, severity: error, max_influences: 4 }
  rig.unweighted_vertices: { enabled: true, severity: error }
  rig.unnormalized_weights: { enabled: true, severity: warning }
""",
        encoding="utf-8",
    )

    res_dirty = scan_asset(dirty_glb, strict_policy)
    found_ids = {f["rule_id"] for f in res_dirty["findings"] if f["status"] == "fail"}

    for expected_rule in (
        "geometry.floating_fragments",
        "uv.island_fragmentation",
        "uv.texel_density",
        "uv.distortion",
        "material.max_slots",
        "material.naming_regex",
        "texture.power_of_two",
        "texture.vram_budget",
        "export.file_size_budget",
        "transform.unapplied_rotation",
        "rig.max_bone_influences",
        "rig.unweighted_vertices",
        "rig.unnormalized_weights",
    ):
        assert expected_rule in found_ids, f"Missing expected rule {expected_rule} on GLB! Found: {sorted(found_ids)}"

    assert res_dirty["status"] == "fail"
    assert res_dirty["summary"]["quality_score"] < 50.0
    assert res_dirty["summary"]["quality_grade"] in {"D", "F"}


# ---------------------------------------------------------------------------
# 3. Auditable Time-Bound Waivers + HTML / PR Report Rendering
# ---------------------------------------------------------------------------


def test_auditable_waivers_active_vs_expired_and_scorecard_reports(tmp_path: Path) -> None:
    # Asset fails material.max_slots (3 > 2)
    glb = _build_custom_glb(
        tmp_path / "SM_HeroProp.glb",
        name="SM_HeroProp",
        mat_names=["M_Body", "M_Trim", "M_Glass"],
        image_bytes=_make_png_bytes(256, 256),
    )

    # Active waiver (expires in future) -> finding becomes status="waived", gate PASSES!
    active_pol = tmp_path / "active_waiver.yaml"
    active_pol.write_text(
        """schema_version: 1
profile:
  id: waiver-active-test
  name: Active Waiver Test
rules:
  material.max_slots: { enabled: true, severity: error, max_slots: 2 }
waivers:
  - rule_id: "material.max_slots"
    asset_glob: "*HeroProp*"
    object_pattern: "SM_HeroProp"
    reason: "Approved hero prop 3-slot glass exception (#ART-999)"
    approved_by: "lead-ta@studio.com"
    expires: "2099-12-31"
""",
        encoding="utf-8",
    )

    res_waived = scan_asset(glb, active_pol, waiver_today=date(2026, 12, 2))
    assert res_waived["status"] == "pass"
    assert res_waived["exit_code"] == int(ExitCode.PASS)
    assert res_waived["summary"]["errors"] == 0
    assert res_waived["summary"]["waived"] == 1
    assert res_waived["summary"]["quality_score"] == 99.0
    assert res_waived["summary"]["quality_grade"] == "A"
    assert validate_against_schema(res_waived, "worker-result.schema.json") == []

    # Verify HTML & PR Comment & Webhook show score, grade, and waiver audit trail
    html_zh = render_scan_html(res_waived, lang="zh")
    assert "badge-waived" in html_zh
    assert "Approved hero prop 3-slot glass exception (#ART-999)" in html_zh
    assert "99.0" in html_zh

    pr_md = format_pr_comment_markdown(res_waived, lang="zh")
    assert "PASS" in pr_md
    assert "waived" in pr_md
    assert "score 99.0/100 (A)" in pr_md

    feishu = build_webhook_payload(res_waived, "feishu")
    assert feishu["msg_type"] == "interactive"

    # Expired waiver (expires in past) -> original error stays FAIL + emits policy.expired_waiver!
    expired_pol = tmp_path / "expired_waiver.yaml"
    expired_pol.write_text(
        """schema_version: 1
profile:
  id: waiver-expired-test
  name: Expired Waiver Test
rules:
  material.max_slots: { enabled: true, severity: error, max_slots: 2 }
waivers:
  - rule_id: "material.max_slots"
    asset_glob: "*HeroProp*"
    reason: "Temporary prototype exception"
    approved_by: "lead-ta@studio.com"
    expires: "2024-01-01"
""",
        encoding="utf-8",
    )
    res_exp = scan_asset(glb, expired_pol, waiver_today=date(2026, 12, 2))
    assert res_exp["status"] == "fail"
    assert res_exp["summary"]["errors"] == 1
    assert res_exp["summary"]["waived"] == 0
    assert any(f["rule_id"] == "policy.expired_waiver" for f in res_exp["findings"])


# ---------------------------------------------------------------------------
# 4. .blendgate.yaml Auto-Discovery, Glob path_profiles Routing, LFS Guard & Git Diff
# ---------------------------------------------------------------------------


def test_project_config_path_profiles_lfs_guard_and_git_diff(tmp_path: Path) -> None:
    repo = tmp_path / "studio_repo"
    repo.mkdir()

    # Init real Git repository
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "qa@studio.test"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "QA Bot"], cwd=str(repo), check=True, capture_output=True)

    # Write starter .blendgate.yaml using render_starter_config
    cfg_path = repo / ".blendgate.yaml"
    cfg_path.write_text(render_starter_config("unreal"), encoding="utf-8")

    # Auto-discover from a nested directory
    web_dir = repo / "web"
    ai_dir = repo / "ai_raw"
    web_dir.mkdir()
    ai_dir.mkdir()
    cfg = discover_project_config(web_dir)
    assert cfg is not None
    assert cfg.config_path == cfg_path.resolve()

    # Create 2 clean GLBs in different directories -> verify per-directory path_profiles routing!
    web_glb = _build_custom_glb(web_dir / "SM_Chair.glb", name="SM_Chair", image_bytes=_make_png_bytes(256, 256))
    ai_glb = _build_custom_glb(ai_dir / "SM_MeshyProp.glb", name="SM_MeshyProp", image_bytes=_make_png_bytes(256, 256))

    batch_routed = run_batch(repo, profile=None, project_config=cfg, use_path_profiles=True)
    assert batch_routed["path_profiles_active"] is True
    assert batch_routed["summary"]["total_assets"] == 2
    by_name = {Path(a["asset_path"]).name: a for a in batch_routed["assets"]}
    assert by_name["SM_Chair.glb"]["policy_id"] == "web-mobile-glb"
    assert by_name["SM_MeshyProp.glb"]["policy_id"] == "ai-3d-intake"
    assert validate_against_schema(batch_routed, "batch-report.schema.json") == []
    assert "Health Score" in render_batch_html(batch_routed, lang="en")

    # Test Git LFS pointer detection
    lfs_file = repo / "web" / "SM_LfsStub.glb"
    lfs_file.write_text(
        "version https://git-lfs.github.com/spec/v1\n"
        "oid sha256:4d7a214614ab2935c943f9e0ff69d22eadbb8f32b1258daaa5e2ca24d17e2393\n"
        "size 12345678\n",
        encoding="utf-8",
    )
    assert is_git_lfs_pointer(lfs_file) is True
    lfs_res = scan_asset(lfs_file, "web-mobile-glb")
    assert lfs_res["status"] == "error"
    assert lfs_res["exit_code"] == int(ExitCode.BLENDER_ERROR)
    assert "git lfs pull" in str(lfs_res["error"]).lower()
    lfs_file.unlink()

    # Commit web_glb first, then stage ai_glb only -> verify --staged scans ONLY ai_glb!
    subprocess.run(["git", "add", ".blendgate.yaml", str(web_glb.relative_to(repo))], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "Add web asset"], cwd=str(repo), check=True, capture_output=True)

    subprocess.run(["git", "add", str(ai_glb.relative_to(repo))], cwd=str(repo), check=True, capture_output=True)
    staged_batch = run_batch(repo, profile=None, project_config=cfg, use_path_profiles=True, staged=True)
    assert staged_batch["git_diff_mode"] == "staged"
    assert [Path(a["asset_path"]).name for a in staged_batch["assets"]] == ["SM_MeshyProp.glb"]

    # Commit ai_glb -> verify --changed-since HEAD~1 scans ONLY ai_glb!
    subprocess.run(["git", "commit", "-m", "Add AI asset"], cwd=str(repo), check=True, capture_output=True)
    diff_batch = run_batch(repo, profile=None, project_config=cfg, use_path_profiles=True, changed_since="HEAD~1")
    assert [Path(a["asset_path"]).name for a in diff_batch["assets"]] == ["SM_MeshyProp.glb"]

    # Verify Git pre-commit hook installation
    hook_path = install_git_pre_commit_hook(repo)
    assert hook_path.is_file()
    assert "blendgate batch . --staged" in hook_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 5. Real Blender 5.3.0 Integration for All 7 New Rules + UV Stretch Defect Indices
# ---------------------------------------------------------------------------


@pytest.mark.blender
def test_real_blender_new_gpu_and_uv_distortion_rules(tmp_path: Path) -> None:
    blender_bin = discover_blender()
    if blender_bin is None:
        pytest.skip("Blender executable not available")

    bad_blend = tmp_path / "SM_GpuIssues.blend"
    non_po2_tex = tmp_path / "T_NonPo2_BC.png"
    non_po2_tex.write_bytes(_make_png_bytes(300, 200))

    gen_script = tmp_path / "make_gpu_fixture.py"
    gen_script.write_text(
        f"""
import math
import bpy

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
export_col = bpy.data.collections.new("Export")
scene.collection.children.link(export_col)

# Create a 4-quad strip with extreme UV distortion (quad 3 gets 95% of UV space, quads 0..2 get tiny UVs)
verts = [
    (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (3.0, 0.0, 0.0), (4.0, 0.0, 0.0),
    (0.0, 1.0, 0.0), (1.0, 1.0, 0.0), (2.0, 1.0, 0.0), (3.0, 1.0, 0.0), (4.0, 1.0, 0.0),
]
faces = [
    (0, 1, 6, 5),
    (1, 2, 7, 6),
    (2, 3, 8, 7),
    (3, 4, 9, 8),
]
mesh = bpy.data.meshes.new("SM_GpuIssues")
mesh.from_pydata(verts, [], faces)
mesh.update()
uv_layer = mesh.uv_layers.new(name="UVMap")
uv_boxes = [
    ((0.00, 0.00), (0.02, 0.02)),
    ((0.03, 0.00), (0.05, 0.02)),
    ((0.06, 0.00), (0.08, 0.02)),
    ((0.10, 0.10), (0.98, 0.98)),
]
for fi, poly in enumerate(mesh.polygons):
    (u0, v0), (u1, v1) = uv_boxes[fi]
    coords = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    for li, uv_xy in zip(poly.loop_indices, coords):
        uv_layer.data[li].uv = uv_xy

obj = bpy.data.objects.new("SM_GpuIssues", mesh)
export_col.objects.link(obj)
obj.rotation_euler = (0.0, 0.0, math.radians(30.0))

# Attach 5 materials including default 'Material' + non-Po2 300x200 texture
img = bpy.data.images.load(r"{str(non_po2_tex)}")
for idx, mname in enumerate(["Material", "BadMat_1", "M_Slot2", "M_Slot3", "M_Slot4"]):
    m = bpy.data.materials.new(name=mname)
    m.use_nodes = True
    if idx == 0:
        nt = m.node_tree
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        tex_node.image = img
        nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
    obj.data.materials.append(m)

bpy.ops.wm.save_as_mainfile(filepath=r"{str(bad_blend)}")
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

    # Test with unreal-nanite-asset profile (checks material.max_slots <= 4, material.naming_regex,
    # texture.power_of_two, transform.unapplied_rotation) + custom uv.distortion & file_size_budget check
    pol = tmp_path / "nanite_plus_uv.yaml"
    pol.write_text(
        """schema_version: 1
extends: unreal-nanite-asset
profile:
  id: nanite-plus-uv
  name: Nanite Plus UV Distortion
rules:
  uv.distortion:
    enabled: true
    severity: warning
    max_stretch_ratio: 2.0
    max_stretched_face_ratio: 0.05
  texture.vram_budget:
    enabled: true
    severity: warning
    max_vram_mb: 0.01
    bytes_per_pixel: 1.0
  export.file_size_budget:
    enabled: true
    severity: warning
    max_size_mb: 0.001
""",
        encoding="utf-8",
    )

    res = scan_asset(bad_blend, pol, blender_bin=blender_bin)
    by_rule = {f["rule_id"]: f for f in res["findings"] if f["status"] == "fail"}

    for expected_rule in (
        "material.max_slots",
        "material.naming_regex",
        "texture.power_of_two",
        "texture.vram_budget",
        "transform.unapplied_rotation",
        "uv.distortion",
        "export.file_size_budget",
    ):
        assert expected_rule in by_rule, f"Missing {expected_rule}! Found: {sorted(by_rule.keys())}"

    # Verify uv.distortion carries exact face_indices evidence for Blender N-Panel one-click selection!
    uv_ev = [e for e in by_rule["uv.distortion"]["evidence"] if e.get("type") == "mesh_elements"]
    assert uv_ev and len(uv_ev[0]["value"]) >= 1
    assert validate_against_schema(res, "worker-result.schema.json") == []

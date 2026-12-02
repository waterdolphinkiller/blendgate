"""Tests for pure-Python GLB / glTF 2.0 adapter (runs with zero Blender dependency)."""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

from blendgate.core.scanner import scan_asset
from blendgate.exit_codes import ExitCode


def _make_png_bytes(width: int, height: int) -> bytes:
    row = b"\x00" + b"\x80\x80\x80" * width
    comp = zlib.compressobj(level=1)
    idat = bytearray()
    for _ in range(height):
        idat.extend(comp.compress(row))
    idat.extend(comp.flush())

    def _c(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _c(b"IHDR", ihdr) + _c(b"IDAT", bytes(idat)) + _c(b"IEND", b"")


def _build_glb(
    path: Path,
    *,
    node_name: str = "SM_TestProp",
    scale: list[float] | None = None,
    uvs: list[tuple[float, float]] | None = None,
    include_material: bool = True,
    tex_size: tuple[int, int] | None = (512, 512),
    degenerate: bool = False,
    required_extensions: list[str] | None = None,
) -> Path:
    """Build a valid binary GLB 2.0 triangle mesh with optional embedded PNG texture."""
    positions = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
    if degenerate:
        positions = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)]

    pos_bytes = b"".join(struct.pack("<3f", *p) for p in positions)
    idx_bytes = struct.pack("<3H", 0, 1, 2) + b"\x00\x00"  # 4-byte align

    bin_buf = bytearray()
    buffer_views = []
    accessors = []

    # BV 0: positions
    pos_off = len(bin_buf)
    bin_buf.extend(pos_bytes)
    buffer_views.append({"buffer": 0, "byteOffset": pos_off, "byteLength": len(pos_bytes)})
    accessors.append(
        {
            "bufferView": 0,
            "componentType": 5126,
            "count": 3,
            "type": "VEC3",
            "min": [0.0, 0.0, 0.0],
            "max": [2.0 if degenerate else 1.0, 1.0, 0.0],
        }
    )

    # BV 1: indices
    idx_off = len(bin_buf)
    bin_buf.extend(idx_bytes)
    buffer_views.append({"buffer": 0, "byteOffset": idx_off, "byteLength": 6})
    accessors.append({"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"})

    attrs: dict[str, int] = {"POSITION": 0}
    if uvs is not None:
        uv_bytes = b"".join(struct.pack("<2f", u, v) for u, v in uvs)
        uv_off = len(bin_buf)
        bin_buf.extend(uv_bytes)
        bv_uv = len(buffer_views)
        buffer_views.append({"buffer": 0, "byteOffset": uv_off, "byteLength": len(uv_bytes)})
        acc_uv = len(accessors)
        accessors.append({"bufferView": bv_uv, "componentType": 5126, "count": len(uvs), "type": "VEC2"})
        attrs["TEXCOORD_0"] = acc_uv

    images = []
    textures = []
    materials = []
    if include_material:
        mat: dict = {"name": "M_Prop", "pbrMetallicRoughness": {}}
        if tex_size is not None:
            png_bytes = _make_png_bytes(*tex_size)
            while len(bin_buf) % 4 != 0:
                bin_buf.append(0)
            img_off = len(bin_buf)
            bin_buf.extend(png_bytes)
            bv_img = len(buffer_views)
            buffer_views.append({"buffer": 0, "byteOffset": img_off, "byteLength": len(png_bytes)})
            images.append({"name": "T_Prop_BC", "mimeType": "image/png", "bufferView": bv_img})
            textures.append({"source": 0})
            mat["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
        materials.append(mat)

    while len(bin_buf) % 4 != 0:
        bin_buf.append(0)

    prim: dict = {"attributes": attrs, "indices": 1}
    if include_material:
        prim["material"] = 0

    node: dict = {"name": node_name, "mesh": 0}
    if scale is not None:
        node["scale"] = scale

    doc: dict = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [node],
        "meshes": [{"name": node_name, "primitives": [prim]}],
        "buffers": [{"byteLength": len(bin_buf)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    if materials:
        doc["materials"] = materials
    if textures:
        doc["textures"] = textures
    if images:
        doc["images"] = images
    if required_extensions:
        doc["extensionsRequired"] = required_extensions
        doc["extensionsUsed"] = required_extensions

    json_bytes = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_buf)
    glb = (
        struct.pack("<4sII", b"glTF", 2, total_len)
        + struct.pack("<II", len(json_bytes), 0x4E4F534A)
        + json_bytes
        + struct.pack("<II", len(bin_buf), 0x004E4942)
        + bytes(bin_buf)
    )
    path.write_bytes(glb)
    return path


def test_valid_glb_passes_unreal_profile(tmp_path: Path):
    glb = _build_glb(tmp_path / "valid.glb", node_name="SM_CleanGlb", uvs=[(0.1, 0.1), (0.9, 0.1), (0.5, 0.9)])
    res = scan_asset(glb, "unreal-static-prop")
    assert res["status"] == "pass"
    assert res["exit_code"] == int(ExitCode.PASS)
    assert res["summary"]["inspected_objects"] == 1
    assert res["inventory"][0]["triangles"] == 1
    assert res["inventory"][0]["textures"][0]["width"] == 512


def test_flawed_glb_catches_all_defects(tmp_path: Path):
    glb = _build_glb(
        tmp_path / "flawed.glb",
        node_name="badName",
        scale=[-2.0, 1.0, 1.0],
        uvs=[(0.0, 0.0), (1.5, 0.0), (0.0, 0.0)],
        include_material=True,
        tex_size=(4096, 4096),
        degenerate=True,
        required_extensions=["VENDOR_proprietary_shader"],
    )
    res = scan_asset(glb, "unreal-static-prop")
    assert res["status"] == "fail"
    assert res["exit_code"] == int(ExitCode.FAIL)
    rule_ids = {f["rule_id"] for f in res["findings"]}
    assert "naming.object_regex" in rule_ids
    assert "transform.unapplied_scale" in rule_ids
    assert "transform.negative_scale" in rule_ids
    assert "geometry.degenerate_faces" in rule_ids
    assert "uv.out_of_bounds" in rule_ids
    assert "uv.zero_area_faces" in rule_ids
    assert "texture.max_dimension" in rule_ids
    assert "gltf.extensions_compatibility" in rule_ids


def test_corrupt_glb_returns_structured_error(tmp_path: Path):
    bad = tmp_path / "corrupt.glb"
    bad.write_bytes(b"BAD_GLB_DATA")
    res = scan_asset(bad, "unreal-static-prop")
    assert res["status"] == "error"
    assert res["exit_code"] == int(ExitCode.BLENDER_ERROR)
    assert "Failed to parse GLB" in res["error"]

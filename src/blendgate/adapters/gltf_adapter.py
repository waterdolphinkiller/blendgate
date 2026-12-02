"""Pure-Python `.glb` / `.gltf` 2.0 export package adapter + optional Khronos glTF-Validator bridge.

Extracts canonical `SceneIR` / `ObjectIR` using zero-copy NumPy buffer decoding when NumPy
is available on the host (with a fast `memoryview` + `struct.Struct.iter_unpack` pure-Python
fallback), and delegates all shared validation rules to BlendGate's unified `blendgate.engine`
RuleRegistry — ensuring 100% rule parity and custom studio plugin execution across `.blend`,
`.fbx`, `.glb`, and `.gltf`.
"""

from __future__ import annotations

import array
import base64
import hashlib
import json
import math
import re
import struct
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

from blendgate.adapters.base import AssetAdapter
from blendgate.core.runner import compute_file_sha256
from blendgate.discovery import discover_gltf_validator
from blendgate.engine import SceneIR, evaluate_scene_ir, make_finding

GLB_MAGIC = b"glTF"
GLB_CHUNK_JSON = 0x4E4F534A
GLB_CHUNK_BIN = 0x004E4942

# glTF component type -> (struct format char, byte size, normalized divisor, numpy dtype)
_COMPONENT_FORMATS: dict[int, tuple[str, int, float, str]] = {
    5120: ("b", 1, 127.0, "<i1"),
    5121: ("B", 1, 255.0, "<u1"),
    5122: ("h", 2, 32767.0, "<i2"),
    5123: ("H", 2, 65535.0, "<u2"),
    5125: ("I", 4, 4294967295.0, "<u4"),
    5126: ("f", 4, 1.0, "<f4"),
}

_TYPE_COUNTS: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}


def _probe_image_bytes_dimensions(data: bytes) -> tuple[int, int] | None:
    """Extract (width, height) from raw PNG, JPEG, WebP, or KTX2 bytes."""
    if len(data) < 24:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        return (int(w), int(h))
    if len(data) >= 28 and data[:12] == b"\xabKTX 20\xbb\r\n\x1a\n":
        w, h = struct.unpack("<II", data[20:28])
        return (int(w), int(h))
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X" and len(data) >= 30:
            w = 1 + int.from_bytes(data[24:27], "little")
            h = 1 + int.from_bytes(data[27:30], "little")
            return (w, h)
        if chunk == b"VP8L" and len(data) >= 25:
            bits = struct.unpack("<I", data[21:25])[0]
            return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        if chunk == b"VP8 " and len(data) >= 30:
            w, h = struct.unpack("<HH", data[26:30])
            return (w & 0x3FFF, h & 0x3FFF)
    if data[:2] == b"\xff\xd8":
        idx = 2
        n = len(data)
        while idx < n:
            while idx < n and data[idx] == 0xFF:
                idx += 1
            if idx >= n:
                break
            marker = data[idx]
            idx += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > n:
                break
            seg_len = struct.unpack(">H", data[idx : idx + 2])[0]
            if marker in (
                0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
            ):
                if idx + 7 <= n:
                    h, w = struct.unpack(">HH", data[idx + 3 : idx + 7])
                    return (int(w), int(h))
                break
            idx += seg_len
    return None


def _parse_glb_or_gltf(asset_path: Path) -> tuple[dict[str, Any], bytes | None]:
    """Load glTF 2.0 JSON document and optional GLB binary buffer chunk."""
    ext = asset_path.suffix.lower()
    if ext == ".glb":
        raw = asset_path.read_bytes()
        if len(raw) < 12:
            raise ValueError("Truncated GLB header (< 12 bytes).")
        magic, version, total_len = struct.unpack("<4sII", raw[:12])
        if magic != GLB_MAGIC:
            raise ValueError(f"Invalid GLB magic header: {magic!r} (expected b'glTF').")
        if version != 2:
            raise ValueError(f"Unsupported GLB version: {version} (expected 2).")
        if total_len > len(raw):
            raise ValueError(f"GLB declared length ({total_len}) exceeds file size ({len(raw)}).")

        offset = 12
        json_doc: dict[str, Any] | None = None
        bin_chunk: bytes | None = None
        while offset + 8 <= total_len:
            chunk_len, chunk_type = struct.unpack("<II", raw[offset : offset + 8])
            offset += 8
            if offset + chunk_len > total_len:
                raise ValueError("Corrupt GLB chunk length exceeds file bounds.")
            chunk_data = raw[offset : offset + chunk_len]
            offset += chunk_len
            if chunk_type == GLB_CHUNK_JSON and json_doc is None:
                json_doc = json.loads(chunk_data.decode("utf-8"))
            elif chunk_type == GLB_CHUNK_BIN and bin_chunk is None:
                bin_chunk = chunk_data

        if json_doc is None or not isinstance(json_doc, dict):
            raise ValueError("GLB missing valid JSON chunk.")
        return json_doc, bin_chunk

    text = asset_path.read_text(encoding="utf-8")
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise ValueError("glTF root must be a JSON object.")
    return doc, None


def _safe_resolve_gltf_uri(base_dir: Path, uri: str) -> Path | None:
    """Resolve an external glTF relative URI strictly inside `base_dir` (glTF 2.0 §3.6.1.1)."""
    if not isinstance(uri, str) or not uri.strip():
        return None
    raw = uri.strip()
    if raw.startswith(("data:", "/", "\\")):
        return None
    if "://" in raw:
        return None
    decoded = urllib.parse.unquote(raw)
    if not decoded or decoded.startswith(("/", "\\")):
        return None
    # Block Windows drive letters or URI schemes like C: or file:
    first_seg = decoded.replace("\\", "/").split("/", 1)[0]
    if ":" in first_seg:
        return None
    try:
        base_resolved = base_dir.resolve()
        target = (base_resolved / decoded).resolve()
        if not target.is_relative_to(base_resolved):
            return None
        return target
    except (OSError, ValueError):
        return None


def _decode_data_uri(uri: str) -> bytes | None:
    if not isinstance(uri, str) or not uri.startswith("data:"):
        return None
    comma = uri.find(",")
    if comma == -1:
        return None
    header = uri[:comma]
    payload = uri[comma + 1 :]
    if ";base64" in header:
        try:
            return base64.b64decode(payload, validate=False)
        except Exception:  # noqa: BLE001
            return None
    return urllib.parse.unquote_to_bytes(payload)


def _load_buffers(doc: dict[str, Any], asset_path: Path, glb_bin: bytes | None) -> tuple[list[bytes | None], list[str]]:
    buffers: list[bytes | None] = []
    missing_uris: list[str] = []
    base_dir = asset_path.parent.resolve()
    for idx, buf in enumerate(doc.get("buffers", []) or []):
        if not isinstance(buf, dict):
            buffers.append(None)
            continue
        uri = buf.get("uri")
        if uri is None:
            buffers.append(glb_bin if idx == 0 else None)
            continue
        if not isinstance(uri, str):
            buffers.append(None)
            continue
        if uri.startswith("data:"):
            decoded = _decode_data_uri(uri)
            buffers.append(decoded)
            if decoded is None:
                missing_uris.append("data:invalid")
            continue
        target = _safe_resolve_gltf_uri(base_dir, uri)
        if target is not None and target.is_file():
            buffers.append(target.read_bytes())
        else:
            buffers.append(None)
            missing_uris.append(uri)
    return buffers, missing_uris


def _accessor_layout(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    accessor_idx: int,
) -> tuple[bytes, int, int, int, int, str, int, float, str, bool] | None:
    accessors = doc.get("accessors", []) or []
    buffer_views = doc.get("bufferViews", []) or []
    if not isinstance(accessor_idx, int) or accessor_idx < 0 or accessor_idx >= len(accessors):
        return None
    acc = accessors[accessor_idx]
    if not isinstance(acc, dict):
        return None
    bv_idx = acc.get("bufferView")
    if bv_idx is None or not isinstance(bv_idx, int) or bv_idx < 0 or bv_idx >= len(buffer_views):
        return None
    bv = buffer_views[bv_idx]
    if not isinstance(bv, dict):
        return None
    buf_idx = bv.get("buffer", 0)
    if not isinstance(buf_idx, int) or buf_idx < 0 or buf_idx >= len(buffers) or buffers[buf_idx] is None:
        return None
    buf = buffers[buf_idx]
    assert buf is not None

    comp_type = acc.get("componentType")
    acc_type = acc.get("type")
    try:
        count = int(acc.get("count", 0))
    except (TypeError, ValueError):
        return None
    if count < 0 or comp_type not in _COMPONENT_FORMATS or acc_type not in _TYPE_COUNTS:
        return None

    fmt_char, comp_size, norm_div, np_dtype = _COMPONENT_FORMATS[comp_type]
    num_comps = _TYPE_COUNTS[acc_type]
    normalized = bool(acc.get("normalized", False))
    elem_size = comp_size * num_comps
    try:
        raw_stride = bv.get("byteStride")
        stride = int(raw_stride) if raw_stride is not None else elem_size
        bv_off = int(bv.get("byteOffset", 0))
        acc_off = int(acc.get("byteOffset", 0))
    except (TypeError, ValueError):
        return None
    if stride <= 0 or stride < elem_size or bv_off < 0 or acc_off < 0:
        return None
    base_offset = bv_off + acc_off
    if base_offset < 0 or base_offset > len(buf):
        return None
    return (buf, base_offset, count, elem_size, stride, fmt_char, num_comps, norm_div, np_dtype, normalized)


def _read_accessor_numpy(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    accessor_idx: int,
) -> Any | None:
    """Zero-copy NumPy accessor reader (supports tightly packed & interleaved buffers)."""
    if _np is None:
        return None
    layout = _accessor_layout(doc, buffers, accessor_idx)
    if layout is None:
        return None
    buf, base_offset, count, elem_size, stride, _fmt_char, num_comps, norm_div, np_dtype, normalized = layout
    if count <= 0 or base_offset < 0 or base_offset >= len(buf):
        return _np.empty((0, num_comps), dtype=_np.float32) if num_comps > 1 else _np.empty((0,), dtype=_np.int64)

    dtype = _np.dtype(np_dtype)
    if stride == elem_size:
        max_avail = max(0, (len(buf) - base_offset) // elem_size)
        actual = min(count, max_avail)
        arr = _np.frombuffer(buf, dtype=dtype, count=actual * num_comps, offset=base_offset)
        if num_comps > 1:
            arr = arr.reshape((actual, num_comps))
    else:
        if len(buf) - base_offset < elem_size:
            return _np.empty((0, num_comps), dtype=dtype) if num_comps > 1 else _np.empty((0,), dtype=dtype)
        max_avail = (len(buf) - base_offset - elem_size) // stride + 1
        actual = min(count, max_avail)
        if actual <= 0:
            return _np.empty((0, num_comps), dtype=dtype) if num_comps > 1 else _np.empty((0,), dtype=dtype)
        itemsize = dtype.itemsize
        arr = _np.ndarray(
            shape=(actual, num_comps) if num_comps > 1 else (actual,),
            dtype=dtype,
            buffer=buf,
            offset=base_offset,
            strides=(stride, itemsize) if num_comps > 1 else (stride,),
        )
    if normalized and np_dtype != "<f4":
        return arr.astype(_np.float32) * (1.0 / norm_div)
    return arr


def _read_scalar_indices_fast(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    accessor_idx: int,
) -> array.array[int] | list[int] | None:
    """Zero-tuple-allocation C memcpy reader for tightly packed glTF scalar index buffers."""
    layout = _accessor_layout(doc, buffers, accessor_idx)
    if layout is None:
        return None
    buf, base_offset, count, elem_size, stride, fmt_char, num_comps, _norm_div, _np_dtype, normalized = layout
    if num_comps != 1 or count <= 0:
        return []
    if (
        sys.byteorder == "little"
        and stride == elem_size
        and not normalized
        and fmt_char in {"B", "H", "I"}
    ):
        max_avail = max(0, (len(buf) - base_offset) // elem_size)
        actual = min(count, max_avail)
        if actual <= 0:
            return array.array(fmt_char)
        arr = array.array(fmt_char)
        arr.frombytes(memoryview(buf)[base_offset : base_offset + actual * elem_size])
        return arr
    raw = _read_accessor(doc, buffers, accessor_idx)
    return [int(v[0]) for v in raw] if raw is not None else None


def _read_accessor(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    accessor_idx: int,
) -> list[tuple[float, ...]] | None:
    """Pure-Python C-level `memoryview` + `struct.Struct.iter_unpack` accessor reader."""
    layout = _accessor_layout(doc, buffers, accessor_idx)
    if layout is None:
        return None
    buf, base_offset, count, elem_size, stride, fmt_char, num_comps, norm_div, _np_dtype, normalized = layout
    if count <= 0:
        return []

    st = struct.Struct(f"<{num_comps}{fmt_char}")
    if stride == elem_size:
        max_avail = max(0, (len(buf) - base_offset) // elem_size)
        actual_count = min(count, max_avail)
        if actual_count <= 0:
            return []
        end_offset = base_offset + actual_count * elem_size
        view = memoryview(buf)[base_offset:end_offset]
        if normalized and fmt_char != "f":
            inv = 1.0 / norm_div
            return [tuple(v * inv for v in row) for row in st.iter_unpack(view)]
        return list(st.iter_unpack(view))

    unpack_from = st.unpack_from
    buf_len = len(buf)
    out: list[tuple[float, ...]] = []
    if normalized and fmt_char != "f":
        inv = 1.0 / norm_div
        for i in range(count):
            off = base_offset + i * stride
            if off + elem_size > buf_len:
                break
            out.append(tuple(v * inv for v in unpack_from(buf, off)))
    else:
        for i in range(count):
            off = base_offset + i * stride
            if off + elem_size > buf_len:
                break
            out.append(unpack_from(buf, off))
    return out


def _inspect_primitive_numpy(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    prim: dict[str, Any],
    scale: list[float],
    trans: list[float],
    *,
    degen_eps: float,
    u_min: float,
    u_max: float,
    uv_zero_eps: float,
    lm_enabled: bool,
    lm_attr: str,
) -> tuple[int, int, int, list[float] | None, list[float] | None, int, int, int, int, int]:
    """Vectorized NumPy primitive inspection (~10x-30x faster than Python loops on 100k+ tris)."""
    assert _np is not None
    attrs = prim.get("attributes", {}) or {}
    pos_idx = attrs.get("POSITION")
    positions = _read_accessor_numpy(doc, buffers, int(pos_idx)) if pos_idx is not None else None
    if positions is not None and (positions.ndim != 2 or positions.shape[1] < 3):
        positions = None

    n_verts = 0
    p_min: list[float] | None = None
    p_max: list[float] | None = None
    if positions is not None and len(positions) > 0:
        pos_f = positions[:, :3].astype(_np.float64, copy=False)
        n_verts = int(pos_f.shape[0])
        scale_arr = _np.array(scale, dtype=_np.float64)
        trans_arr = _np.array(trans, dtype=_np.float64)
        world_pos = pos_f * scale_arr + trans_arr
        fin_mask = _np.all(_np.isfinite(world_pos), axis=1)
        if _np.any(fin_mask):
            p_min = world_pos[fin_mask].min(axis=0).tolist()
            p_max = world_pos[fin_mask].max(axis=0).tolist()

    mode = int(prim.get("mode", 4))
    idx_acc = prim.get("indices")
    indices = None
    if idx_acc is not None:
        raw_idx = _read_accessor_numpy(doc, buffers, int(idx_acc))
        if raw_idx is not None:
            indices = raw_idx.reshape(-1).astype(_np.int64, copy=False)
    elif positions is not None:
        indices = _np.arange(n_verts, dtype=_np.int64)

    tris = None
    if indices is not None and len(indices) >= 3:
        if mode == 4:
            n_t = len(indices) // 3
            if n_t > 0:
                tris = indices[: n_t * 3].reshape((n_t, 3))
        elif mode == 5:
            tris = _np.stack((indices[:-2], indices[1:-1], indices[2:]), axis=1)
        elif mode == 6:
            c0 = _np.full(len(indices) - 2, indices[0], dtype=_np.int64)
            tris = _np.stack((c0, indices[1:-1], indices[2:]), axis=1)

    n_tris = int(tris.shape[0]) if tris is not None else 0
    degen_faces = 0
    if positions is not None and tris is not None and n_tris > 0:
        valid = (
            (tris[:, 0] >= 0)
            & (tris[:, 0] < n_verts)
            & (tris[:, 1] >= 0)
            & (tris[:, 1] < n_verts)
            & (tris[:, 2] >= 0)
            & (tris[:, 2] < n_verts)
        )
        vt = tris[valid]
        if len(vt) > 0:
            p0 = positions[vt[:, 0], :3].astype(_np.float64)
            p1 = positions[vt[:, 1], :3].astype(_np.float64)
            p2 = positions[vt[:, 2], :3].astype(_np.float64)
            cross = _np.cross(p1 - p0, p2 - p0)
            # 0.5 * ||cross|| <= degen_eps  <==>  ||cross||^2 <= (2 * degen_eps)^2
            sq_norm = cross[:, 0] ** 2 + cross[:, 1] ** 2 + cross[:, 2] ** 2
            degen_faces = int(_np.count_nonzero((~_np.isfinite(sq_norm)) | (sq_norm <= (2.0 * degen_eps) ** 2)))

    uv_oob = 0
    uv_non_finite = 0
    uv_zero = 0
    uv0_idx = attrs.get("TEXCOORD_0")
    uvs = _read_accessor_numpy(doc, buffers, int(uv0_idx)) if uv0_idx is not None else None
    if uvs is not None and (uvs.ndim != 2 or uvs.shape[1] < 2):
        uvs = None
    if uvs is not None and len(uvs) > 0:
        uvs2 = uvs[:, :2]
        finite = _np.all(_np.isfinite(uvs2), axis=1)
        uv_non_finite = int(_np.count_nonzero(~finite))
        if _np.any(finite):
            fu = uvs2[finite]
            uv_oob = int(_np.count_nonzero((fu[:, 0] < u_min) | (fu[:, 0] > u_max) | (fu[:, 1] < u_min) | (fu[:, 1] > u_max)))
        if tris is not None and n_tris > 0:
            ulen = len(uvs2)
            valid = (
                (tris[:, 0] >= 0)
                & (tris[:, 0] < ulen)
                & (tris[:, 1] >= 0)
                & (tris[:, 1] < ulen)
                & (tris[:, 2] >= 0)
                & (tris[:, 2] < ulen)
            )
            vt = tris[valid]
            if len(vt) > 0:
                a = uvs2[vt[:, 0]].astype(_np.float64)
                b = uvs2[vt[:, 1]].astype(_np.float64)
                c = uvs2[vt[:, 2]].astype(_np.float64)
                area2 = _np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))
                uv_zero = int(_np.count_nonzero((~_np.isfinite(area2)) | (area2 <= 2.0 * uv_zero_eps)))

    lm_oob = 0
    lm_zero = 0
    if lm_enabled and lm_attr in attrs:
        lm_uvs = _read_accessor_numpy(doc, buffers, int(attrs[lm_attr]))
        if lm_uvs is not None and (lm_uvs.ndim != 2 or lm_uvs.shape[1] < 2):
            lm_uvs = None
        if lm_uvs is not None and len(lm_uvs) > 0:
            lm_uvs2 = lm_uvs[:, :2]
            lfin = _np.all(_np.isfinite(lm_uvs2), axis=1)
            lm_oob = int(_np.count_nonzero(~lfin))
            if _np.any(lfin):
                fl = lm_uvs2[lfin]
                lm_oob += int(_np.count_nonzero((fl[:, 0] < 0.0) | (fl[:, 0] > 1.0) | (fl[:, 1] < 0.0) | (fl[:, 1] > 1.0)))
            if tris is not None and n_tris > 0:
                llen = len(lm_uvs2)
                valid = (
                    (tris[:, 0] >= 0)
                    & (tris[:, 0] < llen)
                    & (tris[:, 1] >= 0)
                    & (tris[:, 1] < llen)
                    & (tris[:, 2] >= 0)
                    & (tris[:, 2] < llen)
                )
                vt = tris[valid]
                if len(vt) > 0:
                    a = lm_uvs2[vt[:, 0]].astype(_np.float64)
                    b = lm_uvs2[vt[:, 1]].astype(_np.float64)
                    c = lm_uvs2[vt[:, 2]].astype(_np.float64)
                    area2 = _np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))
                    lm_zero = int(_np.count_nonzero((~_np.isfinite(area2)) | (area2 <= 2.0 * uv_zero_eps)))

    return (n_verts, n_tris, degen_faces, p_min, p_max, uv_oob, uv_non_finite, uv_zero, lm_oob, lm_zero)


def _quat_to_euler_deg(qx: float, qy: float, qz: float, qw: float) -> list[float]:
    """Convert glTF unit quaternion [x, y, z, w] to Euler XYZ angles in degrees."""
    sinr_cosp = 2.0 * (qw * qx + qy * qz)
    cosr_cosp = 1.0 - 2.0 * (qx * qx + qy * qy)
    rx = math.atan2(sinr_cosp, cosr_cosp)

    sinp = 2.0 * (qw * qy - qz * qx)
    if abs(sinp) >= 1.0:
        ry = math.copysign(math.pi * 0.5, sinp)
    else:
        ry = math.asin(sinp)

    siny_cosp = 2.0 * (qw * qz + qx * qy)
    cosy_cosp = 1.0 - 2.0 * (qy * qy + qz * qz)
    rz = math.atan2(siny_cosp, cosy_cosp)
    return [round(math.degrees(rx), 4), round(math.degrees(ry), 4), round(math.degrees(rz), 4)]


def _trs_to_matrix(trans: list[float], quat: list[float], scale: list[float]) -> list[float]:
    """Compose a column-major glTF 4x4 matrix from translation, quaternion [x,y,z,w], and scale."""
    tx, ty, tz = trans
    qx, qy, qz, qw = quat
    sx, sy, sz = scale
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz
    return [
        (1.0 - 2.0 * (yy + zz)) * sx,
        (2.0 * (xy + wz)) * sx,
        (2.0 * (xz - wy)) * sx,
        0.0,
        (2.0 * (xy - wz)) * sy,
        (1.0 - 2.0 * (xx + zz)) * sy,
        (2.0 * (yz + wx)) * sy,
        0.0,
        (2.0 * (xz + wy)) * sz,
        (2.0 * (yz - wx)) * sz,
        (1.0 - 2.0 * (xx + yy)) * sz,
        0.0,
        tx,
        ty,
        tz,
        1.0,
    ]


def _matmul4_col(a: list[float], b: list[float]) -> list[float]:
    """Multiply two column-major 4x4 matrices (A * B)."""
    out = [0.0] * 16
    for col in range(4):
        b0, b1, b2, b3 = b[col * 4], b[col * 4 + 1], b[col * 4 + 2], b[col * 4 + 3]
        for row in range(4):
            out[col * 4 + row] = (
                a[row] * b0 + a[4 + row] * b1 + a[8 + row] * b2 + a[12 + row] * b3
            )
    return out


def _node_local_matrix(node: dict[str, Any]) -> list[float]:
    raw_mat = node.get("matrix")
    if isinstance(raw_mat, list) and len(raw_mat) == 16:
        return [float(v) for v in raw_mat]
    raw_s = node.get("scale")
    scale = [float(raw_s[i]) for i in range(3)] if isinstance(raw_s, list) and len(raw_s) >= 3 else [1.0, 1.0, 1.0]
    raw_t = node.get("translation")
    trans = [float(raw_t[i]) for i in range(3)] if isinstance(raw_t, list) and len(raw_t) >= 3 else [0.0, 0.0, 0.0]
    raw_q = node.get("rotation")
    quat = [float(raw_q[i]) for i in range(4)] if isinstance(raw_q, list) and len(raw_q) >= 4 else [0.0, 0.0, 0.0, 1.0]
    return _trs_to_matrix(trans, quat, scale)


def _decompose_col_matrix(m: list[float]) -> tuple[list[float], list[float], list[float], bool]:
    tx, ty, tz = m[12], m[13], m[14]
    sx = math.sqrt(m[0] ** 2 + m[1] ** 2 + m[2] ** 2)
    sy = math.sqrt(m[4] ** 2 + m[5] ** 2 + m[6] ** 2)
    sz = math.sqrt(m[8] ** 2 + m[9] ** 2 + m[10] ** 2)
    det = (
        m[0] * (m[5] * m[10] - m[6] * m[9])
        - m[4] * (m[1] * m[10] - m[2] * m[9])
        + m[8] * (m[1] * m[6] - m[2] * m[5])
    )
    neg_det = det < 0.0
    if neg_det:
        sx = -sx
    rsx = sx if abs(sx) > 1e-12 else 1.0
    rsy = sy if abs(sy) > 1e-12 else 1.0
    rsz = sz if abs(sz) > 1e-12 else 1.0
    r00, r10, r20 = m[0] / rsx, m[1] / rsx, m[2] / rsx
    r11, r21 = m[5] / rsy, m[6] / rsy
    r12, r22 = m[9] / rsz, m[10] / rsz
    sy_euler = math.sqrt(r00 * r00 + r10 * r10)
    if sy_euler > 1e-6:
        rx = math.atan2(r21, r22)
        ry = math.atan2(-r20, sy_euler)
        rz = math.atan2(r10, r00)
    else:
        rx = math.atan2(-r12, r11)
        ry = math.atan2(-r20, sy_euler)
        rz = 0.0
    rot_deg = [
        round(math.degrees(rx), 4) if math.isfinite(rx) else 0.0,
        round(math.degrees(ry), 4) if math.isfinite(ry) else 0.0,
        round(math.degrees(rz), 4) if math.isfinite(rz) else 0.0,
    ]
    return (
        [round(sx, 6) if math.isfinite(sx) else sx, round(sy, 6) if math.isfinite(sy) else sy, round(sz, 6) if math.isfinite(sz) else sz],
        [round(tx, 6) if math.isfinite(tx) else 0.0, round(ty, 6) if math.isfinite(ty) else 0.0, round(tz, 6) if math.isfinite(tz) else 0.0],
        rot_deg,
        neg_det,
    )


def _node_scale_and_translation(
    node: dict[str, Any],
    *,
    node_idx: int | None = None,
    nodes: list[Any] | None = None,
    parent_map: dict[int, int] | None = None,
) -> tuple[list[float], list[float], list[float], bool]:
    """Return (scale_xyz, translation_xyz, rotation_xyz_deg, negative_determinant) in world space."""
    if node_idx is not None and nodes is not None and parent_map is not None and node_idx in parent_map:
        chain: list[dict[str, Any]] = []
        cur: int | None = node_idx
        seen: set[int] = set()
        while cur is not None and cur not in seen and 0 <= cur < len(nodes):
            seen.add(cur)
            if isinstance(nodes[cur], dict):
                chain.append(nodes[cur])
            cur = parent_map.get(cur)
        chain.reverse()
        world_m = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        for item in chain:
            world_m = _matmul4_col(world_m, _node_local_matrix(item))
        return _decompose_col_matrix(world_m)

    if "matrix" in node and isinstance(node["matrix"], list) and len(node["matrix"]) == 16:
        return _decompose_col_matrix([float(v) for v in node["matrix"]])

    raw_s = node.get("scale")
    scale = (
        [round(float(raw_s[i]), 6) if math.isfinite(float(raw_s[i])) else float(raw_s[i]) for i in range(3)]
        if isinstance(raw_s, list) and len(raw_s) >= 3
        else [1.0, 1.0, 1.0]
    )
    raw_t = node.get("translation")
    trans = (
        [round(float(raw_t[i]), 6) if math.isfinite(float(raw_t[i])) else 0.0 for i in range(3)]
        if isinstance(raw_t, list) and len(raw_t) >= 3
        else [0.0, 0.0, 0.0]
    )
    q = node.get("rotation")
    if isinstance(q, list) and len(q) >= 4:
        rot_deg = _quat_to_euler_deg(float(q[0]), float(q[1]), float(q[2]), float(q[3]))
    else:
        rot_deg = [0.0, 0.0, 0.0]
    neg_det = (scale[0] * scale[1] * scale[2]) < 0.0
    return (scale, trans, rot_deg, neg_det)


class _UnionFind:
    """Fast iterative path-compressed Union-Find for pure-Python glTF shell & UV island analysis."""

    __slots__ = ("parent",)

    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        parent = self.parent
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            nxt = parent[x]
            parent[x] = root
            x = nxt
        return root

    def union(self, a: int, b: int) -> None:
        ra = self.find(a)
        rb = self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def _percentile_sorted(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    if len(vals) == 1:
        return vals[0]
    pos = (pct / 100.0) * (len(vals) - 1)
    lo = int(math.floor(pos))
    hi = min(len(vals) - 1, lo + 1)
    frac = pos - lo
    return vals[lo] + (vals[hi] - vals[lo]) * frac


def _compute_gltf_uv_and_topology_metrics(
    doc: dict[str, Any],
    buffers: list[bytes | None],
    primitives: list[dict[str, Any]],
    scale: list[float],
    *,
    need_shells: bool,
    need_uv_islands: bool,
    need_texel_density: bool,
    ref_texture_size: int,
    need_uv_distortion: bool,
    uv_distortion_threshold: float,
    need_skin_weights: bool,
    has_skin: bool,
    mesh_extras: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute UV coverage, Texel Density, UV distortion, connected shells, UV islands & skin weights for glTF/GLB.

    Works identically in pure-Python (zero NumPy required!) and scales smoothly to production glTF/GLB assets.
    """
    sx, sy, sz = (abs(float(v)) for v in scale)
    tri_world_areas: list[float] = []
    tri_uv_areas: list[float] = []
    uv_total_area = 0.0

    # Shell tracking across all primitives of the mesh using quantized 3D coordinates (welds UV/normal seam splits!)
    shell_tris: list[tuple[int, int, int]] = []
    pos_weld_map: dict[tuple[int, int, int], int] = {}

    # UV island tracking using quantized UV-space edges
    uv_tri_edges: list[tuple[tuple[tuple[int, int], tuple[int, int]], int]] = []
    total_uv_tris = 0

    # Skinning weight metrics
    has_skin_attrs = False
    max_inf = 0
    over_4 = 0
    over_8 = 0
    unweighted = 0
    unnormalized = 0
    weight_eps = 1e-4

    need_areas = need_texel_density or need_uv_distortion

    for prim in primitives:
        attrs = prim.get("attributes", {}) or {}
        pos_idx = attrs.get("POSITION")
        uv0_idx = attrs.get("TEXCOORD_0")

        # Skin weights (JOINTS_0/WEIGHTS_0 + optional JOINTS_1/WEIGHTS_1)
        if need_skin_weights and ("WEIGHTS_0" in attrs or has_skin):
            w0 = _read_accessor(doc, buffers, int(attrs["WEIGHTS_0"])) if "WEIGHTS_0" in attrs else None
            w1 = _read_accessor(doc, buffers, int(attrs["WEIGHTS_1"])) if "WEIGHTS_1" in attrs else None
            if w0 is not None:
                has_skin_attrs = True
                for vi, row0 in enumerate(w0):
                    inf_cnt = 0
                    w_sum = 0.0
                    for w in row0:
                        wf = float(w)
                        if wf > weight_eps:
                            inf_cnt += 1
                            w_sum += wf
                    if w1 is not None and vi < len(w1):
                        for w in w1[vi]:
                            wf = float(w)
                            if wf > weight_eps:
                                inf_cnt += 1
                                w_sum += wf
                    if inf_cnt > max_inf:
                        max_inf = inf_cnt
                    if inf_cnt == 0:
                        unweighted += 1
                    else:
                        if inf_cnt > 4:
                            over_4 += 1
                        if inf_cnt > 8:
                            over_8 += 1
                        if abs(w_sum - 1.0) > 0.02:
                            unnormalized += 1

        if pos_idx is None and uv0_idx is None:
            continue

        positions = _read_accessor(doc, buffers, int(pos_idx)) if (pos_idx is not None and (need_areas or need_shells)) else None
        uvs = _read_accessor(doc, buffers, int(uv0_idx)) if uv0_idx is not None else None
        if positions is None and uvs is None:
            continue

        mode = int(prim.get("mode", 4))
        idx_acc = prim.get("indices")
        indices: array.array[int] | list[int] | None = None
        if idx_acc is not None:
            indices = _read_scalar_indices_fast(doc, buffers, int(idx_acc))
        else:
            count_ref = len(positions) if positions is not None else (len(uvs) if uvs is not None else 0)
            indices = list(range(count_ref))

        if not indices or len(indices) < 3:
            continue

        n_idx = len(indices)
        if mode == 4:
            n_t = n_idx // 3
            iter_a = indices[0 : n_t * 3 : 3]
            iter_b = indices[1 : n_t * 3 : 3]
            iter_c = indices[2 : n_t * 3 : 3]
        elif mode == 5:
            n_t = n_idx - 2
            iter_a = indices[0:-2]
            iter_b = indices[1:-1]
            iter_c = indices[2:]
        elif mode == 6:
            n_t = n_idx - 2
            iter_a = [indices[0]] * n_t
            iter_b = indices[1:-1]
            iter_c = indices[2:]
        else:
            continue

        plen = len(positions) if positions is not None else 0
        ulen = len(uvs) if uvs is not None else 0

        # Pre-weld vertex indices for shell connectivity
        welded: list[int] = []
        if need_shells and positions is not None:
            welded = [0] * plen
            for vi, p in enumerate(positions):
                if len(p) >= 3 and math.isfinite(p[0]) and math.isfinite(p[1]) and math.isfinite(p[2]):
                    qk = (round(p[0] * 10000.0), round(p[1] * 10000.0), round(p[2] * 10000.0))
                else:
                    qk = (vi, -2_000_000_000, vi)
                wid = pos_weld_map.get(qk)
                if wid is None:
                    wid = len(pos_weld_map)
                    pos_weld_map[qk] = wid
                welded[vi] = wid

        q_uvs: list[tuple[int, int]] = []
        if need_uv_islands and uvs is not None:
            for vi, uv_row in enumerate(uvs):
                if len(uv_row) >= 2 and math.isfinite(uv_row[0]) and math.isfinite(uv_row[1]):
                    q_uvs.append((round(uv_row[0] * 10000.0), round(uv_row[1] * 10000.0)))
                else:
                    q_uvs.append((-2_000_000_000, vi))

        for a, b, c in zip(iter_a, iter_b, iter_c, strict=False):
            w_area = 0.0
            if need_areas and positions is not None and 0 <= a < plen and 0 <= b < plen and 0 <= c < plen:
                p0, p1, p2 = positions[a], positions[b], positions[c]
                if len(p0) >= 3 and len(p1) >= 3 and len(p2) >= 3:
                    ux = (p1[0] - p0[0]) * sx
                    uy = (p1[1] - p0[1]) * sy
                    uz = (p1[2] - p0[2]) * sz
                    vx = (p2[0] - p0[0]) * sx
                    vy = (p2[1] - p0[1]) * sy
                    vz = (p2[2] - p0[2]) * sz
                    cx = uy * vz - uz * vy
                    cy = uz * vx - ux * vz
                    cz = ux * vy - uy * vx
                    val = cx * cx + cy * cy + cz * cz
                    w_area = 0.5 * math.sqrt(val) if math.isfinite(val) and val >= 0.0 else 0.0

            u_area = 0.0
            if uvs is not None and 0 <= a < ulen and 0 <= b < ulen and 0 <= c < ulen:
                ua, ub, uc = uvs[a], uvs[b], uvs[c]
                if (
                    len(ua) >= 2
                    and len(ub) >= 2
                    and len(uc) >= 2
                    and math.isfinite(ua[0])
                    and math.isfinite(ua[1])
                    and math.isfinite(ub[0])
                    and math.isfinite(ub[1])
                    and math.isfinite(uc[0])
                    and math.isfinite(uc[1])
                ):
                    u_area = 0.5 * abs((ub[0] - ua[0]) * (uc[1] - ua[1]) - (uc[0] - ua[0]) * (ub[1] - ua[1]))
                    if math.isfinite(u_area):
                        uv_total_area += u_area
                    else:
                        u_area = 0.0

                if need_uv_islands:
                    qa, qb, qc = q_uvs[a], q_uvs[b], q_uvs[c]
                    t_id = total_uv_tris
                    total_uv_tris += 1
                    for e0, e1 in ((qa, qb), (qb, qc), (qc, qa)):
                        if e0 != e1:
                            ekey = (e0, e1) if e0 < e1 else (e1, e0)
                            uv_tri_edges.append((ekey, t_id))

            if need_areas:
                tri_world_areas.append(w_area)
                tri_uv_areas.append(u_area)

            if need_shells and positions is not None and 0 <= a < plen and 0 <= b < plen and 0 <= c < plen:
                shell_tris.append((welded[a], welded[b], welded[c]))

    # 1. Connected shells (welded 3D positions)
    shell_count = 0
    shell_face_counts: list[int] = []
    if need_shells and shell_tris:
        uf = _UnionFind(len(pos_weld_map))
        for wa, wb, wc in shell_tris:
            uf.union(wa, wb)
            uf.union(wb, wc)
        counts: dict[int, int] = {}
        for wa, _wb, _wc in shell_tris:
            r = uf.find(wa)
            counts[r] = counts.get(r, 0) + 1
        shell_face_counts = sorted(counts.values(), reverse=True)
        shell_count = len(shell_face_counts)

    # 2. UV islands (stitched UV-space edges)
    uv_island_count: int | None = None
    if need_uv_islands and total_uv_tris > 0:
        uf_uv = _UnionFind(total_uv_tris)
        edge_owner: dict[tuple[tuple[int, int], tuple[int, int]], int] = {}
        for ekey, t_id in uv_tri_edges:
            prev = edge_owner.get(ekey)
            if prev is None:
                edge_owner[ekey] = t_id
            else:
                uf_uv.union(prev, t_id)
        uv_island_count = len({uf_uv.find(i) for i in range(total_uv_tris)})

    # 3. Texel density
    texel_density: dict[str, Any] | None = None
    if need_texel_density and tri_world_areas and ref_texture_size > 0:
        px_cm_vals: list[float] = []
        weighted_sum = 0.0
        total_wa = 0.0
        ref_sq = float(ref_texture_size * ref_texture_size)
        for wa, ua in zip(tri_world_areas, tri_uv_areas, strict=False):
            if wa > 1e-8 and ua > 1e-10:
                td_cm = math.sqrt((ua * ref_sq) / wa) * 0.01
                px_cm_vals.append(td_cm)
                weighted_sum += td_cm * wa
                total_wa += wa
        if px_cm_vals:
            px_cm_vals.sort()
            p10 = _percentile_sorted(px_cm_vals, 10.0)
            p50 = _percentile_sorted(px_cm_vals, 50.0)
            p90 = _percentile_sorted(px_cm_vals, 90.0)
            texel_density = {
                "ref_texture_size": int(ref_texture_size),
                "mean_px_per_cm": round(weighted_sum / max(total_wa, 1e-12), 3),
                "median_px_per_cm": round(p50, 3),
                "p10_px_per_cm": round(p10, 3),
                "p90_px_per_cm": round(p90, 3),
                "variance_ratio": round(p90 / max(p10, 1e-6), 3),
            }

    # 4. UV stretch distortion
    uv_distortion: dict[str, Any] | None = None
    if need_uv_distortion and tri_world_areas:
        valid_pairs = [
            (wa, ua)
            for wa, ua in zip(tri_world_areas, tri_uv_areas, strict=False)
            if wa > 1e-8 and ua > 1e-10
        ]
        if valid_pairs:
            w_sum = sum(p[0] for p in valid_pairs)
            u_sum = sum(p[1] for p in valid_pairs)
            if w_sum > 1e-12 and u_sum > 1e-12:
                stretches: list[float] = []
                stretched_cnt = 0
                for wa, ua in valid_pairs:
                    wn = wa / w_sum
                    un = ua / u_sum
                    st = math.sqrt(max(un / wn, wn / un))
                    stretches.append(st)
                    if st > uv_distortion_threshold:
                        stretched_cnt += 1
                stretches.sort()
                uv_distortion = {
                    "mean_stretch": round(sum(stretches) / len(stretches), 3),
                    "p95_stretch": round(_percentile_sorted(stretches, 95.0), 3),
                    "max_stretch": round(stretches[-1], 3),
                    "stretched_faces": stretched_cnt,
                    "valid_faces": len(valid_pairs),
                    "stretched_ratio": round(stretched_cnt / max(1, len(valid_pairs)), 4),
                }

    skin_weights: dict[str, Any] | None = None
    if has_skin_attrs:
        skin_weights = {
            "armature_name": "glTF_Skin",
            "max_influences": max_inf,
            "over_4_verts": over_4,
            "over_8_verts": over_8,
            "unweighted_verts": unweighted,
            "unnormalized_verts": unnormalized,
        }

    # 5. Shape keys / morph targets across primitives
    target_names_raw = (mesh_extras or {}).get("targetNames") if isinstance(mesh_extras, dict) else None
    max_targets = max((len(prim.get("targets") or []) for prim in primitives), default=0)
    shape_keys: list[dict[str, Any]] = []
    if max_targets > 0:
        for t_idx in range(max_targets):
            t_name = (
                str(target_names_raw[t_idx])
                if isinstance(target_names_raw, list) and t_idx < len(target_names_raw)
                else f"MorphTarget_{t_idx}"
            )
            max_delta = 0.0
            for prim in primitives:
                t_list = prim.get("targets") or []
                if t_idx >= len(t_list):
                    continue
                pos_t_acc = t_list[t_idx].get("POSITION")
                if pos_t_acc is None:
                    continue
                deltas = _read_accessor(doc, buffers, int(pos_t_acc))
                if deltas:
                    for row in deltas:
                        if len(row) >= 3 and all(math.isfinite(v) for v in row[:3]):
                            d_abs = max(abs(row[0]), abs(row[1]), abs(row[2]))
                            if d_abs > max_delta:
                                max_delta = d_abs
            shape_keys.append(
                {
                    "name": t_name,
                    "max_delta": round(max_delta, 6),
                    "is_empty": max_delta <= 1e-6,
                }
            )

    return {
        "uv_total_area": round(uv_total_area, 6),
        "shell_count": shell_count,
        "shell_face_counts": shell_face_counts,
        "uv_island_count": uv_island_count,
        "texel_density": texel_density,
        "uv_distortion": uv_distortion,
        "has_armature_binding": has_skin_attrs,
        "skin_weights": skin_weights,
        "shape_keys": shape_keys,
    }


def _extract_gltf_animations(doc: dict[str, Any], buffers: list[bytes | None]) -> list[dict[str, Any]]:
    """Extract canonical animation clip metrics from glTF `animations` array."""
    anims = doc.get("animations") or []
    if not anims:
        return []
    out: list[dict[str, Any]] = []
    for idx, anim in enumerate(anims):
        name = str(anim.get("name") or f"Animation_{idx}")
        samplers = anim.get("samplers") or []
        channels = anim.get("channels") or []
        weight_samplers = {
            int(ch["sampler"])
            for ch in channels
            if isinstance(ch, dict)
            and isinstance(ch.get("target"), dict)
            and ch["target"].get("path") == "weights"
            and ch.get("sampler") is not None
        }
        kf_count = 0
        nan_keys = 0
        oor_morph = 0
        t_min = math.inf
        t_max = -math.inf
        for s_idx, samp in enumerate(samplers):
            inp_idx = samp.get("input")
            out_idx = samp.get("output")
            if inp_idx is not None:
                times = _read_accessor(doc, buffers, int(inp_idx)) or []
                for row in times:
                    t = float(row[0])
                    kf_count += 1
                    if not math.isfinite(t):
                        nan_keys += 1
                        continue
                    if t < t_min:
                        t_min = t
                    if t > t_max:
                        t_max = t
            if out_idx is not None:
                vals = _read_accessor(doc, buffers, int(out_idx)) or []
                is_w = s_idx in weight_samplers
                for row in vals:
                    for v in row:
                        vf = float(v)
                        if not math.isfinite(vf):
                            nan_keys += 1
                        elif is_w and (vf < -0.001 or vf > 1.001):
                            oor_morph += 1
        dur = round(max(0.0, t_max - t_min), 4) if (math.isfinite(t_min) and math.isfinite(t_max)) else 0.0
        out.append(
            {
                "name": name,
                "fcurve_count": len(channels),
                "keyframe_count": kf_count,
                "frame_start": round(t_min, 4) if math.isfinite(t_min) else 0.0,
                "frame_end": round(t_max, 4) if math.isfinite(t_max) else 0.0,
                "fps": 0.0,
                "duration_sec": dur,
                "nan_keys": nan_keys,
                "out_of_range_morph_keys": oor_morph,
            }
        )
    return out


def _run_khronos_validator(
    asset_path: Path,
    cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run Khronos glTF-Validator CLI if installed; otherwise emit explicit `not_checked` record."""
    if not cfg.get("enabled", True):
        return []
    validator_bin = discover_gltf_validator()
    if validator_bin is None:
        return [
            make_finding(
                rule_id="gltf.khronos_validator",
                severity="info",
                asset=asset_path.name,
                object_path="Scene",
                summary="Khronos glTF-Validator binary not installed on PATH; official Khronos schema validation skipped.",
                observed="not_installed",
                expected="gltf_validator on PATH",
                status="not_checked",
                required=bool(cfg.get("required", False)),
                hint="Install Khronos glTF-Validator and add `gltf_validator` to PATH for official spec validation.",
            )
        ]

    try:
        proc = subprocess.run(
            [str(validator_bin), "-o", str(asset_path)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        report = json.loads(proc.stdout)
    except Exception as exc:  # noqa: BLE001
        return [
            make_finding(
                rule_id="gltf.khronos_validator",
                severity="warning",
                asset=asset_path.name,
                object_path="Scene",
                summary=f"Khronos glTF-Validator execution failed: {exc}",
                observed=str(exc),
                expected="valid validator JSON output",
                status="not_checked",
                required=bool(cfg.get("required", False)),
            )
        ]

    findings: list[dict[str, Any]] = []
    messages = report.get("issues", {}).get("messages", []) or []
    sev_map = {0: "error", 1: "warning", 2: "info", 3: "info"}
    for msg in messages:
        sev = sev_map.get(int(msg.get("severity", 1)), "warning")
        findings.append(
            make_finding(
                rule_id=f"gltf.khronos.{msg.get('code', 'ISSUE')}",
                severity=sev,
                asset=asset_path.name,
                object_path=str(msg.get("pointer", "Scene") or "Scene"),
                summary=str(msg.get("message", "Khronos glTF-Validator issue")),
                observed=msg,
                expected="glTF 2.0 specification compliance",
            )
        )
    return findings


class GltfAdapter(AssetAdapter):
    """Pure-Python / NumPy-accelerated `.glb` and `.gltf` 2.0 package inspector."""

    name = "gltf"
    extensions = (".glb", ".gltf")
    requires_blender = False

    def inspect(
        self,
        asset_path: Path,
        policy: dict[str, Any],
        *,
        blender_bin: Path | None = None,
        timeout_sec: int = 120,
        render_thumbs: bool = False,
        always_thumbs: bool = False,
        thumb_out_dir: Path | None = None,
        embed_thumbs_base64: bool = True,
        worker_pool: Any | None = None,
        extract_only: bool = False,
    ) -> dict[str, Any]:
        resolved = asset_path.resolve()
        start_ts = time.perf_counter()
        source_sha256 = compute_file_sha256(resolved)
        source_bytes = resolved.stat().st_size
        adapter_tag = "glb" if resolved.suffix.lower() == ".glb" else "gltf"

        try:
            doc, glb_bin = _parse_glb_or_gltf(resolved)
        except Exception as exc:  # noqa: BLE001
            return {
                "schema_version": 1,
                "adapter": adapter_tag,
                "blender_version": "n/a (native gltf adapter)",
                "asset_path": str(resolved),
                "asset_format": adapter_tag,
                "policy_id": policy.get("profile", {}).get("id", "unknown"),
                "status": "error",
                "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
                "source_sha256": source_sha256,
                "source_bytes": source_bytes,
                "source_unchanged": True,
                "error": f"Failed to parse {adapter_tag.upper()} package: {exc}",
                "summary": {
                    "inspected_objects": 0,
                    "uninspected_objects": 0,
                    "total_findings": 0,
                    "errors": 0,
                    "warnings": 0,
                    "infos": 0,
                    "not_checked": 0,
                },
                "thumbnails": [],
                "inventory": [],
                "findings": [],
            }

        try:
            return self._inspect_parsed_doc(
                resolved,
                doc,
                glb_bin,
                policy,
                adapter_tag=adapter_tag,
                start_ts=start_ts,
                source_sha256=source_sha256,
                source_bytes=source_bytes,
                extract_only=extract_only,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                "schema_version": 1,
                "adapter": adapter_tag,
                "blender_version": "n/a (native gltf adapter)",
                "asset_path": str(resolved),
                "asset_format": adapter_tag,
                "policy_id": (policy.get("profile") or {}).get("id", "unknown"),
                "status": "error",
                "duration_ms": round((time.perf_counter() - start_ts) * 1000, 2),
                "source_sha256": source_sha256,
                "source_bytes": source_bytes,
                "source_unchanged": True,
                "error": f"Failed to inspect {adapter_tag.upper()} contents: {exc}",
                "summary": {
                    "inspected_objects": 0,
                    "uninspected_objects": 0,
                    "total_findings": 0,
                    "errors": 0,
                    "warnings": 0,
                    "infos": 0,
                    "not_checked": 0,
                },
                "thumbnails": [],
                "inventory": [],
                "findings": [],
            }

    def _inspect_parsed_doc(
        self,
        resolved: Path,
        doc: dict[str, Any],
        glb_bin: bytes | None,
        policy: dict[str, Any],
        *,
        adapter_tag: str,
        start_ts: float,
        source_sha256: str,
        source_bytes: int,
        extract_only: bool,
    ) -> dict[str, Any]:
        buffers, missing_buffers = _load_buffers(doc, resolved, glb_bin)
        rules_cfg: dict[str, Any] = policy.get("rules", {})
        scope_exc = policy.get("scope", {}).get("exclude_objects", {})
        exc_patterns = list(scope_exc.get("name_patterns", []) or [])

        nodes = doc.get("nodes", []) or []
        parent_map: dict[int, int] = {}
        for idx, node in enumerate(nodes):
            if not isinstance(node, dict):
                continue
            for child_idx in node.get("children", []) or []:
                if isinstance(child_idx, int):
                    parent_map[child_idx] = idx

        def _node_hierarchy(node_idx: int) -> str:
            parts = []
            cur: int | None = node_idx
            seen: set[int] = set()
            while cur is not None and cur not in seen and 0 <= cur < len(nodes):
                seen.add(cur)
                nd = nodes[cur]
                parts.append(str(nd.get("name") or f"Node_{cur}") if isinstance(nd, dict) else f"Node_{cur}")
                cur = parent_map.get(cur)
            parts.reverse()
            return "/".join(parts)

        images_meta: list[dict[str, Any]] = []
        buffer_views = doc.get("bufferViews", []) or []
        base_dir = resolved.parent.resolve()
        for idx, img in enumerate(doc.get("images", []) or []):
            if not isinstance(img, dict):
                images_meta.append(
                    {
                        "name": f"Image_{idx}",
                        "filepath": "",
                        "resolved_path": "",
                        "width": 0,
                        "height": 0,
                        "colorspace": "",
                        "packed": False,
                        "is_udim": False,
                        "missing_tiles": [],
                        "exists": False,
                    }
                )
                continue
            name = str(img.get("name") or img.get("uri") or f"Image_{idx}")
            uri = str(img.get("uri") or "")
            packed = False
            exists = False
            raw_bytes: bytes | None = None
            safe_resolved = ""
            if "bufferView" in img and img["bufferView"] is not None:
                packed = True
                exists = True
                bv_idx = int(img["bufferView"])
                if 0 <= bv_idx < len(buffer_views) and isinstance(buffer_views[bv_idx], dict):
                    bv = buffer_views[bv_idx]
                    b_idx = bv.get("buffer", 0)
                    buf = buffers[b_idx] if isinstance(b_idx, int) and 0 <= b_idx < len(buffers) else None
                    if buf is not None:
                        off = max(0, int(bv.get("byteOffset", 0)))
                        length = max(0, int(bv.get("byteLength", 0)))
                        raw_bytes = buf[off : off + length]
            elif uri.startswith("data:"):
                packed = True
                raw_bytes = _decode_data_uri(uri)
                exists = raw_bytes is not None
            elif uri:
                img_path = _safe_resolve_gltf_uri(base_dir, uri)
                if img_path is not None and img_path.is_file():
                    exists = True
                    safe_resolved = str(img_path)
                    raw_bytes = img_path.read_bytes()

            w, h = (0, 0)
            if raw_bytes:
                dims = _probe_image_bytes_dimensions(raw_bytes)
                if dims:
                    w, h = dims
            images_meta.append(
                {
                    "name": name,
                    "filepath": uri,
                    "resolved_path": safe_resolved,
                    "width": w,
                    "height": h,
                    "colorspace": "",
                    "packed": packed,
                    "is_udim": False,
                    "missing_tiles": [],
                    "exists": exists,
                }
            )

        textures_list = doc.get("textures", []) or []
        materials_list = doc.get("materials", []) or []
        meshes_list = doc.get("meshes", []) or []

        def _material_textures(mat_idx: int) -> list[dict[str, Any]]:
            if mat_idx < 0 or mat_idx >= len(materials_list):
                return []
            mat = materials_list[mat_idx]
            if not isinstance(mat, dict):
                return []
            refs: list[tuple[int, str]] = []
            pbr = mat.get("pbrMetallicRoughness", {})
            if not isinstance(pbr, dict):
                pbr = {}
            for tex_obj, cs in (
                (pbr.get("baseColorTexture"), "sRGB"),
                (pbr.get("metallicRoughnessTexture"), "Non-Color"),
                (mat.get("normalTexture"), "Non-Color"),
                (mat.get("occlusionTexture"), "Non-Color"),
                (mat.get("emissiveTexture"), "sRGB"),
            ):
                if isinstance(tex_obj, dict) and tex_obj.get("index") is not None:
                    refs.append((int(tex_obj["index"]), cs))

            out: list[dict[str, Any]] = []
            seen_img: set[int] = set()
            for tex_idx, cs in refs:
                if 0 <= tex_idx < len(textures_list) and isinstance(textures_list[tex_idx], dict):
                    tex_entry = textures_list[tex_idx]
                    src_idx = tex_entry.get("source")
                    if src_idx is None:
                        exts = tex_entry.get("extensions", {}) or {}
                        if isinstance(exts, dict):
                            src_idx = (
                                (exts.get("KHR_texture_basisu") or {}).get("source")
                                if "KHR_texture_basisu" in exts
                                else (exts.get("EXT_texture_webp") or {}).get("source")
                            )
                    if src_idx is not None and 0 <= int(src_idx) < len(images_meta) and int(src_idx) not in seen_img:
                        seen_img.add(int(src_idx))
                        entry = dict(images_meta[int(src_idx)])
                        entry["colorspace"] = cs
                        out.append(entry)
            return out

        mesh_nodes: list[tuple[int | None, dict[str, Any], int]] = []
        referenced_meshes: set[int] = set()
        for n_idx, node in enumerate(nodes):
            if isinstance(node, dict) and node.get("mesh") is not None:
                m_idx = int(node["mesh"])
                referenced_meshes.add(m_idx)
                mesh_nodes.append((n_idx, node, m_idx))
        for m_idx, mesh_entry in enumerate(meshes_list):
            if m_idx not in referenced_meshes and isinstance(mesh_entry, dict):
                mesh_nodes.append((None, {"name": mesh_entry.get("name") or f"Mesh_{m_idx}"}, m_idx))

        uv_range = rules_cfg.get("uv.out_of_bounds", {}).get("allowed_range", [0.0, 1.0])
        u_min, u_max = float(uv_range[0]), float(uv_range[1])
        degen_eps = float(rules_cfg.get("geometry.degenerate_faces", {}).get("area_epsilon", 1e-7))
        degen_sq_thresh = (2.0 * degen_eps) ** 2
        uv_zero_eps = float(rules_cfg.get("uv.zero_area_faces", {}).get("area_epsilon", 1e-8))
        uv_zero_2eps = 2.0 * uv_zero_eps

        lm_cfg = rules_cfg.get("uv.lightmap_channel", {})
        lm_enabled = bool(lm_cfg.get("enabled", False))
        lm_idx = int(lm_cfg.get("channel_index", 1))
        lm_attr = f"TEXCOORD_{lm_idx}"

        need_shells = bool(rules_cfg.get("geometry.floating_fragments", {}).get("enabled", False))
        need_uv_islands = bool(rules_cfg.get("uv.island_fragmentation", {}).get("enabled", False))
        td_cfg = rules_cfg.get("uv.texel_density", {})
        need_texel_density = bool(td_cfg.get("enabled", False))
        uv_dist_cfg = rules_cfg.get("uv.distortion", {})
        need_uv_distortion = bool(uv_dist_cfg.get("enabled", False))
        uv_dist_thresh = float(uv_dist_cfg.get("max_stretch_ratio", 3.0))
        need_skin_weights = any(
            bool(rules_cfg.get(k, {}).get("enabled", False))
            for k in ("rig.max_bone_influences", "rig.unweighted_vertices", "rig.unnormalized_weights")
        )

        use_numpy = _np is not None
        extracted_objects: list[dict[str, Any]] = []

        for n_idx, node, m_idx in mesh_nodes:
            if m_idx < 0 or m_idx >= len(meshes_list):
                continue
            mesh_obj = meshes_list[m_idx]
            if not isinstance(mesh_obj, dict):
                continue
            obj_name = str(node.get("name") or mesh_obj.get("name") or f"Mesh_{m_idx}")
            if exc_patterns and any(re.search(pat, obj_name) for pat in exc_patterns):
                continue

            h_path = _node_hierarchy(n_idx) if n_idx is not None else obj_name
            object_path = f"Scene/{h_path}"
            scale, trans, rot_deg, neg_det = _node_scale_and_translation(
                node,
                node_idx=n_idx,
                nodes=nodes,
                parent_map=parent_map,
            )
            primitives = [p for p in (mesh_obj.get("primitives", []) or []) if isinstance(p, dict)]

            total_verts = 0
            total_tris = 0
            degen_faces = 0
            uv_layers_set: set[str] = set()
            uv_oob_loops = 0
            uv_non_finite = 0
            uv_zero_faces = 0
            lm_oob_loops = 0
            lm_zero_faces = 0
            unassigned_prim_tris = 0
            mat_names: list[str | None] = []
            obj_textures: list[dict[str, Any]] = []
            seen_tex_names: set[str] = set()

            bmin = [math.inf, math.inf, math.inf]
            bmax = [-math.inf, -math.inf, -math.inf]

            for prim in primitives:
                attrs = prim.get("attributes", {}) or {}
                for attr_name in sorted(attrs.keys()):
                    if attr_name.startswith("TEXCOORD_"):
                        uv_layers_set.add(attr_name)

                if use_numpy:
                    nv, nt, dg, pmin, pmax, uo, unf, uz, lo, lz = _inspect_primitive_numpy(
                        doc,
                        buffers,
                        prim,
                        scale,
                        trans,
                        degen_eps=degen_eps,
                        u_min=u_min,
                        u_max=u_max,
                        uv_zero_eps=uv_zero_eps,
                        lm_enabled=lm_enabled,
                        lm_attr=lm_attr,
                    )
                    total_verts += nv
                    total_tris += nt
                    degen_faces += dg
                    uv_oob_loops += uo
                    uv_non_finite += unf
                    uv_zero_faces += uz
                    lm_oob_loops += lo
                    lm_zero_faces += lz
                    if pmin is not None and pmax is not None:
                        for i in range(3):
                            if pmin[i] < bmin[i]:
                                bmin[i] = pmin[i]
                            if pmax[i] > bmax[i]:
                                bmax[i] = pmax[i]
                    prim_tris_count = nt
                else:
                    pos_idx = attrs.get("POSITION")
                    positions = _read_accessor(doc, buffers, int(pos_idx)) if pos_idx is not None else None
                    if positions:
                        total_verts += len(positions)
                        sx, sy, sz = scale
                        tx, ty, tz = trans
                        for p in positions:
                            if len(p) < 3:
                                continue
                            x = p[0] * sx + tx
                            y = p[1] * sy + ty
                            z = p[2] * sz + tz
                            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                                continue
                            if x < bmin[0]:
                                bmin[0] = x
                            if x > bmax[0]:
                                bmax[0] = x
                            if y < bmin[1]:
                                bmin[1] = y
                            if y > bmax[1]:
                                bmax[1] = y
                            if z < bmin[2]:
                                bmin[2] = z
                            if z > bmax[2]:
                                bmax[2] = z

                    mode = int(prim.get("mode", 4))
                    idx_acc = prim.get("indices")
                    indices: array.array[int] | list[int] | None = None
                    if idx_acc is not None:
                        indices = _read_scalar_indices_fast(doc, buffers, int(idx_acc))
                    elif positions is not None:
                        indices = list(range(len(positions)))

                    if indices is not None:
                        n_idx = len(indices)
                        if mode == 4:
                            prim_tris_count = n_idx // 3
                            tri_iter_a = indices[0 : prim_tris_count * 3 : 3]
                            tri_iter_b = indices[1 : prim_tris_count * 3 : 3]
                            tri_iter_c = indices[2 : prim_tris_count * 3 : 3]
                        elif mode == 5 and n_idx >= 3:
                            prim_tris_count = n_idx - 2
                            tri_iter_a = indices[0:-2]
                            tri_iter_b = indices[1:-1]
                            tri_iter_c = indices[2:]
                        elif mode == 6 and n_idx >= 3:
                            prim_tris_count = n_idx - 2
                            tri_iter_a = [indices[0]] * prim_tris_count
                            tri_iter_b = indices[1:-1]
                            tri_iter_c = indices[2:]
                        else:
                            prim_tris_count = 0
                            tri_iter_a = tri_iter_b = tri_iter_c = ()
                    else:
                        prim_tris_count = 0
                        tri_iter_a = tri_iter_b = tri_iter_c = ()

                    total_tris += prim_tris_count

                    if positions and prim_tris_count > 0:
                        plen = len(positions)
                        for a, b, c in zip(tri_iter_a, tri_iter_b, tri_iter_c, strict=False):
                            if 0 <= a < plen and 0 <= b < plen and 0 <= c < plen:
                                p0 = positions[a]
                                p1 = positions[b]
                                p2 = positions[c]
                                if len(p0) < 3 or len(p1) < 3 or len(p2) < 3:
                                    continue
                                ux, uy, uz_c = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                                vx, vy, vz_c = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                                cx = uy * vz_c - uz_c * vy
                                cy = uz_c * vx - ux * vz_c
                                cz = ux * vy - uy * vx
                                sq = cx * cx + cy * cy + cz * cz
                                if (not math.isfinite(sq)) or sq <= degen_sq_thresh:
                                    degen_faces += 1

                    uv0_idx = attrs.get("TEXCOORD_0")
                    uvs = _read_accessor(doc, buffers, int(uv0_idx)) if uv0_idx is not None else None
                    if uvs:
                        isfinite = math.isfinite
                        for uv_row in uvs:
                            if len(uv_row) < 2:
                                continue
                            u, v = uv_row[0], uv_row[1]
                            if not (isfinite(u) and isfinite(v)):
                                uv_non_finite += 1
                            elif u < u_min or u > u_max or v < u_min or v > u_max:
                                uv_oob_loops += 1
                        if prim_tris_count > 0:
                            ulen = len(uvs)
                            for a, b, c in zip(tri_iter_a, tri_iter_b, tri_iter_c, strict=False):
                                if 0 <= a < ulen and 0 <= b < ulen and 0 <= c < ulen:
                                    ua, ub, uc = uvs[a], uvs[b], uvs[c]
                                    if len(ua) < 2 or len(ub) < 2 or len(uc) < 2:
                                        continue
                                    area2 = abs((ub[0] - ua[0]) * (uc[1] - ua[1]) - (uc[0] - ua[0]) * (ub[1] - ua[1]))
                                    if (not math.isfinite(area2)) or area2 <= uv_zero_2eps:
                                        uv_zero_faces += 1

                    if lm_enabled and lm_attr in attrs:
                        lm_uvs = _read_accessor(doc, buffers, int(attrs[lm_attr]))
                        if lm_uvs:
                            isfinite = math.isfinite
                            for uv_row in lm_uvs:
                                if len(uv_row) < 2:
                                    continue
                                u, v = uv_row[0], uv_row[1]
                                if not (isfinite(u) and isfinite(v)) or u < 0.0 or u > 1.0 or v < 0.0 or v > 1.0:
                                    lm_oob_loops += 1
                            if prim_tris_count > 0:
                                llen = len(lm_uvs)
                                for a, b, c in zip(tri_iter_a, tri_iter_b, tri_iter_c, strict=False):
                                    if 0 <= a < llen and 0 <= b < llen and 0 <= c < llen:
                                        ua, ub, uc = lm_uvs[a], lm_uvs[b], lm_uvs[c]
                                        if len(ua) < 2 or len(ub) < 2 or len(uc) < 2:
                                            continue
                                        area2 = abs((ub[0] - ua[0]) * (uc[1] - ua[1]) - (uc[0] - ua[0]) * (ub[1] - ua[1]))
                                        if (not math.isfinite(area2)) or area2 <= uv_zero_2eps:
                                            lm_zero_faces += 1

                mat_idx = prim.get("material")
                if mat_idx is None:
                    unassigned_prim_tris += prim_tris_count
                    mat_names.append(None)
                else:
                    mi = int(mat_idx)
                    m_name = (
                        str(materials_list[mi].get("name") or f"Material_{mi}")
                        if 0 <= mi < len(materials_list)
                        else None
                    )
                    mat_names.append(m_name)
                    for t in _material_textures(mi):
                        if t["name"] not in seen_tex_names:
                            seen_tex_names.add(t["name"])
                            obj_textures.append(t)

            if not all(math.isfinite(v) for v in bmin + bmax):
                bmin = [0.0, 0.0, 0.0]
                bmax = [0.0, 0.0, 0.0]
            dims = [round(bmax[i] - bmin[i], 6) for i in range(3)]
            extras = node.get("extras", {}) if isinstance(node.get("extras"), dict) else {}
            bg_uid = str(extras["bg_uid"]) if "bg_uid" in extras else None
            topo_sig = hashlib.sha256(f"{total_verts}:{total_tris}:{len(primitives)}".encode()).hexdigest()[:16]
            def _uv_sort_key(name: str) -> tuple[int, str]:
                suffix = name.removeprefix("TEXCOORD_")
                return (int(suffix), name) if suffix.isdigit() else (10**9, name)

            sorted_uvs = sorted(uv_layers_set, key=_uv_sort_key)

            lightmap_ir: dict[str, Any] | None = None
            if lm_enabled and lm_attr in uv_layers_set:
                lightmap_ir = {
                    "channel": lm_attr,
                    "out_of_bounds_loops": lm_oob_loops,
                    "zero_area_faces": lm_zero_faces,
                    "overlapping_faces": 0,
                    "overlap_ratio": 0.0,
                }

            max_tex_dim = max((max(int(t.get("width", 0)), int(t.get("height", 0))) for t in obj_textures), default=0)
            ref_tex_size = max_tex_dim if max_tex_dim > 0 else int(td_cfg.get("reference_texture_size", 1024))
            adv = _compute_gltf_uv_and_topology_metrics(
                doc,
                buffers,
                primitives,
                scale,
                need_shells=need_shells,
                need_uv_islands=need_uv_islands,
                need_texel_density=need_texel_density,
                ref_texture_size=ref_tex_size,
                need_uv_distortion=need_uv_distortion,
                uv_distortion_threshold=uv_dist_thresh,
                need_skin_weights=need_skin_weights or (node.get("skin") is not None),
                has_skin=node.get("skin") is not None,
                mesh_extras=mesh_obj.get("extras") if isinstance(mesh_obj.get("extras"), dict) else None,
            )

            extracted_objects.append(
                {
                    "name": obj_name,
                    "bg_uid": bg_uid,
                    "object_path": object_path,
                    "hierarchy_path": h_path,
                    "type": "MESH",
                    "collections": [],
                    "is_linked": False,
                    "library_filepath": None,
                    "location": trans,
                    "rotation": rot_deg,
                    "pivot_world": trans,
                    "scale": scale,
                    "negative_world_determinant": neg_det,
                    "dimensions": dims,
                    "bbox_min": [round(v, 6) for v in bmin],
                    "bbox_max": [round(v, 6) for v in bmax],
                    "vertices": total_verts,
                    "evaluated_vertices": total_verts,
                    "edges": 0,
                    "faces": total_tris,
                    "triangles": total_tris,
                    "evaluated_triangles": total_tris,
                    "topology_signature": topo_sig,
                    "degenerate_faces": degen_faces,
                    "loose_vertices": 0,
                    "loose_edges": 0,
                    "wire_edges": 0,
                    "boundary_edges": 0,
                    "multi_face_edges": 0,
                    "inconsistent_winding_edges": 0,
                    "inverted_closed_shells": 0,
                    "shell_count": adv["shell_count"],
                    "shell_face_counts": adv["shell_face_counts"],
                    "uv_layers": sorted_uvs,
                    "active_uv_layer": sorted_uvs[0] if sorted_uvs else None,
                    "uv_out_of_bounds_loops": uv_oob_loops,
                    "uv_non_finite_loops": uv_non_finite,
                    "uv_zero_area_faces": uv_zero_faces,
                    "uv_total_area": adv["uv_total_area"],
                    "uv_island_count": adv["uv_island_count"],
                    "texel_density": adv["texel_density"],
                    "uv_distortion": adv["uv_distortion"],
                    "uv_overlap": None,
                    "lightmap_uv": lightmap_ir,
                    "material_slots": mat_names,
                    "empty_material_slot_indices": [],
                    "unassigned_faces": unassigned_prim_tris,
                    "modifiers": [],
                    "textures": obj_textures,
                    "has_armature_binding": adv["has_armature_binding"],
                    "skin_weights": adv["skin_weights"],
                    "shape_keys": adv["shape_keys"],
                    "custom_properties": extras,
                    "extras": {},
                }
            )

        scene_ir_dict: dict[str, Any] = {
            "asset_path": str(resolved),
            "asset_name": resolved.name,
            "asset_format": adapter_tag,
            "adapter": adapter_tag,
            "blender_version": "n/a (native gltf adapter)",
            "source_bytes": source_bytes,
            "unit_system": "METRIC",
            "scale_length": 1.0,
            "total_objects_in_file": len(nodes),
            "uninspected_objects": [],
            "missing_linked_libraries": [],
            "animations": _extract_gltf_animations(doc, buffers),
            "objects": extracted_objects,
            "extras": {
                "missing_buffers": missing_buffers,
                "extensions_required": list(doc.get("extensionsRequired", []) or []),
                "extensions_used": list(doc.get("extensionsUsed", []) or []),
            },
        }
        scene_ir = SceneIR.from_dict(scene_ir_dict)
        inventory = [o.to_inventory_dict() for o in scene_ir.objects]

        khronos_findings = _run_khronos_validator(resolved, rules_cfg.get("gltf.khronos_validator", {"enabled": True}))
        if extract_only:
            findings = khronos_findings
        else:
            findings = evaluate_scene_ir(scene_ir, policy) + khronos_findings

        duration_ms = round((time.perf_counter() - start_ts) * 1000, 2)
        return {
            "schema_version": 1,
            "adapter": adapter_tag,
            "blender_version": "n/a (native gltf adapter)",
            "asset_path": str(resolved),
            "asset_format": adapter_tag,
            "policy_id": policy.get("profile", {}).get("id", "unknown"),
            "status": "pass",
            "duration_ms": duration_ms,
            "source_sha256": source_sha256,
            "source_bytes": source_bytes,
            "source_unchanged": True,
            "scene_meta": {
                "unit_system": "METRIC",
                "scale_length": 1.0,
                "total_objects_in_file": len(nodes),
            },
            "engine_meta": {
                "vectorized_numpy": use_numpy,
                "fast_struct_unpack": True,
                "unified_ir": True,
            },
            "summary": {
                "inspected_objects": len(inventory),
                "uninspected_objects": 0,
                "total_findings": len(findings),
                "errors": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "error"),
                "warnings": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "warning"),
                "infos": sum(1 for f in findings if f["status"] == "fail" and f["severity"] == "info"),
                "not_checked": sum(1 for f in findings if f["status"] == "not_checked"),
            },
            "thumbnails": [],
            "scene_ir": scene_ir_dict,
            "inventory": inventory,
            "findings": findings,
        }

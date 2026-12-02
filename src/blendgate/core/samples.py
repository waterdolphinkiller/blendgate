"""Built-in realistic sample 3D assets for zero-friction onboarding & live demos.

Generates tiny, self-contained, spec-compliant `.glb`, `.spz`, and `.blend` demo assets
carrying realistic studio defects so new users can test BlendGate's quality gate, SVG
badges, and R2 Safe Repair workflow in seconds without hunting for test files.
"""

from __future__ import annotations

import gzip
import json
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from blendgate.core.runner import _isolated_blender_env
from blendgate.discovery import discover_blender

SUPPORTED_DEMO_KINDS = ("glb", "splat", "blend")


def build_broken_prop_glb() -> bytes:
    """Build a valid binary glTF 2.0 (.glb) carrying realistic outsourced prop defects.

    Embedded defects under `unreal-static-prop`:
    - `naming.object_regex`: node named `Cube.001` instead of `SM_*`
    - `transform.negative_scale` + `transform.unapplied_scale`: scale `[-1.0, 1.0, 1.0]`
    - `transform.unapplied_rotation`: non-identity quaternion rotation
    - `uv.missing_uv`: mesh omits `TEXCOORD_0`
    - `material.naming_regex`: material named `Material.001` instead of `M_*`/`MI_*`
    - `geometry.degenerate_faces`: includes a zero-area degenerate triangle
    """
    # 8 unit-cube corners + 3 coincident vertices for 1 degenerate triangle
    verts: list[tuple[float, float, float]] = [
        (-0.5, -0.5, -0.5),
        (0.5, -0.5, -0.5),
        (0.5, 0.5, -0.5),
        (-0.5, 0.5, -0.5),
        (-0.5, -0.5, 0.5),
        (0.5, -0.5, 0.5),
        (0.5, 0.5, 0.5),
        (-0.5, 0.5, 0.5),
        (0.0, 0.0, 0.0),
        (0.0, 0.0, 0.0),
        (0.0, 0.0, 0.0),
    ]
    indices: list[int] = [
        0, 2, 1, 0, 3, 2,  # bottom
        4, 5, 6, 4, 6, 7,  # top
        0, 1, 5, 0, 5, 4,  # front
        2, 3, 7, 2, 7, 6,  # back
        0, 4, 7, 0, 7, 3,  # left
        1, 2, 6, 1, 6, 5,  # right
        8, 9, 10,          # zero-area degenerate triangle
    ]

    pos_bytes = b"".join(struct.pack("<3f", *v) for v in verts)
    idx_bytes = b"".join(struct.pack("<H", i) for i in indices)
    if len(idx_bytes) % 4:
        idx_bytes += b"\x00" * (4 - (len(idx_bytes) % 4))
    bin_payload = pos_bytes + idx_bytes

    doc: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "BlendGate Built-In Demo"},
        "buffers": [{"byteLength": len(bin_payload)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(indices) * 2, "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(verts),
                "type": "VEC3",
                "min": [-0.5, -0.5, -0.5],
                "max": [0.5, 0.5, 0.5],
            },
            {
                "bufferView": 1,
                "componentType": 5123,
                "count": len(indices),
                "type": "SCALAR",
            },
        ],
        "materials": [
            {
                "name": "Material.001",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.42, 0.46, 0.52, 1.0],
                    "metallicFactor": 0.2,
                    "roughnessFactor": 0.65,
                },
            }
        ],
        "meshes": [
            {
                "name": "Cube.001",
                "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}],
            }
        ],
        "nodes": [
            {
                "name": "Cube.001",
                "mesh": 0,
                "scale": [-1.0, 1.0, 1.0],
                "rotation": [0.0, 0.382683, 0.0, 0.92388],
            }
        ],
        "scenes": [{"nodes": [0]}],
        "scene": 0,
    }

    jb = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    while len(jb) % 4:
        jb += b" "
    bb = bin_payload
    while len(bb) % 4:
        bb += b"\x00"
    total_len = 12 + 8 + len(jb) + 8 + len(bb)
    return (
        struct.pack("<4sII", b"glTF", 2, total_len)
        + struct.pack("<II", len(jb), 0x4E4F534A)
        + jb
        + struct.pack("<II", len(bb), 0x004E4942)
        + bb
    )


def _encode_signed_24(val: int) -> bytes:
    v = val & 0xFFFFFF
    return bytes((v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF))


def build_broken_splat_spz() -> bytes:
    """Build a spec-compliant Niantic SPZ v2 (.spz) 3DGS sample with realistic capture defects.

    Embedded defects under `gaussian-splat-3dgs`:
    - `splat.sh_degree_budget`: SH degree 3 exceeds real-time WebGPU budget
    - `splat.scale_anomalies`: oversized floater splats (~7.4m scale)
    - `splat.opacity_bloat`: high ratio of near-invisible low-opacity splats
    """
    n = 48
    sh_degree = 3
    frac_bits = 12
    scale_mult = float(1 << frac_bits)

    header = struct.pack("<IIIBBBB", 0x5053474E, 2, n, sh_degree, frac_bits, 0, 0)
    pos_buf = bytearray()
    alpha_buf = bytearray()
    color_buf = bytearray()
    scale_buf = bytearray()
    rot_buf = bytearray()

    for i in range(n):
        x = (i % 8) * 0.12
        y = (i // 8) * 0.12
        z = 0.05 * (i % 3)
        pos_buf.extend(_encode_signed_24(int(round(x * scale_mult))))
        pos_buf.extend(_encode_signed_24(int(round(y * scale_mult))))
        pos_buf.extend(_encode_signed_24(int(round(z * scale_mult))))
        # Make 65% near-invisible alpha bloat and 40% oversized floater splats
        alpha_buf.append(1 if i < 32 else 230)
        color_buf.extend(bytes((128, 128, 128)))
        s_u8 = 192 if i < 20 else 112
        scale_buf.extend(bytes((s_u8, 112, 112)))
        rot_buf.extend(bytes((128, 128, 128)))

    sh_buf = bytes(n * 45)  # Spec-compliant SH degree 3 payload (45 bytes/splat)
    raw = header + bytes(pos_buf) + bytes(alpha_buf) + bytes(color_buf) + bytes(scale_buf) + bytes(rot_buf) + sh_buf
    return gzip.compress(raw)


_BUILD_DEMO_BLEND_SCRIPT = r"""
import bpy
import bmesh
import math
import sys

out_path = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)

# Clean metric Unreal-friendly scene settings
scene = bpy.context.scene
scene.unit_settings.system = 'METRIC'
scene.unit_settings.scale_length = 1.0

# Put demo asset inside EXPORT collection so unreal-static-prop AND generic-static-prop inspect it out-of-the-box
export_col = bpy.data.collections.new("EXPORT")
scene.collection.children.link(export_col)

# Create a real prop mesh with an intentional N-gon cap + clean UVs + inverted normals
mesh = bpy.data.meshes.new("SM_VendorLanternMesh")
obj = bpy.data.objects.new("SM_VendorLantern", mesh)
export_col.objects.link(obj)
bpy.context.view_layer.objects.active = obj
obj.select_set(True)

bm = bmesh.new()
bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=6, radius1=0.35, radius2=0.25, depth=0.8)
# Flip normals intentionally so R2 recalculate_normals triggers and fixes cleanly
bmesh.ops.reverse_faces(bm, faces=list(bm.faces))
bm.to_mesh(mesh)
bm.free()

# Create valid UV layer with clean positive-area polygons (zero degenerate UV faces)
uv_layer = mesh.uv_layers.new(name="UVMap")
for poly in mesh.polygons:
    n_loops = max(3, len(poly.loop_indices))
    cx = 0.25 + 0.5 * (poly.index % 2)
    cy = 0.25 + 0.5 * ((poly.index // 2) % 2)
    for k, li in enumerate(poly.loop_indices):
        angle = (k / n_loops) * math.tau
        uv_layer.data[li].uv = (cx + 0.18 * math.cos(angle), cy + 0.18 * math.sin(angle))

# Assign valid material slot + 1 trailing empty material slot (R2 remove_empty_material_slots)
mat = bpy.data.materials.new(name="M_VendorLantern")
mat.use_nodes = True
obj.data.materials.append(mat)
obj.data.materials.append(None)

# Unapplied positive scale + rotation (R2 apply_scale + apply_rotation)
obj.scale = (2.25, 2.25, 2.25)
obj.rotation_euler = (0.0, 0.0, 0.785398)

bpy.ops.wm.save_as_mainfile(filepath=out_path)
"""


def build_broken_prop_blend(out_path: Path, *, blender_bin: Path | None = None) -> Path:
    """Create a real `.blend` sample with R2 auto-repairable defects using local Blender."""
    resolved_blender = discover_blender(blender_bin)
    if resolved_blender is None:
        raise RuntimeError(
            "Local Blender 4.2+ / 5.x installation is required to generate the `.blend` Safe Repair demo. "
            "Try the zero-Blender `.glb` or `.spz` demo instead."
        )

    out_path = out_path.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="blendgate_demo_") as td:
        td_path = Path(td)
        script_file = td_path / "make_demo.py"
        script_file.write_text(_BUILD_DEMO_BLEND_SCRIPT, encoding="utf-8")
        env = _isolated_blender_env(td_path)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [
                str(resolved_blender),
                "--background",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "--python",
                str(script_file),
                "--",
                str(out_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=60,
            check=False,
            creationflags=creationflags,
        )
        if proc.returncode != 0 or not out_path.is_file():
            tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-600:]
            raise RuntimeError(f"Failed to generate demo .blend via Blender (exit {proc.returncode}): {tail}")

    return out_path


def materialize_demo_asset(
    kind: str,
    dest_dir: Path,
    *,
    blender_bin: Path | None = None,
) -> dict[str, Any]:
    """Write a requested built-in demo asset into `dest_dir` and return metadata."""
    norm = (kind or "glb").strip().lower()
    if norm not in SUPPORTED_DEMO_KINDS:
        raise ValueError(f"Unsupported demo asset kind '{kind}'. Choose from: {', '.join(SUPPORTED_DEMO_KINDS)}")

    dest_dir.mkdir(parents=True, exist_ok=True)
    if norm == "glb":
        filename = "SM_VendorCrate_Broken.glb"
        target = dest_dir / filename
        target.write_bytes(build_broken_prop_glb())
        return {
            "kind": "glb",
            "filename": filename,
            "path": target,
            "recommended_profile": "unreal-static-prop",
            "description": "Outsourced .glb prop with negative scale, unapplied rotation, missing UVs, degenerate triangle, and bad naming.",
        }
    if norm == "splat":
        filename = "DemoCapture_Broken.spz"
        target = dest_dir / filename
        target.write_bytes(build_broken_splat_spz())
        return {
            "kind": "splat",
            "filename": filename,
            "path": target,
            "recommended_profile": "gaussian-splat-3dgs",
            "description": "Niantic SPZ v2 3D Gaussian Splatting capture with SH degree 3, oversized floaters, and low-opacity bloat.",
        }

    filename = "SM_VendorLantern_Broken.blend"
    target = dest_dir / filename
    build_broken_prop_blend(target, blender_bin=blender_bin)
    return {
        "kind": "blend",
        "filename": filename,
        "path": target,
        "recommended_profile": "unreal-static-prop",
        "description": "Blender .blend prop with R2 auto-repairable unapplied scale/rotation, inverted normals, n-gon caps, and an empty material slot.",
    }

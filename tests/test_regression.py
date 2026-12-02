"""Tests for Module B — 3-tier stable object matching and regression diff engine."""

from __future__ import annotations

from blendgate.exit_codes import ExitCode
from blendgate.regression import build_baseline_from_scan, compare_snapshots, match_objects


def _make_obj(
    name: str,
    *,
    bg_uid: str | None = None,
    tris: int = 1000,
    verts: int = 600,
    pivot: list[float] | None = None,
    dims: list[float] | None = None,
    bbox_min: list[float] | None = None,
    bbox_max: list[float] | None = None,
    uv_layers: list[str] | None = None,
    uv_oob: int = 0,
    tex_dim: int = 1024,
    tex_cs: str = "Non-Color",
    topo_sig: str = "sig_default",
) -> dict:
    return {
        "name": name,
        "bg_uid": bg_uid,
        "object_path": f"EXPORT/{name}",
        "hierarchy_path": name,
        "type": "MESH",
        "collections": ["EXPORT"],
        "vertices": verts,
        "edges": verts * 2,
        "faces": tris // 2,
        "triangles": tris,
        "topology_signature": topo_sig,
        "uv_layers": ["UVMap"] if uv_layers is None else uv_layers,
        "uv_out_of_bounds_loops": uv_oob,
        "dimensions": dims or [2.0, 2.0, 2.0],
        "bbox_min": bbox_min or [-1.0, -1.0, -1.0],
        "bbox_max": bbox_max or [1.0, 1.0, 1.0],
        "location": pivot or [0.0, 0.0, 0.0],
        "pivot_world": pivot or [0.0, 0.0, 0.0],
        "scale": [1.0, 1.0, 1.0],
        "material_slots": ["M_Prop"],
        "textures": [
            {
                "name": "T_Prop_N.png",
                "filepath": "//T_Prop_N.png",
                "width": tex_dim,
                "height": tex_dim,
                "colorspace": tex_cs,
                "packed": False,
                "exists": True,
            }
        ],
    }


def test_three_tier_matching_uid_topology_and_heuristic():
    base = [
        _make_obj("SM_A", bg_uid="uid-1", topo_sig="sig-a"),
        _make_obj("SM_B", topo_sig="sig-b", bbox_min=[10, 0, 0], bbox_max=[12, 2, 2]),
        _make_obj("SM_C", topo_sig="sig-c", tris=500, bbox_min=[30, 0, 0], bbox_max=[32, 2, 2]),
    ]
    cand = [
        _make_obj("SM_A_Renamed", bg_uid="uid-1", topo_sig="sig-a-changed"),
        _make_obj("SM_B_Renamed", topo_sig="sig-b", bbox_min=[10, 0, 0], bbox_max=[12, 2, 2]),
        _make_obj("SM_C_Renamed_Modified", topo_sig="sig-c-new", tris=540, bbox_min=[30.1, 0, 0], bbox_max=[32.1, 2, 2]),
    ]

    matches, added, removed = match_objects(base, cand)
    assert len(matches) == 3
    assert added == []
    assert removed == []

    by_base = {m.baseline["name"]: m for m in matches}
    assert by_base["SM_A"].match_method == "bg_uid"
    assert by_base["SM_A"].confidence == 1.0
    assert by_base["SM_B"].match_method == "topology_signature"
    assert by_base["SM_C"].match_method == "heuristic_match"
    assert 0.45 <= by_base["SM_C"].confidence < 0.90


def test_benign_file_hash_change_never_fails_regression():
    scan_v1 = {
        "asset_path": "Prop_v1.blend",
        "source_sha256": "aaa111",
        "source_bytes": 1000,
        "policy_id": "unreal-static-prop",
        "policy_hash": "p1",
        "status": "pass",
        "inventory": [_make_obj("SM_Crate", bg_uid="u1", tris=1200)],
    }
    baseline = build_baseline_from_scan(scan_v1)

    scan_v2 = {
        "asset_path": "Prop_v2.blend",
        "source_sha256": "bbb222",  # Different hash!
        "source_bytes": 1024,
        "status": "pass",
        "inventory": [_make_obj("SM_Crate", bg_uid="u1", tris=1200)],
    }
    diff = compare_snapshots(baseline, scan_v2)
    assert diff["file_hash_changed"] is True
    assert diff["status"] == "pass"
    assert diff["exit_code"] == int(ExitCode.PASS)
    assert diff["regressions"] == []


def test_regression_catches_tris_pivot_tex_colorspace_uv_and_collision_loss():
    scan_v1 = {
        "asset_path": "Crate_v1.blend",
        "source_sha256": "111",
        "source_bytes": 1000,
        "policy_id": "unreal-static-prop",
        "policy_hash": "p1",
        "status": "pass",
        "inventory": [
            _make_obj("SM_Crate", bg_uid="u1", tris=8420, verts=5000, pivot=[0, 0, 0], tex_dim=2048, tex_cs="Non-Color"),
            _make_obj("UCX_Crate", bg_uid="u2", tris=24, verts=16),
        ],
    }
    baseline = build_baseline_from_scan(scan_v1)

    scan_v2 = {
        "asset_path": "Crate_v2.blend",
        "source_sha256": "222",
        "source_bytes": 2000,
        "status": "pass",
        "inventory": [
            _make_obj(
                "SM_Crate",
                bg_uid="u1",
                tris=13090,  # +55.5%
                verts=8000,  # +60%
                pivot=[0.3, 0.0, 0.0],  # 0.3m shift
                uv_layers=[],  # UV lost
                uv_oob=12,
                tex_dim=4096,  # 2K -> 4K upsize
                tex_cs="sRGB",  # Non-Color -> sRGB
            )
            # UCX_Crate removed!
        ],
    }
    diff = compare_snapshots(baseline, scan_v2)
    assert diff["status"] == "regression_fail"
    assert diff["exit_code"] == int(ExitCode.REGRESSION_FAIL)
    dims = {r["dimension"] for r in diff["regressions"]}
    assert "triangle_growth" in dims
    assert "vertex_growth" in dims
    assert "pivot_shift" in dims
    assert "uv_layer_loss" in dims
    assert "uv_out_of_bounds_regression" in dims
    assert "texture_resolution_upsize" in dims
    assert "texture_colorspace_change" in dims
    assert "lod_or_collision_loss" in dims


def test_blender_double_slash_relative_texture_paths_correlate_across_resolution_suffix():
    v1_obj = _make_obj("SM_Crate", bg_uid="u1")
    v1_obj["textures"] = [
        {"name": "T_Crate_BC.png", "filepath": "//textures\\T_Crate_BC.png", "width": 1024, "height": 1024, "colorspace": "sRGB"},
        {"name": "T_Crate_N.png", "filepath": "//textures\\T_Crate_N.png", "width": 1024, "height": 1024, "colorspace": "Non-Color"},
    ]
    v2_obj = _make_obj("SM_Crate", bg_uid="u1")
    v2_obj["textures"] = [
        {"name": "T_Crate_4K_BC.png", "filepath": "//textures\\T_Crate_4K_BC.png", "width": 4096, "height": 4096, "colorspace": "sRGB"},
        {"name": "T_Crate_N.png", "filepath": "//textures\\T_Crate_N.png", "width": 1024, "height": 1024, "colorspace": "Non-Color"},
    ]
    baseline = build_baseline_from_scan({"asset_path": "v1.blend", "source_sha256": "a", "source_bytes": 1, "policy_id": "p", "policy_hash": "h", "status": "pass", "inventory": [v1_obj]})
    diff = compare_snapshots(baseline, {"asset_path": "v2.blend", "source_sha256": "b", "source_bytes": 2, "status": "pass", "inventory": [v2_obj]})
    assert diff["status"] == "regression_fail"
    assert any(r["dimension"] == "texture_resolution_upsize" for r in diff["regressions"])

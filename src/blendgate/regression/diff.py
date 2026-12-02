"""Structured regression diff engine comparing candidate assets (v2) against approved baselines (v1)."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from blendgate.core.scanner import scan_asset
from blendgate.exit_codes import ExitCode
from blendgate.policy import ResolvedPolicy, compute_policy_hash, load_policy
from blendgate.regression.baseline import load_baseline
from blendgate.regression.matcher import match_objects

_DEFAULT_REGRESSION_THRESHOLDS: dict[str, Any] = {
    "max_triangle_growth_pct": 15.0,
    "max_vertex_growth_pct": 20.0,
    "max_pivot_shift": 0.05,
    "max_bbox_delta_pct": 10.0,
    "fail_on_texture_upsize": True,
    "fail_on_colorspace_change": True,
    "fail_on_uv_layer_loss": True,
    "fail_on_new_uv_oob": True,
    "fail_on_removed_objects": True,
    "fail_on_lod_or_collision_loss": True,
    "fail_on_material_slot_change": False,
}

_LOD_OR_COLLISION_RE = re.compile(r"(^(UCX|UBX|USP|UCP)_|[_\-\.]LOD\d+($|[_\-\.])|_Collider$|-col(only)?$)", re.IGNORECASE)


def _pct_delta(base_val: float, cand_val: float) -> float:
    if base_val == 0:
        return 0.0 if cand_val == 0 else 100.0
    return round(((cand_val - base_val) / base_val) * 100.0, 2)


def _vec_dist(a: list[float], b: list[float]) -> float:
    if len(a) != 3 or len(b) != 3:
        return 0.0
    return round(math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b, strict=False))), 6)


def _normalize_tex_key(tex: dict[str, Any]) -> str:
    fp = str(tex.get("filepath") or "").replace("\\", "/")
    if fp.startswith("//"):
        fp = fp[2:]
    name = PurePosixPath(fp).stem if fp else PurePosixPath(str(tex.get("name", ""))).stem
    # Strip common resolution tokens like _2K / _4K (whether trailing or before role suffix like _4K_BC)
    stripped = re.sub(r"[_\-](512|1K|2K|4K|8K|1024|2048|4096)(?=[_\-]|$)", "", name, flags=re.IGNORECASE)
    return stripped.lower() or name.lower()


def compare_snapshots(
    baseline: dict[str, Any],
    candidate_scan: dict[str, Any],
    *,
    policy: dict[str, Any] | None = None,
    explicit_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Compare an approved baseline dict against a candidate scan result dict."""
    if candidate_scan.get("status") == "error":
        return {
            "schema_version": 1,
            "compared_at": datetime.now(timezone.utc).isoformat(),
            "status": "error",
            "exit_code": int(ExitCode.BLENDER_ERROR),
            "baseline_asset": baseline.get("asset_path", ""),
            "candidate_asset": candidate_scan.get("asset_path", ""),
            "error": candidate_scan.get("error", "Candidate scan failed."),
            "summary": {},
            "matched_objects": [],
            "added_objects": [],
            "removed_objects": [],
            "object_diffs": [],
            "regressions": [],
        }

    effective_policy = policy or baseline.get("resolved_policy") or {}
    reg_cfg = {**_DEFAULT_REGRESSION_THRESHOLDS, **(effective_policy.get("regression") or {})}

    base_objects = list(baseline.get("objects", []) or [])
    cand_objects = list(candidate_scan.get("inventory", []) or [])

    matches, added, removed = match_objects(base_objects, cand_objects, explicit_map=explicit_map)

    regressions: list[dict[str, Any]] = []
    object_diffs: list[dict[str, Any]] = []
    matched_records: list[dict[str, Any]] = []

    def _add_regression(
        *,
        object_name: str,
        dimension: str,
        summary: str,
        baseline_val: Any,
        candidate_val: Any,
        severity: str = "error",
    ) -> None:
        regressions.append(
            {
                "object_name": object_name,
                "dimension": dimension,
                "severity": severity,
                "summary": summary,
                "baseline": baseline_val,
                "candidate": candidate_val,
            }
        )

    # Check removed objects & lost LOD/collision proxies
    for rem in removed:
        rem_name = str(rem.get("name", ""))
        is_proxy_or_lod = bool(_LOD_OR_COLLISION_RE.search(rem_name))
        if is_proxy_or_lod and reg_cfg["fail_on_lod_or_collision_loss"]:
            _add_regression(
                object_name=rem_name,
                dimension="lod_or_collision_loss",
                summary=f"Approved LOD or collision proxy '{rem_name}' was removed in candidate.",
                baseline_val=rem_name,
                candidate_val=None,
            )
        elif reg_cfg["fail_on_removed_objects"]:
            _add_regression(
                object_name=rem_name,
                dimension="object_removed",
                summary=f"Approved object '{rem_name}' is missing in candidate asset.",
                baseline_val=rem_name,
                candidate_val=None,
            )

    # Evaluate every matched object pair
    for m in matches:
        b = m.baseline
        c = m.candidate
        b_name = str(b.get("name", ""))
        c_name = str(c.get("name", ""))

        matched_records.append(
            {
                "baseline_name": b_name,
                "candidate_name": c_name,
                "match_method": m.match_method,
                "confidence": m.confidence,
                "renamed": b_name != c_name,
            }
        )

        # 1. Triangles & vertices growth (uses evaluated modifier count when higher than base mesh)
        b_tris = max(int(b.get("triangles", 0)), int(b.get("evaluated_triangles", 0)))
        c_tris = max(int(c.get("triangles", 0)), int(c.get("evaluated_triangles", 0)))
        tri_delta = c_tris - b_tris
        tri_pct = _pct_delta(b_tris, c_tris)

        b_verts = max(int(b.get("vertices", 0)), int(b.get("evaluated_vertices", 0)))
        c_verts = max(int(c.get("vertices", 0)), int(c.get("evaluated_vertices", 0)))
        vert_delta = c_verts - b_verts
        vert_pct = _pct_delta(b_verts, c_verts)

        if tri_delta > 0 and tri_pct > float(reg_cfg["max_triangle_growth_pct"]):
            _add_regression(
                object_name=c_name,
                dimension="triangle_growth",
                summary=f"Triangle count increased from {b_tris:,} to {c_tris:,} ({tri_pct:+.1f}%, limit +{reg_cfg['max_triangle_growth_pct']}%).",
                baseline_val=b_tris,
                candidate_val=c_tris,
            )

        if vert_delta > 0 and vert_pct > float(reg_cfg["max_vertex_growth_pct"]):
            _add_regression(
                object_name=c_name,
                dimension="vertex_growth",
                summary=f"Vertex count increased from {b_verts:,} to {c_verts:,} ({vert_pct:+.1f}%, limit +{reg_cfg['max_vertex_growth_pct']}%).",
                baseline_val=b_verts,
                candidate_val=c_verts,
            )

        # 2. Pivot / origin shift and Bounding Box delta
        b_piv = list(b.get("pivot_world") or b.get("location") or [0.0, 0.0, 0.0])
        c_piv = list(c.get("pivot_world") or c.get("location") or [0.0, 0.0, 0.0])
        pivot_shift = _vec_dist(b_piv, c_piv)
        if pivot_shift > float(reg_cfg["max_pivot_shift"]):
            _add_regression(
                object_name=c_name,
                dimension="pivot_shift",
                summary=f"Object origin/pivot shifted by {pivot_shift:.4f}m (limit {reg_cfg['max_pivot_shift']}m).",
                baseline_val=b_piv,
                candidate_val=c_piv,
            )

        b_dims = list(b.get("dimensions") or [0.0, 0.0, 0.0])
        c_dims = list(c.get("dimensions") or [0.0, 0.0, 0.0])
        dim_pcts = [abs(_pct_delta(float(x), float(y))) for x, y in zip(b_dims, c_dims, strict=False)]
        max_dim_delta_pct = round(max(dim_pcts) if dim_pcts else 0.0, 2)
        if max_dim_delta_pct > float(reg_cfg["max_bbox_delta_pct"]):
            _add_regression(
                object_name=c_name,
                dimension="bbox_size_change",
                summary=f"Bounding box dimensions changed by up to {max_dim_delta_pct:.1f}% (limit {reg_cfg['max_bbox_delta_pct']}%).",
                baseline_val=b_dims,
                candidate_val=c_dims,
            )

        # 3. UV layers lost & new UV out-of-bounds
        b_uvs = list(b.get("uv_layers") or [])
        c_uvs = list(c.get("uv_layers") or [])
        uvs_removed = [u for u in b_uvs if u not in c_uvs]
        uvs_added = [u for u in c_uvs if u not in b_uvs]
        if uvs_removed and reg_cfg["fail_on_uv_layer_loss"]:
            _add_regression(
                object_name=c_name,
                dimension="uv_layer_loss",
                summary=f"UV layer(s) lost in candidate: {uvs_removed}.",
                baseline_val=b_uvs,
                candidate_val=c_uvs,
            )

        b_oob = int(b.get("uv_out_of_bounds_loops", 0))
        c_oob = int(c.get("uv_out_of_bounds_loops", 0))
        if c_oob > b_oob and reg_cfg["fail_on_new_uv_oob"]:
            _add_regression(
                object_name=c_name,
                dimension="uv_out_of_bounds_regression",
                summary=f"Out-of-bounds UV loops increased from {b_oob} to {c_oob}.",
                baseline_val=b_oob,
                candidate_val=c_oob,
            )

        # 4. Material slot changes
        b_mats = list(b.get("material_slots") or [])
        c_mats = list(c.get("material_slots") or [])
        mat_count_delta = len(c_mats) - len(b_mats)
        if mat_count_delta != 0 and reg_cfg["fail_on_material_slot_change"]:
            _add_regression(
                object_name=c_name,
                dimension="material_slot_change",
                summary=f"Material slot count changed from {len(b_mats)} to {len(c_mats)}.",
                baseline_val=b_mats,
                candidate_val=c_mats,
            )

        # 5. Texture resolution jumps & color space changes
        b_tex_map = {_normalize_tex_key(t): t for t in (b.get("textures") or [])}
        c_tex_map = {_normalize_tex_key(t): t for t in (c.get("textures") or [])}
        texture_changes: list[dict[str, Any]] = []

        for t_key, b_tex in b_tex_map.items():
            c_tex = c_tex_map.get(t_key)
            if c_tex is None:
                texture_changes.append({"texture": b_tex.get("name"), "change": "removed"})
                continue
            b_max = max(int(b_tex.get("width", 0)), int(b_tex.get("height", 0)))
            c_max = max(int(c_tex.get("width", 0)), int(c_tex.get("height", 0)))
            if c_max > b_max and b_max > 0:
                texture_changes.append(
                    {
                        "texture": c_tex.get("name"),
                        "change": "resolution_upsize",
                        "baseline": f"{b_tex.get('width')}x{b_tex.get('height')}",
                        "candidate": f"{c_tex.get('width')}x{c_tex.get('height')}",
                    }
                )
                if reg_cfg["fail_on_texture_upsize"]:
                    _add_regression(
                        object_name=c_name,
                        dimension="texture_resolution_upsize",
                        summary=(
                            f"Texture '{c_tex.get('name')}' resolution increased from "
                            f"{b_tex.get('width')}x{b_tex.get('height')} to {c_tex.get('width')}x{c_tex.get('height')}."
                        ),
                        baseline_val=[b_tex.get("width"), b_tex.get("height")],
                        candidate_val=[c_tex.get("width"), c_tex.get("height")],
                    )

            b_cs = str(b_tex.get("colorspace", ""))
            c_cs = str(c_tex.get("colorspace", ""))
            if b_cs and c_cs and b_cs.lower() != c_cs.lower():
                texture_changes.append(
                    {
                        "texture": c_tex.get("name"),
                        "change": "colorspace_change",
                        "baseline": b_cs,
                        "candidate": c_cs,
                    }
                )
                if reg_cfg["fail_on_colorspace_change"]:
                    _add_regression(
                        object_name=c_name,
                        dimension="texture_colorspace_change",
                        summary=f"Texture '{c_tex.get('name')}' color space changed from '{b_cs}' to '{c_cs}'.",
                        baseline_val=b_cs,
                        candidate_val=c_cs,
                    )

        # Also check newly introduced oversized textures compared to baseline max
        base_global_max_tex = max(
            (max(int(t.get("width", 0)), int(t.get("height", 0))) for t in b_tex_map.values()),
            default=0,
        )
        for t_key, c_tex in c_tex_map.items():
            if t_key not in b_tex_map:
                c_max = max(int(c_tex.get("width", 0)), int(c_tex.get("height", 0)))
                texture_changes.append(
                    {
                        "texture": c_tex.get("name"),
                        "change": "added",
                        "candidate": f"{c_tex.get('width')}x{c_tex.get('height')}",
                    }
                )
                if base_global_max_tex > 0 and c_max > base_global_max_tex and reg_cfg["fail_on_texture_upsize"]:
                    _add_regression(
                        object_name=c_name,
                        dimension="texture_resolution_upsize",
                        summary=(
                            f"New texture '{c_tex.get('name')}' ({c_tex.get('width')}x{c_tex.get('height')}) "
                            f"exceeds baseline max texture dimension ({base_global_max_tex}px)."
                        ),
                        baseline_val=base_global_max_tex,
                        candidate_val=[c_tex.get("width"), c_tex.get("height")],
                    )

        object_diffs.append(
            {
                "baseline_name": b_name,
                "candidate_name": c_name,
                "match_method": m.match_method,
                "confidence": m.confidence,
                "triangles": {"baseline": b_tris, "candidate": c_tris, "delta": tri_delta, "delta_pct": tri_pct},
                "vertices": {"baseline": b_verts, "candidate": c_verts, "delta": vert_delta, "delta_pct": vert_pct},
                "pivot_shift": pivot_shift,
                "bbox_delta_pct": max_dim_delta_pct,
                "uv_layers_removed": uvs_removed,
                "uv_layers_added": uvs_added,
                "uv_oob_delta": c_oob - b_oob,
                "material_slot_delta": mat_count_delta,
                "texture_changes": texture_changes,
            }
        )

    base_total_tris = sum(max(int(o.get("triangles", 0)), int(o.get("evaluated_triangles", 0))) for o in base_objects)
    cand_total_tris = sum(max(int(o.get("triangles", 0)), int(o.get("evaluated_triangles", 0))) for o in cand_objects)
    base_sha = str(baseline.get("source_sha256", ""))
    cand_sha = str(candidate_scan.get("source_sha256", ""))

    has_regression = len(regressions) > 0
    status = "regression_fail" if has_regression else "pass"
    exit_code = ExitCode.REGRESSION_FAIL if has_regression else ExitCode.PASS

    return {
        "schema_version": 1,
        "compared_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "exit_code": int(exit_code),
        "baseline_asset": str(baseline.get("asset_path", "")),
        "candidate_asset": str(candidate_scan.get("asset_path", "")),
        "baseline_sha256": base_sha,
        "candidate_sha256": cand_sha,
        "file_hash_changed": bool(base_sha and cand_sha and base_sha != cand_sha),
        "policy_id": str(effective_policy.get("profile", {}).get("id", baseline.get("policy_id", "unknown"))),
        "policy_hash": compute_policy_hash(effective_policy) if effective_policy else str(baseline.get("policy_hash", "")),
        "thresholds": reg_cfg,
        "summary": {
            "matched_objects": len(matches),
            "added_objects": len(added),
            "removed_objects": len(removed),
            "regression_count": len(regressions),
            "baseline_triangles": base_total_tris,
            "candidate_triangles": cand_total_tris,
            "total_triangle_delta": cand_total_tris - base_total_tris,
            "total_triangle_delta_pct": _pct_delta(base_total_tris, cand_total_tris),
        },
        "matched_objects": matched_records,
        "added_objects": [o.get("name") for o in added],
        "removed_objects": [o.get("name") for o in removed],
        "baseline_thumbnails": list(baseline.get("thumbnails", []) or []),
        "candidate_thumbnails": list(candidate_scan.get("thumbnails", []) or []),
        "object_diffs": object_diffs,
        "regressions": regressions,
    }


def compare_against_baseline(
    asset_path: str | Path,
    baseline_path: str | Path,
    *,
    profile: str | Path | ResolvedPolicy | None = None,
    explicit_map_path: str | Path | None = None,
    blender_bin: Path | None = None,
    render_thumbs: bool | None = None,
    timeout_sec: int = 120,
    worker_pool: Any | None = None,
) -> dict[str, Any]:
    """Scan revised asset (v2) and compare against an approved baseline JSON file (v1)."""
    baseline = load_baseline(baseline_path)

    explicit_map: dict[str, str] | None = None
    if explicit_map_path is not None:
        mp = Path(explicit_map_path).expanduser().resolve()
        with mp.open("r", encoding="utf-8") as f:
            raw_map = json.load(f)
        if not isinstance(raw_map, dict):
            raise ValueError(f"Mapping file must be a JSON object mapping baseline names to candidate names: {mp}")
        explicit_map = {str(k): str(v) for k, v in raw_map.items()}

    if profile is not None:
        resolved_policy = profile if isinstance(profile, ResolvedPolicy) else load_policy(profile)
    elif baseline.get("resolved_policy"):
        bp = baseline["resolved_policy"]
        resolved_policy = ResolvedPolicy(
            data=bp,
            policy_id=str(bp.get("profile", {}).get("id", baseline.get("policy_id", "baseline-embedded"))),
            policy_hash=compute_policy_hash(bp),
            source_path=str(baseline_path),
        )
    else:
        resolved_policy = load_policy("generic-static-prop")

    # Auto-render candidate thumbnails when baseline already captured visual reference thumbnails
    should_render = bool(baseline.get("thumbnails")) if render_thumbs is None else bool(render_thumbs)

    cand_scan = scan_asset(
        asset_path,
        resolved_policy,
        blender_bin=blender_bin,
        timeout_sec=timeout_sec,
        render_thumbs=should_render,
        always_thumbs=should_render,
        embed_thumbs_base64=True,
        include_resolved_policy=False,
        worker_pool=worker_pool,
    )
    return compare_snapshots(
        baseline,
        cand_scan,
        policy=resolved_policy.data,
        explicit_map=explicit_map,
    )

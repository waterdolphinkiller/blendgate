"""3-tier stable object matching strategy across asset revisions (v1 vs v2).

Matching priority (BlendGate v3.0 §4.2):
  1. Persistent custom property `bg_uid` (exact, confidence = 1.0)
  2. Explicit user-supplied mapping table (confidence = 1.0)
  3. `hierarchy_path + object_type + topology_signature` / exact path or topology signature
  4. Geometric bounding-box & metric heuristic matching (`heuristic_match`, explicit confidence score)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ObjectMatch:
    baseline: dict[str, Any]
    candidate: dict[str, Any]
    match_method: str  # bg_uid | explicit_map | path_topology | name_type | topology_signature | heuristic_match
    confidence: float


def _bbox_center(obj: dict[str, Any]) -> list[float]:
    bmin = obj.get("bbox_min")
    bmax = obj.get("bbox_max")
    if isinstance(bmin, list) and isinstance(bmax, list) and len(bmin) == 3 and len(bmax) == 3:
        return [(bmin[i] + bmax[i]) * 0.5 for i in range(3)]
    loc = obj.get("pivot_world") or obj.get("location") or [0.0, 0.0, 0.0]
    return [float(v) for v in loc[:3]]


def _bbox_iou(a: dict[str, Any], b: dict[str, Any]) -> float:
    amin, amax = a.get("bbox_min"), a.get("bbox_max")
    bmin, bmax = b.get("bbox_min"), b.get("bbox_max")
    if not (isinstance(amin, list) and isinstance(amax, list) and isinstance(bmin, list) and isinstance(bmax, list)):
        return 0.0
    if len(amin) != 3 or len(amax) != 3 or len(bmin) != 3 or len(bmax) != 3:
        return 0.0

    inter = 1.0
    vol_a = 1.0
    vol_b = 1.0
    for i in range(3):
        lo = max(float(amin[i]), float(bmin[i]))
        hi = min(float(amax[i]), float(bmax[i]))
        inter *= max(0.0, hi - lo)
        vol_a *= max(1e-6, float(amax[i]) - float(amin[i]))
        vol_b *= max(1e-6, float(bmax[i]) - float(bmin[i]))
    union = vol_a + vol_b - inter
    if union <= 0.0:
        return 0.0
    return max(0.0, min(1.0, inter / union))


def _ratio_similarity(v1: float, v2: float) -> float:
    hi = max(abs(v1), abs(v2))
    lo = min(abs(v1), abs(v2))
    if hi <= 1e-6:
        return 1.0
    return max(0.0, min(1.0, lo / hi))


def _heuristic_similarity(base_obj: dict[str, Any], cand_obj: dict[str, Any]) -> float:
    """Score geometric & structural similarity in [0.0, 0.89] for renamed/modified objects."""
    iou = _bbox_iou(base_obj, cand_obj)

    c1, c2 = _bbox_center(base_obj), _bbox_center(cand_obj)
    dist = math.sqrt(sum((a - b) ** 2 for a, b in zip(c1, c2, strict=False)))
    dims1 = base_obj.get("dimensions") or [1.0, 1.0, 1.0]
    dims2 = cand_obj.get("dimensions") or [1.0, 1.0, 1.0]
    diag = max(math.sqrt(sum(float(d) ** 2 for d in dims1)), 1.0)
    center_sim = math.exp(-dist / diag)

    dim_sim = sum(_ratio_similarity(float(a), float(b)) for a, b in zip(dims1, dims2, strict=False)) / 3.0
    tri_sim = _ratio_similarity(float(base_obj.get("triangles", 0)), float(cand_obj.get("triangles", 0)))

    # Weighted blend capped at 0.89 so deterministic tiers always rank higher
    score = 0.35 * iou + 0.30 * center_sim + 0.25 * dim_sim + 0.10 * tri_sim
    return round(min(0.89, max(0.0, score)), 4)


def match_objects(
    baseline_objects: list[dict[str, Any]],
    candidate_objects: list[dict[str, Any]],
    *,
    explicit_map: dict[str, str] | None = None,
    min_heuristic_confidence: float = 0.45,
) -> tuple[list[ObjectMatch], list[dict[str, Any]], list[dict[str, Any]]]:
    """Match v1 baseline objects to v2 candidate objects using 3-tier stable matching.

    Returns (matches, added_candidate_objects, removed_baseline_objects).
    """
    matches: list[ObjectMatch] = []
    unmatched_base = list(range(len(baseline_objects)))
    unmatched_cand = list(range(len(candidate_objects)))

    def _pair(b_idx: int, c_idx: int, method: str, conf: float) -> None:
        matches.append(
            ObjectMatch(
                baseline=baseline_objects[b_idx],
                candidate=candidate_objects[c_idx],
                match_method=method,
                confidence=conf,
            )
        )
        unmatched_base.remove(b_idx)
        unmatched_cand.remove(c_idx)

    # Tier 1: Persistent custom property `bg_uid`
    cand_by_uid: dict[str, int] = {}
    for c_idx in unmatched_cand:
        uid = candidate_objects[c_idx].get("bg_uid")
        if uid:
            cand_by_uid[str(uid)] = c_idx

    for b_idx in list(unmatched_base):
        uid = baseline_objects[b_idx].get("bg_uid")
        if uid and str(uid) in cand_by_uid and cand_by_uid[str(uid)] in unmatched_cand:
            _pair(b_idx, cand_by_uid[str(uid)], "bg_uid", 1.0)

    # Tier 2a: User-supplied explicit rename mapping {baseline_name: candidate_name}
    if explicit_map:
        for b_idx in list(unmatched_base):
            b_name = str(baseline_objects[b_idx].get("name", ""))
            mapped_name = explicit_map.get(b_name)
            if not mapped_name:
                continue
            for c_idx in list(unmatched_cand):
                if str(candidate_objects[c_idx].get("name", "")) == mapped_name:
                    _pair(b_idx, c_idx, "explicit_map", 1.0)
                    break

    # Tier 2b: Exact (hierarchy_path, type, topology_signature)
    for b_idx in list(unmatched_base):
        b = baseline_objects[b_idx]
        b_key = (b.get("hierarchy_path") or b.get("object_path"), b.get("type"), b.get("topology_signature"))
        if not b_key[2]:
            continue
        for c_idx in list(unmatched_cand):
            c = candidate_objects[c_idx]
            c_key = (c.get("hierarchy_path") or c.get("object_path"), c.get("type"), c.get("topology_signature"))
            if b_key == c_key:
                _pair(b_idx, c_idx, "path_topology", 0.98)
                break

    # Tier 2c: Exact (hierarchy_path, type) or (name, type) even if topology changed
    for b_idx in list(unmatched_base):
        b = baseline_objects[b_idx]
        b_hp = b.get("hierarchy_path") or b.get("object_path")
        b_type = b.get("type")
        matched_c = None
        for c_idx in unmatched_cand:
            c = candidate_objects[c_idx]
            if c.get("type") == b_type and (c.get("hierarchy_path") or c.get("object_path")) == b_hp:
                matched_c = c_idx
                break
        if matched_c is None:
            for c_idx in unmatched_cand:
                c = candidate_objects[c_idx]
                if c.get("type") == b_type and c.get("name") == b.get("name"):
                    matched_c = c_idx
                    break
        if matched_c is not None:
            _pair(b_idx, matched_c, "name_type", 0.95)

    # Tier 2d: Renamed object with unique exact (type, topology_signature)
    cand_sig_groups: dict[tuple[Any, Any], list[int]] = {}
    for c_idx in unmatched_cand:
        c = candidate_objects[c_idx]
        sig = c.get("topology_signature")
        if sig:
            cand_sig_groups.setdefault((c.get("type"), sig), []).append(c_idx)

    for b_idx in list(unmatched_base):
        b = baseline_objects[b_idx]
        sig = b.get("topology_signature")
        if not sig:
            continue
        cands = [ci for ci in cand_sig_groups.get((b.get("type"), sig), []) if ci in unmatched_cand]
        if len(cands) == 1:
            _pair(b_idx, cands[0], "topology_signature", 0.90)

    # Tier 3: Geometric bounding-box heuristic matching (greedy highest confidence)
    scored_pairs: list[tuple[float, int, int]] = []
    for b_idx in unmatched_base:
        b = baseline_objects[b_idx]
        for c_idx in unmatched_cand:
            c = candidate_objects[c_idx]
            if b.get("type") != c.get("type"):
                continue
            sim = _heuristic_similarity(b, c)
            if sim >= min_heuristic_confidence:
                scored_pairs.append((sim, b_idx, c_idx))

    scored_pairs.sort(key=lambda item: item[0], reverse=True)
    for sim, b_idx, c_idx in scored_pairs:
        if b_idx in unmatched_base and c_idx in unmatched_cand:
            _pair(b_idx, c_idx, "heuristic_match", sim)

    added = [candidate_objects[i] for i in unmatched_cand]
    removed = [baseline_objects[i] for i in unmatched_base]
    return matches, added, removed

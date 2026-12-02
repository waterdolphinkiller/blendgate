"""Typed Intermediate Representation (AssetIR) for format-agnostic 3D asset inspection.

Pure Python stdlib (zero third-party dependencies) so both Host adapters (.glb/.gltf/.usd)
and isolated Blender workers (.blend/.fbx/.usd) speak the exact same strongly-typed contract.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class TextureIR:
    name: str
    filepath: str = ""
    resolved_path: str = ""
    width: int = 0
    height: int = 0
    colorspace: str = ""
    packed: bool = False
    is_udim: bool = False
    udim_tiles: list[int] = field(default_factory=list)
    missing_tiles: list[int] = field(default_factory=list)
    exists: bool = False
    albedo_stats: dict[str, Any] | None = None

    def to_inventory_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "filepath": self.filepath,
            "width": self.width,
            "height": self.height,
            "colorspace": self.colorspace,
            "packed": self.packed,
            "is_udim": self.is_udim,
            "exists": self.exists,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TextureIR:
        return cls(
            name=str(data.get("name", "")),
            filepath=str(data.get("filepath", "")),
            resolved_path=str(data.get("resolved_path", "")),
            width=int(data.get("width", 0)),
            height=int(data.get("height", 0)),
            colorspace=str(data.get("colorspace", "")),
            packed=bool(data.get("packed", False)),
            is_udim=bool(data.get("is_udim", False)),
            udim_tiles=[int(x) for x in (data.get("udim_tiles") or [])],
            missing_tiles=[int(x) for x in (data.get("missing_tiles") or [])],
            exists=bool(data.get("exists", False)),
            albedo_stats=data.get("albedo_stats"),
        )


@dataclass
class ModifierIR:
    name: str
    type: str
    show_viewport: bool = True
    show_render: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModifierIR:
        return cls(
            name=str(data.get("name", "")),
            type=str(data.get("type", "UNKNOWN")),
            show_viewport=bool(data.get("show_viewport", True)),
            show_render=bool(data.get("show_render", True)),
        )


@dataclass
class ObjectIR:
    """Format-independent structural & metric snapshot for a single scene object."""

    name: str
    object_path: str
    type: str = "MESH"
    bg_uid: str | None = None
    hierarchy_path: str = ""
    collections: list[str] = field(default_factory=list)
    is_linked: bool = False
    library_filepath: str | None = None
    modifiers: list[ModifierIR] = field(default_factory=list)

    # Geometry & evaluated topology metrics
    vertices: int = 0
    evaluated_vertices: int = 0
    edges: int = 0
    faces: int = 0
    triangles: int = 0
    evaluated_triangles: int = 0
    topology_signature: str = ""
    degenerate_faces: int = 0
    ngon_faces: int = 0
    loose_vertices: int = 0
    loose_edges: int = 0
    wire_edges: int = 0
    boundary_edges: int = 0
    multi_face_edges: int = 0
    inconsistent_winding_edges: int = 0
    inverted_closed_shells: int = 0
    shell_count: int = 0
    shell_face_counts: list[int] = field(default_factory=list)
    convexity_max_violation: float | None = None

    # Transform & spatial bounds
    dimensions: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    bbox_min: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    bbox_max: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    location: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    rotation: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    pivot_world: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    scale: list[float] = field(default_factory=lambda: [1.0, 1.0, 1.0])
    negative_world_determinant: bool = False

    # UV metrics
    uv_layers: list[str] = field(default_factory=list)
    active_uv_layer: str | None = None
    uv_out_of_bounds_loops: int = 0
    uv_non_finite_loops: int = 0
    uv_zero_area_faces: int = 0
    uv_total_area: float = 0.0
    uv_island_count: int | None = None
    texel_density: dict[str, Any] | None = None
    uv_distortion: dict[str, Any] | None = None
    uv_overlap: dict[str, Any] | None = None
    lightmap_uv: dict[str, Any] | None = None

    # Materials & textures
    material_slots: list[str | None] = field(default_factory=list)
    empty_material_slot_indices: list[int] = field(default_factory=list)
    unassigned_faces: int = 0
    textures: list[TextureIR] = field(default_factory=list)

    # Skeletal / Skinning & Blendshape metrics
    has_armature_binding: bool = False
    skin_weights: dict[str, Any] | None = None
    shape_keys: list[dict[str, Any]] = field(default_factory=list)

    # Capped offending element indices (face/edge/vert) for Blender N-Panel one-click selection
    defect_elements: dict[str, list[int]] = field(default_factory=dict)

    # Open extension bag for future object domains (ARMATURE bones, ACTION tracks, etc.)
    extras: dict[str, Any] = field(default_factory=dict)

    def to_inventory_dict(self) -> dict[str, Any]:
        """Serialize to canonical `worker-result.schema.json` inventory entry."""
        inv: dict[str, Any] = {
            "name": self.name,
            "bg_uid": self.bg_uid,
            "object_path": self.object_path,
            "hierarchy_path": self.hierarchy_path or self.name,
            "type": self.type,
            "collections": list(self.collections),
            "is_linked": self.is_linked,
            "library_filepath": self.library_filepath,
            "modifiers": [m.to_dict() for m in self.modifiers],
            "vertices": self.vertices,
            "evaluated_vertices": self.evaluated_vertices or self.vertices,
            "edges": self.edges,
            "faces": self.faces,
            "triangles": self.triangles,
            "evaluated_triangles": self.evaluated_triangles or self.triangles,
            "ngon_faces": self.ngon_faces,
            "topology_signature": self.topology_signature,
            "uv_layers": list(self.uv_layers),
            "uv_out_of_bounds_loops": self.uv_out_of_bounds_loops + self.uv_non_finite_loops,
            "dimensions": list(self.dimensions),
            "bbox_min": list(self.bbox_min),
            "bbox_max": list(self.bbox_max),
            "location": list(self.location),
            "pivot_world": list(self.pivot_world),
            "scale": list(self.scale),
            "material_slots": list(self.material_slots),
            "textures": [t.to_inventory_dict() for t in self.textures],
        }
        if self.texel_density is not None:
            inv["texel_density"] = self.texel_density
        return inv

    def to_ir_dict(self) -> dict[str, Any]:
        """Serialize complete ObjectIR (including rule metrics) across IPC."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ObjectIR:
        raw_defects = data.get("defect_elements") or {}
        defect_elements = {
            str(k): [int(x) for x in v]
            for k, v in raw_defects.items()
            if isinstance(v, list)
        }
        return cls(
            name=str(data.get("name", "")),
            object_path=str(data.get("object_path", "")),
            type=str(data.get("type", "MESH")),
            bg_uid=data.get("bg_uid"),
            hierarchy_path=str(data.get("hierarchy_path", "")),
            collections=list(data.get("collections") or []),
            is_linked=bool(data.get("is_linked", False)),
            library_filepath=data.get("library_filepath"),
            modifiers=[ModifierIR.from_dict(m) for m in (data.get("modifiers") or [])],
            vertices=int(data.get("vertices", 0)),
            evaluated_vertices=int(data.get("evaluated_vertices", data.get("vertices", 0))),
            edges=int(data.get("edges", 0)),
            faces=int(data.get("faces", 0)),
            triangles=int(data.get("triangles", 0)),
            evaluated_triangles=int(data.get("evaluated_triangles", data.get("triangles", 0))),
            topology_signature=str(data.get("topology_signature", "")),
            degenerate_faces=int(data.get("degenerate_faces", 0)),
            ngon_faces=int(data.get("ngon_faces", 0)),
            loose_vertices=int(data.get("loose_vertices", 0)),
            loose_edges=int(data.get("loose_edges", 0)),
            wire_edges=int(data.get("wire_edges", 0)),
            boundary_edges=int(data.get("boundary_edges", 0)),
            multi_face_edges=int(data.get("multi_face_edges", 0)),
            inconsistent_winding_edges=int(data.get("inconsistent_winding_edges", 0)),
            inverted_closed_shells=int(data.get("inverted_closed_shells", 0)),
            shell_count=int(data.get("shell_count", 0)),
            shell_face_counts=[int(x) for x in (data.get("shell_face_counts") or [])],
            convexity_max_violation=(
                float(data["convexity_max_violation"])
                if data.get("convexity_max_violation") is not None
                else None
            ),
            dimensions=[float(v) for v in (data.get("dimensions") or [0.0, 0.0, 0.0])],
            bbox_min=[float(v) for v in (data.get("bbox_min") or [0.0, 0.0, 0.0])],
            bbox_max=[float(v) for v in (data.get("bbox_max") or [0.0, 0.0, 0.0])],
            location=[float(v) for v in (data.get("location") or [0.0, 0.0, 0.0])],
            rotation=[float(v) for v in (data.get("rotation") or [0.0, 0.0, 0.0])],
            pivot_world=[float(v) for v in (data.get("pivot_world") or [0.0, 0.0, 0.0])],
            scale=[float(v) for v in (data.get("scale") or [1.0, 1.0, 1.0])],
            negative_world_determinant=bool(data.get("negative_world_determinant", False)),
            uv_layers=list(data.get("uv_layers") or []),
            active_uv_layer=data.get("active_uv_layer"),
            uv_out_of_bounds_loops=int(data.get("uv_out_of_bounds_loops", 0)),
            uv_non_finite_loops=int(data.get("uv_non_finite_loops", 0)),
            uv_zero_area_faces=int(data.get("uv_zero_area_faces", 0)),
            uv_total_area=float(data.get("uv_total_area", 0.0)),
            uv_island_count=(
                int(data["uv_island_count"]) if data.get("uv_island_count") is not None else None
            ),
            texel_density=data.get("texel_density"),
            uv_distortion=data.get("uv_distortion"),
            uv_overlap=data.get("uv_overlap"),
            lightmap_uv=data.get("lightmap_uv"),
            material_slots=list(data.get("material_slots") or []),
            empty_material_slot_indices=[int(i) for i in (data.get("empty_material_slot_indices") or [])],
            unassigned_faces=int(data.get("unassigned_faces", 0)),
            textures=[TextureIR.from_dict(t) for t in (data.get("textures") or [])],
            has_armature_binding=bool(data.get("has_armature_binding", False)),
            skin_weights=data.get("skin_weights"),
            shape_keys=list(data.get("shape_keys") or []),
            defect_elements=defect_elements,
            extras=dict(data.get("extras") or {}),
        )


@dataclass
class SceneIR:
    """Canonical format-agnostic representation of an inspected 3D asset scene."""

    asset_path: str
    asset_name: str
    asset_format: str
    adapter: str
    blender_version: str = "n/a"
    source_bytes: int = 0
    unit_system: str = "METRIC"
    scale_length: float = 1.0
    total_objects_in_file: int = 0
    uninspected_objects: list[dict[str, str]] = field(default_factory=list)
    missing_linked_libraries: list[dict[str, str]] = field(default_factory=list)
    animations: list[dict[str, Any]] = field(default_factory=list)
    objects: list[ObjectIR] = field(default_factory=list)
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_path": self.asset_path,
            "asset_name": self.asset_name,
            "asset_format": self.asset_format,
            "adapter": self.adapter,
            "blender_version": self.blender_version,
            "source_bytes": self.source_bytes,
            "unit_system": self.unit_system,
            "scale_length": self.scale_length,
            "total_objects_in_file": self.total_objects_in_file,
            "uninspected_objects": list(self.uninspected_objects),
            "missing_linked_libraries": list(self.missing_linked_libraries),
            "animations": list(self.animations),
            "objects": [o.to_ir_dict() for o in self.objects],
            "extras": dict(self.extras),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SceneIR:
        return cls(
            asset_path=str(data.get("asset_path", "")),
            asset_name=str(data.get("asset_name", "")),
            asset_format=str(data.get("asset_format", "")),
            adapter=str(data.get("adapter", "")),
            blender_version=str(data.get("blender_version", "n/a")),
            source_bytes=int(data.get("source_bytes", 0)),
            unit_system=str(data.get("unit_system", "METRIC")),
            scale_length=float(data.get("scale_length", 1.0)),
            total_objects_in_file=int(data.get("total_objects_in_file", 0)),
            uninspected_objects=list(data.get("uninspected_objects") or []),
            missing_linked_libraries=list(data.get("missing_linked_libraries") or []),
            animations=list(data.get("animations") or []),
            objects=[ObjectIR.from_dict(o) for o in (data.get("objects") or [])],
            extras=dict(data.get("extras") or {}),
        )


@dataclass
class Finding:
    """Strongly typed BlendGate finding matching `worker-result.schema.json`."""

    rule_id: str
    severity: str
    asset: str
    object_path: str
    summary: str
    observed: Any
    expected: Any
    status: str = "fail"
    rule_version: int = 1
    unit: str = ""
    required: bool = False
    fix_available: bool = False
    fix_risk: str = "R3"
    fix_action: str = ""
    hint: str = ""
    extra_evidence: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        evidence: list[dict[str, Any]] = [{"type": "measurement", "key": self.rule_id, "value": self.observed}]
        if self.extra_evidence:
            evidence.extend(self.extra_evidence)
        out: dict[str, Any] = {
            "rule_id": self.rule_id,
            "rule_version": self.rule_version,
            "severity": self.severity,
            "status": self.status,
            "asset": self.asset,
            "object_path": self.object_path,
            "summary": self.summary,
            "observed": self.observed,
            "expected": self.expected,
            "required": self.required,
            "evidence": evidence,
        }
        if self.unit:
            out["unit"] = self.unit
        if self.hint or self.fix_available:
            fix_obj: dict[str, Any] = {
                "available": self.fix_available,
                "risk_level": self.fix_risk,
                "hint": self.hint,
            }
            if self.fix_action:
                fix_obj["action"] = self.fix_action
            out["fix"] = fix_obj
        return out


def make_finding(
    *,
    rule_id: str,
    severity: str,
    asset: str,
    object_path: str,
    summary: str,
    observed: Any,
    expected: Any,
    unit: str = "",
    hint: str = "",
    status: str = "fail",
    required: bool = False,
    fix_available: bool = False,
    fix_risk: str = "R3",
    fix_action: str = "",
    extra_evidence: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Convenience constructor returning a canonical finding dict."""
    return Finding(
        rule_id=rule_id,
        severity=severity,
        asset=asset,
        object_path=object_path,
        summary=summary,
        observed=observed,
        expected=expected,
        status=status,
        unit=unit,
        required=required,
        fix_available=fix_available,
        fix_risk=fix_risk,
        fix_action=fix_action,
        hint=hint,
        extra_evidence=list(extra_evidence or []),
    ).to_dict()

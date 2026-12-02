"""BlendGate Adapter Registry."""

from __future__ import annotations

from blendgate.adapters.base import AdapterRegistry, AssetAdapter
from blendgate.adapters.blend_adapter import BlendAdapter
from blendgate.adapters.fbx_adapter import FbxAdapter
from blendgate.adapters.gltf_adapter import GltfAdapter
from blendgate.adapters.splat_adapter import GaussianSplatAdapter
from blendgate.adapters.usd_adapter import UsdAdapter


def create_default_registry() -> AdapterRegistry:
    registry = AdapterRegistry()
    registry.register(BlendAdapter())
    registry.register(GltfAdapter())
    registry.register(FbxAdapter())
    registry.register(UsdAdapter())
    registry.register(GaussianSplatAdapter())
    return registry


DEFAULT_REGISTRY = create_default_registry()

__all__ = [
    "AdapterRegistry",
    "AssetAdapter",
    "BlendAdapter",
    "DEFAULT_REGISTRY",
    "FbxAdapter",
    "GaussianSplatAdapter",
    "GltfAdapter",
    "UsdAdapter",
    "create_default_registry",
]

"""Asset format adapter interface and registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


class AssetAdapter(ABC):
    """Protocol for format-specific read-only asset inspection adapters."""

    name: str = ""
    extensions: tuple[str, ...] = ()
    requires_blender: bool = False

    @abstractmethod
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
        """Inspect the given asset and return a canonical worker-result dictionary."""


class AdapterRegistry:
    """Registry mapping file extensions (lowercase, with leading dot) to AssetAdapters."""

    def __init__(self) -> None:
        self._by_ext: dict[str, AssetAdapter] = {}

    def register(self, adapter: AssetAdapter) -> None:
        for ext in adapter.extensions:
            self._by_ext[ext.lower()] = adapter

    def get_for_path(self, asset_path: Path) -> AssetAdapter | None:
        return self._by_ext.get(asset_path.suffix.lower())

    @property
    def supported_extensions(self) -> tuple[str, ...]:
        return tuple(sorted(self._by_ext.keys()))

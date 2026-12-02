"""Adapter for `.fbx` export packages via headless Blender re-import (warm pool or isolated)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from blendgate.adapters.base import AssetAdapter
from blendgate.core.runner import run_blender_inspection


class FbxAdapter(AssetAdapter):
    """Validates `.fbx` packages by re-importing into an empty headless Blender session.

    Rather than guessing from raw FBX binary internals, this verifies what a real DCC/engine
    importer actually receives: mesh count, triangles, scale, UVs, material slots, and naming.
    """

    name = "fbx"
    extensions = (".fbx",)
    requires_blender = True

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
        if worker_pool is not None:
            return worker_pool.inspect(
                asset_path=asset_path,
                policy=policy,
                mode="fbx",
                timeout_sec=timeout_sec,
                render_thumbs=render_thumbs,
                always_thumbs=always_thumbs,
                thumb_out_dir=thumb_out_dir,
                embed_thumbs_base64=embed_thumbs_base64,
                extract_only=extract_only,
            )
        if blender_bin is None:
            raise RuntimeError("Blender executable is required for fresh-process .fbx re-import verification.")
        return run_blender_inspection(
            blender_bin=blender_bin,
            asset_path=asset_path,
            policy=policy,
            mode="fbx",
            timeout_sec=timeout_sec,
            render_thumbs=render_thumbs,
            always_thumbs=always_thumbs,
            thumb_out_dir=thumb_out_dir,
            embed_thumbs_base64=embed_thumbs_base64,
            extract_only=extract_only,
        )

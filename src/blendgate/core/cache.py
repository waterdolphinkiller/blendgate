"""SQLite WAL incremental scan cache (`.blendgate-cache/cache-v2.sqlite3`).

Designed for large studio repositories (10,000+ assets on local SSD, NAS, or Perforce):
- O(1) indexed primary-key lookups and batched WAL commits for high bulk throughput.
- Self-healing corruption recovery: corrupt `.sqlite3` files are automatically rebuilt
  rather than breaking CI pipelines.
- Persistent Blender binary version memo (`cache_meta`) eliminates cold `blender --version`
  subprocess launches on cached CLI runs.
- Fast stat-hit mode (default): `(size, mtime_ns, policy_hash, blender_version, render_thumbs)`
  matches immediately without reading multi-hundred-MB `.blend` files over NAS.
- Automatic mtime-drift recovery: if `mtime_ns` changes (e.g. Perforce/NAS sync) while `size`
  matches, falls back to SHA-256 verification and refreshes `mtime_ns` on content match.
- Optional `strict_hash=True` (`--strict-hash`): always verifies full SHA-256 digest.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from blendgate.core.runner import compute_file_sha256

CACHE_DIR_NAME = ".blendgate-cache"
CACHE_DB_NAME = "cache-v2.sqlite3"
CACHE_SCHEMA_VERSION = 2

_CREATE_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS cache_entries (
    rel_path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    policy_hash TEXT NOT NULL,
    blender_version TEXT NOT NULL,
    render_thumbs INTEGER NOT NULL,
    result_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cache_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class IncrementalCache:
    """SQLite WAL incremental scan result cache with self-healing corruption recovery."""

    def __init__(
        self,
        root_dir: Path,
        cache_dir: Path | None = None,
        *,
        commit_every: int = 25,
    ) -> None:
        self.root_dir = root_dir.resolve()
        self.cache_dir = (cache_dir or (self.root_dir / CACHE_DIR_NAME)).resolve()
        self.cache_file = self.cache_dir / CACHE_DB_NAME
        self._commit_every = max(1, int(commit_every))
        self._pending_writes = 0
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self.recovered_from_corruption: bool = False
        self._open_with_recovery()

    def _unlink_db_files(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            p = Path(f"{self.cache_file}{suffix}")
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass

    def _open_raw(self) -> sqlite3.Connection:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.cache_file),
            timeout=10.0,
            check_same_thread=False,
        )
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.executescript(_CREATE_TABLES_SQL)
            conn.commit()
        except Exception:
            conn.close()
            raise
        return conn

    def _open_with_recovery(self) -> None:
        try:
            self._conn = self._open_raw()
        except sqlite3.DatabaseError:
            self.recovered_from_corruption = True
            self._unlink_db_files()
            self._conn = self._open_raw()

    def _recover_runtime_error(self) -> None:
        """Close, wipe, and recreate a clean cache DB if corruption occurs mid-session."""
        self.recovered_from_corruption = True
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None
        self._unlink_db_files()
        try:
            self._conn = self._open_raw()
            self._pending_writes = 0
        except sqlite3.DatabaseError:
            self._conn = None

    def __enter__(self) -> IncrementalCache:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass

    def _key_for(self, asset_path: Path) -> str:
        resolved = asset_path.resolve()
        try:
            return resolved.relative_to(self.root_dir).as_posix()
        except ValueError:
            return resolved.as_posix()

    def get_cached_blender_version(self, blender_bin: Path) -> str | None:
        """Look up cached `blender --version` string keyed by executable path, size, and mtime_ns."""
        try:
            resolved = blender_bin.resolve()
            st = resolved.stat()
            meta_key = f"blender_ver:{resolved}:{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            return None

        with self._lock:
            if self._conn is None:
                return None
            try:
                row = self._conn.execute("SELECT value FROM cache_meta WHERE key = ?", (meta_key,)).fetchone()
                return str(row[0]) if row else None
            except sqlite3.DatabaseError:
                self._recover_runtime_error()
                return None

    def store_cached_blender_version(self, blender_bin: Path, version_string: str) -> None:
        """Persist `blender --version` string keyed by executable stat signature."""
        try:
            resolved = blender_bin.resolve()
            st = resolved.stat()
            meta_key = f"blender_ver:{resolved}:{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            return

        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO cache_meta (key, value) VALUES (?, ?)",
                    (meta_key, version_string),
                )
                self._conn.commit()
            except sqlite3.DatabaseError:
                self._recover_runtime_error()

    def lookup(
        self,
        asset_path: Path,
        *,
        policy_hash: str,
        blender_version: str,
        render_thumbs: bool,
        strict_hash: bool = False,
    ) -> dict[str, Any] | None:
        """Return a cached scan result if asset metadata/content and policy match."""
        resolved = asset_path.resolve()
        key = self._key_for(resolved)

        try:
            stat = resolved.stat()
        except OSError:
            return None

        with self._lock:
            if self._conn is None:
                return None
            try:
                row = self._conn.execute(
                    """
                    SELECT sha256, size, mtime_ns, policy_hash, blender_version, render_thumbs, result_json
                    FROM cache_entries
                    WHERE rel_path = ?
                    """,
                    (key,),
                ).fetchone()
            except sqlite3.DatabaseError:
                self._recover_runtime_error()
                return None

        if row is None:
            return None

        cached_sha, cached_size, cached_mtime_ns, cached_policy, cached_bver, cached_thumbs, result_json = row

        if cached_policy != policy_hash:
            return None
        if bool(cached_thumbs) != bool(render_thumbs):
            return None
        if resolved.suffix.lower() in {".blend", ".fbx", ".usd", ".usda", ".usdc", ".usdz"} and cached_bver != blender_version:
            return None
        if int(cached_size) != stat.st_size:
            return None

        mtime_matched = int(cached_mtime_ns) == stat.st_mtime_ns
        if strict_hash or not mtime_matched:
            current_sha = compute_file_sha256(resolved)
            if current_sha != cached_sha:
                return None
            if not mtime_matched:
                with self._lock:
                    if self._conn is not None:
                        try:
                            self._conn.execute(
                                "UPDATE cache_entries SET mtime_ns = ?, updated_at = ? WHERE rel_path = ?",
                                (stat.st_mtime_ns, time.time(), key),
                            )
                            self._conn.commit()
                        except sqlite3.DatabaseError:
                            self._recover_runtime_error()

        try:
            cached_result = json.loads(result_json)
        except json.JSONDecodeError:
            return None
        if not isinstance(cached_result, dict):
            return None
        cached_result["from_cache"] = True
        return cached_result

    def store(
        self,
        asset_path: Path,
        result: dict[str, Any],
        *,
        policy_hash: str,
        blender_version: str,
        render_thumbs: bool,
        immediate_commit: bool = False,
    ) -> None:
        """Persist a single non-error scan result to SQLite WAL (batched commits for high throughput)."""
        if result.get("status") == "error" or result.get("error"):
            return
        resolved = asset_path.resolve()
        try:
            stat = resolved.stat()
        except OSError:
            return

        sha = str(result.get("source_sha256") or compute_file_sha256(resolved))
        key = self._key_for(resolved)
        stored_result = copy.deepcopy(result)
        stored_result.pop("resolved_policy", None)
        stored_result.pop("from_cache", None)
        stored_result.pop("scene_ir", None)
        payload = json.dumps(stored_result, ensure_ascii=False, separators=(",", ":"))

        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO cache_entries (
                        rel_path, sha256, size, mtime_ns, policy_hash,
                        blender_version, render_thumbs, result_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key,
                        sha,
                        stat.st_size,
                        stat.st_mtime_ns,
                        policy_hash,
                        blender_version,
                        1 if render_thumbs else 0,
                        payload,
                        time.time(),
                    ),
                )
                self._pending_writes += 1
                if immediate_commit or self._pending_writes >= self._commit_every:
                    self._conn.commit()
                    self._pending_writes = 0
            except sqlite3.DatabaseError:
                self._recover_runtime_error()

    def count(self) -> int:
        """Return total number of entries stored in the SQLite cache."""
        with self._lock:
            if self._conn is None:
                return 0
            try:
                row = self._conn.execute("SELECT COUNT(*) FROM cache_entries").fetchone()
                return int(row[0]) if row else 0
            except sqlite3.DatabaseError:
                self._recover_runtime_error()
                return 0

    def save(self) -> None:
        """Flush pending SQLite transactions."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.commit()
                    self._pending_writes = 0
                except sqlite3.DatabaseError:
                    self._recover_runtime_error()

    def close(self) -> None:
        """Commit and cleanly close the SQLite connection."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.commit()
                except sqlite3.DatabaseError:
                    pass
                finally:
                    self._conn.close()
                    self._conn = None
                    self._pending_writes = 0

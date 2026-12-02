"""Cross-platform Blender executable discovery and runtime diagnostics."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Minimum recommended baseline versions for BlendGate v3.0
RECOMMENDED_BLENDER_SERIES = ("5.2", "5.3")
MIN_SUPPORTED_VERSION = (3, 6)

_VERSION_RE = re.compile(r"Blender\s+(\d+)\.(\d+)(?:\.(\d+))?")
_BLENDER_VERSION_MEMO: dict[tuple[str, int, int], str] = {}


@dataclass(frozen=True)
class BlenderRuntimeInfo:
    """Structured diagnostic information for a discovered Blender binary."""

    found: bool
    executable: str | None
    version_string: str | None
    version_tuple: tuple[int, int, int] | None
    compatibility: str  # "recommended" | "supported" | "legacy" | "error" | "not_found"
    khronos_gltf_validator: str | None = None
    usdchecker: str | None = None
    error: str | None = None
    os_info: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.version_tuple is not None:
            data["version_tuple"] = list(self.version_tuple)
        return data


def _version_sort_key(path: Path) -> tuple[int, ...]:
    nums = [int(m) for m in re.findall(r"\d+", str(path))]
    return tuple(nums) if nums else (0,)


def discover_all_blenders() -> list[Path]:
    """Return all candidate Blender executables on the host ordered by preference."""
    found: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path | None) -> None:
        if p is None:
            return
        try:
            resolved = p.expanduser().resolve()
        except OSError:
            return
        if resolved.is_file() and resolved not in seen:
            seen.add(resolved)
            found.append(resolved)

    env_path = os.environ.get("BLENDER_EXECUTABLE")
    if env_path:
        _add(Path(env_path))

    which_path = shutil.which("blender")
    if which_path:
        _add(Path(which_path))

    system = platform.system()
    candidates: list[Path] = []
    if system == "Windows":
        for root_env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(root_env)
            if not base:
                continue
            bf_dir = Path(base) / "Blender Foundation"
            if bf_dir.is_dir():
                candidates.extend(bf_dir.glob("Blender */blender.exe"))
        # Steam / Scoop common paths
        steam_blender = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam" / "steamapps" / "common" / "Blender" / "blender.exe"
        candidates.append(steam_blender)
        scoop_blender = Path.home() / "scoop" / "apps" / "blender" / "current" / "blender.exe"
        candidates.append(scoop_blender)
    elif system == "Darwin":
        candidates.append(Path("/Applications/Blender.app/Contents/MacOS/Blender"))
        apps_dir = Path("/Applications")
        if apps_dir.is_dir():
            candidates.extend(apps_dir.glob("Blender*.app/Contents/MacOS/Blender"))
    else:
        candidates.extend(
            [
                Path("/usr/bin/blender"),
                Path("/usr/local/bin/blender"),
                Path("/snap/bin/blender"),
                Path("/opt/blender/blender"),
            ]
        )
        opt_dir = Path("/opt")
        if opt_dir.is_dir():
            candidates.extend(opt_dir.glob("blender*/blender"))

    for cand in sorted(candidates, key=_version_sort_key, reverse=True):
        _add(cand)

    return found


def discover_blender(explicit_path: Path | None = None) -> Path | None:
    """Locate a Blender executable from flag, BLENDER_EXECUTABLE env, PATH, or OS defaults."""
    if explicit_path is not None:
        candidate = explicit_path.expanduser()
        return candidate.resolve() if candidate.is_file() else None

    all_found = discover_all_blenders()
    return all_found[0] if all_found else None


def discover_gltf_validator() -> Path | None:
    """Locate Khronos glTF-Validator CLI if installed on PATH or GLTF_VALIDATOR_EXECUTABLE."""
    env_bin = os.environ.get("GLTF_VALIDATOR_EXECUTABLE")
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file():
            return p.resolve()
    for name in ("gltf_validator", "glTF-Validator", "gltf-validator"):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    return None


def discover_usdchecker() -> Path | None:
    """Locate OpenUSD `usdchecker` CLI if installed on PATH or USDCHECKER_EXECUTABLE."""
    env_bin = os.environ.get("USDCHECKER_EXECUTABLE")
    if env_bin:
        p = Path(env_bin).expanduser()
        if p.is_file():
            return p.resolve()
    for name in ("usdchecker", "usdchecker.exe", "usdchecker.cmd"):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    return None


def parse_blender_version(version_output: str) -> tuple[int, int, int] | None:
    """Extract (major, minor, patch) from `blender --version` output."""
    match = _VERSION_RE.search(version_output)
    if not match:
        return None
    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3) or 0)
    return (major, minor, patch)


def probe_blender_version(blender_bin: Path, timeout_sec: int = 20) -> str:
    """Run `blender --version` safely and return the first output line (stat-memoized in process)."""
    resolved = blender_bin.resolve()
    cache_key: tuple[str, int, int] | None = None
    try:
        st = resolved.stat()
        cache_key = (str(resolved), st.st_size, st.st_mtime_ns)
        cached = _BLENDER_VERSION_MEMO.get(cache_key)
        if cached is not None:
            return cached
    except OSError:
        pass

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        [str(resolved), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        creationflags=creationflags,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"Blender exited with code {proc.returncode}")
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    version_line = lines[0] if lines else "Unknown Blender version"
    if cache_key is not None:
        _BLENDER_VERSION_MEMO[cache_key] = version_line
    return version_line


def diagnose_environment(explicit_blender: Path | None = None) -> BlenderRuntimeInfo:
    """Perform a full runtime readiness diagnostic (powers `blendgate doctor` and `bg_doctor`)."""
    os_info = f"{platform.system()} {platform.release()} ({platform.machine()})"
    gltf_val = discover_gltf_validator()
    gltf_val_str = str(gltf_val) if gltf_val else None
    usd_chk = discover_usdchecker()
    usd_chk_str = str(usd_chk) if usd_chk else None

    blender_bin = discover_blender(explicit_blender)
    if blender_bin is None:
        return BlenderRuntimeInfo(
            found=False,
            executable=None,
            version_string=None,
            version_tuple=None,
            compatibility="not_found",
            khronos_gltf_validator=gltf_val_str,
            usdchecker=usd_chk_str,
            error="Blender executable not found. Set BLENDER_EXECUTABLE or pass --blender.",
            os_info=os_info,
        )

    try:
        ver_str = probe_blender_version(blender_bin)
    except Exception as exc:  # noqa: BLE001
        return BlenderRuntimeInfo(
            found=True,
            executable=str(blender_bin),
            version_string=None,
            version_tuple=None,
            compatibility="error",
            khronos_gltf_validator=gltf_val_str,
            usdchecker=usd_chk_str,
            error=str(exc),
            os_info=os_info,
        )

    ver_tuple = parse_blender_version(ver_str)
    if ver_tuple is None:
        compat = "supported"
    else:
        series = f"{ver_tuple[0]}.{ver_tuple[1]}"
        if series in RECOMMENDED_BLENDER_SERIES or ver_tuple >= (5, 2, 0):
            compat = "recommended"
        elif ver_tuple[:2] >= MIN_SUPPORTED_VERSION:
            compat = "supported"
        else:
            compat = "legacy"

    return BlenderRuntimeInfo(
        found=True,
        executable=str(blender_bin),
        version_string=ver_str,
        version_tuple=ver_tuple,
        compatibility=compat,
        khronos_gltf_validator=gltf_val_str,
        usdchecker=usd_chk_str,
        error=None,
        os_info=os_info,
    )

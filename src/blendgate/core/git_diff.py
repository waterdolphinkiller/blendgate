"""Git-aware differential 3D asset discovery, Git LFS pointer guard, and pre-commit hook installer."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from blendgate.adapters import DEFAULT_REGISTRY

_GIT_LFS_MAGIC = b"version https://git-lfs.github.com/spec/v1"


def is_git_lfs_pointer(path: str | Path) -> bool:
    """Return True if `path` is an un-fetched Git LFS text pointer rather than a real binary asset."""
    p = Path(path)
    try:
        if not p.is_file():
            return False
        size = p.stat().st_size
        if size == 0 or size > 1024:
            return False
        with p.open("rb") as f:
            head = f.read(1024)
        if head.startswith(b"\xef\xbb\xbf"):
            head = head[3:]
        norm = head.replace(b"\r\n", b"\n")
        return norm.startswith(_GIT_LFS_MAGIC + b"\n") and b"\noid sha256:" in norm
    except OSError:
        return False


def _git_toplevel(cwd: Path) -> Path | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _validate_git_revision(rev: str) -> str:
    cleaned = rev.strip()
    if not cleaned:
        raise ValueError("Git revision cannot be empty.")
    if cleaned.startswith("-"):
        raise ValueError(f"Invalid Git revision '{rev}': revisions cannot start with '-'.")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"Invalid Git revision '{rev}': whitespace or control characters are not allowed.")
    return cleaned


def discover_git_changed_assets(
    directory: Path,
    *,
    changed_since: str | None = None,
    staged: bool = False,
    extensions: tuple[str, ...] | None = None,
) -> list[Path]:
    """Return sorted existing 3D assets under `directory` added or modified in Git diff / index."""
    if staged and changed_since:
        raise ValueError("Cannot combine 'staged' and 'changed_since' in the same Git diff query.")
    safe_rev = _validate_git_revision(changed_since) if changed_since else None

    root = directory.expanduser().resolve()
    repo_root = _git_toplevel(root)
    if repo_root is None:
        raise RuntimeError(f"Not inside a Git repository: {root}")

    exts = {e.lower() for e in (extensions or DEFAULT_REGISTRY.supported_extensions)}

    if staged:
        cmd = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", "--"]
    elif safe_rev:
        cmd = ["git", "diff", "--name-only", "--diff-filter=ACMR", "-z", safe_rev, "--"]
    else:
        cmd = ["git", "status", "--porcelain", "-z"]

    proc = subprocess.run(
        cmd,
        cwd=str(repo_root),
        capture_output=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git diff failed: {err or f'exit code {proc.returncode}'}")

    raw_items = [item.decode("utf-8", errors="replace") for item in proc.stdout.split(b"\x00") if item]
    rel_paths: list[str] = []
    if not staged and not changed_since:
        idx = 0
        while idx < len(raw_items):
            entry = raw_items[idx]
            if len(entry) > 3:
                x, y = entry[0], entry[1]
                if x != "D" and y != "D":
                    rel_paths.append(entry[3:])
                # In `git status --porcelain -z`, renames (R) and copies (C) emit a second
                # NUL-delimited path containing the original path with no 3-char status prefix.
                if x in {"R", "C"} or y in {"R", "C"}:
                    idx += 2
                    continue
            idx += 1
    else:
        rel_paths = raw_items

    found: list[Path] = []
    seen: set[Path] = set()
    for rel in rel_paths:
        candidate = (repo_root / rel).resolve()
        if candidate in seen or not candidate.is_file():
            continue
        if candidate.suffix.lower() not in exts:
            continue
        if not candidate.is_relative_to(root):
            continue
        seen.add(candidate)
        found.append(candidate)

    found.sort()
    return found


def _resolve_git_hooks_dir(repo_root: Path) -> Path | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--git-path", "hooks"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            raw_path = Path(proc.stdout.strip())
            resolved = raw_path if raw_path.is_absolute() else (repo_root / raw_path)
            return resolved.resolve()
    except (OSError, subprocess.SubprocessError):
        pass
    return (repo_root / ".git" / "hooks").resolve()


def install_git_pre_commit_hook(
    repo_dir: str | Path,
    *,
    profile: str | None = None,
    fail_on: str | None = None,
    force: bool = False,
) -> Path:
    """Install a lightweight BlendGate Git pre-commit hook that audits only staged 3D assets."""
    start = Path(repo_dir).expanduser().resolve()
    repo_root = _git_toplevel(start)
    if repo_root is None:
        raise FileNotFoundError(f"Git repository not found at {start}. Initialize Git first.")
    hooks_dir = _resolve_git_hooks_dir(repo_root)
    if hooks_dir is None:
        raise FileNotFoundError(f"Git hooks directory not found for {repo_root}.")
    hooks_dir.mkdir(parents=True, exist_ok=True)

    hook_path = hooks_dir / "pre-commit"
    if hook_path.exists() and not force:
        try:
            existing = hook_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            existing = ""
        if "# BlendGate Pre-Commit 3D Asset Quality Gate" not in existing:
            raise FileExistsError(
                f"An existing pre-commit hook already exists at {hook_path}. Pass --force to overwrite."
            )

    profile_flag = f' --profile "{profile}"' if profile else ""
    fail_flag = f" --fail-on {fail_on}" if fail_on else ""
    script = (
        "#!/bin/sh\n"
        "# BlendGate Pre-Commit 3D Asset Quality Gate\n"
        "set -e\n"
        f"blendgate batch . --staged{profile_flag}{fail_flag}\n"
    )
    hook_path.write_text(script, encoding="utf-8", newline="\n")
    try:
        current = os.stat(hook_path).st_mode
        os.chmod(hook_path, current | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass
    return hook_path

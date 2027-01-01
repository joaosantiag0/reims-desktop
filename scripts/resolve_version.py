#!/usr/bin/env python3
"""Resolve Reims Desktop package versions from repository release tags.

All CI workflows (APT repository, nightly builds, ISO builds, and upstream
reims-vgpu packaging) previously hardcoded the ``0.1.0`` base version, so once
a host installed a tagged release such as ``v0.6.0``, newer APT builds like
``0.1.0+build.<timestamp>+<sha>`` sorted older than the installed package and
never offered upgrades.

This helper finds the highest strict ``vX.Y.Z`` tag and builds the version
string for the requested channel:

* ``base``     -> ``<base>``
* ``build``    -> ``<base>+build.<UTC YYYYmmddHHMMSS>+<short12>``
* ``nightly``  -> ``<base>+nightly.<UTC YYYYmmddHHMMSS>+<short12>``
* ``upstream`` -> ``<base>+upstream.<sha>``
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASE_VERSION = "0.1.0"
SEMVER_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
CHANNELS = ("base", "build", "nightly", "upstream")


def parse_semver_tag(tag: str) -> Optional[Tuple[int, int, int]]:
    """Parse a strict ``vX.Y.Z`` or ``X.Y.Z`` tag into a numeric tuple."""
    match = SEMVER_TAG_RE.match(tag.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def highest_semver_version(tags: Iterable[str], fallback: str = DEFAULT_BASE_VERSION) -> str:
    """Return the highest ``X.Y.Z`` version from ``tags``, or ``fallback``."""
    parsed = [ver for tag in tags if (ver := parse_semver_tag(tag)) is not None]
    if not parsed:
        return fallback
    major, minor, patch = max(parsed)
    return f"{major}.{minor}.{patch}"


def resolve_base_version(repo_root: Path = REPO_ROOT, fallback: str = DEFAULT_BASE_VERSION) -> str:
    """Read git tags from ``repo_root`` and return the highest ``X.Y.Z`` version."""
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_root), "tag", "--list", "v*"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except Exception:
        return fallback
    tags = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    return highest_semver_version(tags, fallback=fallback)


def resolve_commit(repo_root: Path = REPO_ROOT, short_len: int = 12) -> str:
    """Return the short HEAD commit hash for ``repo_root``."""
    res = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", f"--short={short_len}", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
    )
    return res.stdout.strip()


def resolve_version(
    channel: str = "base",
    repo_root: Path = REPO_ROOT,
    *,
    timestamp: Optional[str] = None,
    commit: Optional[str] = None,
    fallback: str = DEFAULT_BASE_VERSION,
) -> str:
    """Build the Debian package version for ``channel``."""
    if channel not in CHANNELS:
        raise ValueError(f"Unsupported channel {channel!r}; expected one of {CHANNELS}")

    base = resolve_base_version(repo_root=repo_root, fallback=fallback)
    if channel == "base":
        return base

    sha = (commit or resolve_commit(repo_root=repo_root)).strip()
    if channel == "upstream":
        return f"{base}+upstream.{sha}"

    ts = timestamp or datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{base}+{channel}.{ts}+{sha[:12]}"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve Reims Desktop package version from git tags")
    parser.add_argument("--channel", choices=CHANNELS, default="base", help="Version channel to emit")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Git repository root")
    parser.add_argument("--timestamp", default=None, help="Override UTC timestamp (YYYYmmddHHMMSS)")
    parser.add_argument("--commit", default=None, help="Override commit SHA")
    parser.add_argument("--fallback", default=DEFAULT_BASE_VERSION, help="Fallback base version when no tags exist")
    args = parser.parse_args(argv)

    print(
        resolve_version(
            channel=args.channel,
            repo_root=args.repo_root,
            timestamp=args.timestamp,
            commit=args.commit,
            fallback=args.fallback,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

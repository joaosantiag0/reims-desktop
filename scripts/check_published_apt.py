#!/usr/bin/env python3
"""Fail when the published APT repository is stale relative to the source tree.

The `apt-repo.yml` workflow publishes a repository on every push, but nothing
verified that what is live on GitHub Pages actually came from the current
commit. This script compares the published metadata against the checkout:

* every published package must carry the version for this commit
  (``build.<date>+<short-commit>``, see ``expected_build_version``);
* a build stamp (``.disk/reims-commit``) with the same commit, published by the
  workflow, must be present.

Exit status: 0 = fresh, 1 = stale or unreachable (the CI job fails).

Usage:
  python3 scripts/check_published_apt.py --base-url https://joaosantiag0.github.io/reims-desktop
  python3 scripts/check_published_apt.py --packages-file repo/.../Packages --stamp-file stamp
"""
from __future__ import annotations

import argparse
import gzip
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_BASE_URL = "https://joaosantiag0.github.io/reims-desktop"
# Pacotes que o repositório publica (reims-vgpu fica de fora: Release asset).
EXPECTED_PACKAGES = ("reims-core", "reims-gui", "reims-web")

# Accept the legacy format (<ver>+build.<14 digits>) without commit, production
# (<ver>+build.<14 digits>+<commit>) and nightly (<ver>+nightly.<14 digits>+<commit>).
VERSION_RE = re.compile(
    r"^\d+\.\d+\.\d+\+(?:build|nightly)\.(\d{14})(?:\+([0-9a-f]{7,40}))?$"
)


def git_commit(ref: str = "HEAD", repo_root: Path = REPO_ROOT) -> str:
    """Short (12-char) commit hash of ``ref``; raises on failure."""
    res = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", f"--short=12", ref],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def expected_build_version(
    commit: str,
    timestamp: str = "19700101000000",
    base_version: str = "0.1.0",
) -> str:
    """Version the workflow should have published for ``commit``.

    The workflow derives ``<base>`` from the latest ``vX.Y.Z`` release tag and
    formats ``<base>+build.<UTC>+<short12>`` (see ``scripts/resolve_version.py``).
    """
    short = commit.strip()[:12]
    return f"{base_version}+build.{timestamp}+{short}"


def parse_packages(packages_text: str) -> List[Dict[str, str]]:
    """Parse a Debian ``Packages`` file into a list of field dicts."""
    stanzas: List[Dict[str, str]] = []
    current: Dict[str, str] = {}
    last_key = ""
    for line in packages_text.splitlines():
        if not line.strip():
            if current:
                stanzas.append(current)
                current = {}
                last_key = ""
            continue
        if line[0] in " \t" and last_key:
            current[last_key] += "\n" + line
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            last_key = key.strip()
            current[last_key] = value.strip()
    if current:
        stanzas.append(current)
    return stanzas


def published_versions(stanzas: Iterable[Dict[str, str]]) -> Dict[str, str]:
    return {s["Package"]: s.get("Version", "") for s in stanzas if "Package" in s}


def version_commit(version: str) -> Optional[str]:
    """Extract the commit recorded in a build version, if any."""
    match = VERSION_RE.match(version.strip())
    return (match.group(2) or None) if match else None


def parse_stamp(stamp_text: str) -> Dict[str, str]:
    """Parse a ``REIMS_COMMIT=...``/``REIMS_VERSION=...`` stamp file."""
    fields: Dict[str, str] = {}
    for line in stamp_text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip()
    return fields


def is_commit_match(published: str, expected: str) -> bool:
    """True when ``published`` is a prefix of ``expected`` or vice versa."""
    a, b = published.strip().lower(), expected.strip().lower()
    if not a or not b:
        return False
    return a.startswith(b) or b.startswith(a)


def evaluate(
    versions: Dict[str, str],
    expected_commit: str,
    stamp: Optional[Dict[str, str]] = None,
    packages: Iterable[str] = EXPECTED_PACKAGES,
) -> Tuple[bool, List[str]]:
    """Returns ``(ok, problems)`` comparing published metadata with the commit."""
    problems: List[str] = []
    if not versions:
        problems.append("Nenhum pacote encontrado na metadata publicada.")

    for package in packages:
        version = versions.get(package)
        if not version:
            problems.append(f"Pacote {package} ausente do repositório publicado.")
            continue
        commit = version_commit(version)
        if commit is None:
            problems.append(
                f"{package} com versão {version!r} sem o commit "
                f"(expected <version>+build|nightly.<timestamp>+<commit>)."
            )
        elif not is_commit_match(commit, expected_commit):
            problems.append(
                f"{package} publicado a partir de {commit}, "
                f"mas o commit atual é {expected_commit}."
            )

    if stamp is None:
        problems.append("Stamp de publicação ausente (REIMS_COMMIT).")
    else:
        published_commit = stamp.get("REIMS_COMMIT", "")
        if not is_commit_match(published_commit, expected_commit):
            problems.append(
                f"Stamp de publicação com REIMS_COMMIT={published_commit!r}, "
                f"mas o commit atual é {expected_commit!r}."
            )

    return (not problems), problems


# --------------------------------------------------------------------------
# I/O helpers
# --------------------------------------------------------------------------

def _fetch(url: str, timeout: float = 20.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "reims-apt-audit"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return response.read()


def fetch_published(
    base_url: str,
    components: Tuple[str, ...] = ("binary-all", "binary-amd64"),
    timeout: float = 20.0,
) -> Tuple[Dict[str, str], Optional[Dict[str, str]]]:
    """Download ``Packages`` (with ``.gz`` fallback) and the build stamp."""
    base_url = base_url.rstrip("/")
    versions: Dict[str, str] = {}
    for component in components:
        text = ""
        for name in ("Packages", "Packages.gz"):
            url = f"{base_url}/dists/noble/main/{component}/{name}"
            try:
                raw = _fetch(url, timeout=timeout)
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    continue
                raise
            text = gzip.decompress(raw).decode("utf-8") if name.endswith(".gz") else raw.decode("utf-8")
            break
        versions.update(published_versions(parse_packages(text)))

    stamp: Optional[Dict[str, str]] = None
    try:
        stamp = parse_stamp(_fetch(f"{base_url}/reims-commit", timeout=timeout).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    except urllib.error.URLError:
        raise

    return versions, stamp


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Check the published APT repo is current")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Repository URL")
    parser.add_argument("--commit", default=None, help="Commit to compare against (default: git HEAD)")
    parser.add_argument("--packages-file", type=Path, default=None, help="Local Packages file (skip network)")
    parser.add_argument("--stamp-file", type=Path, default=None, help="Local stamp file (skip network)")
    parser.add_argument("--no-stamp", action="store_true", help="Skip the stamp check (older repos)")
    args = parser.parse_args(argv)

    expected_commit = args.commit or git_commit()

    if args.packages_file:
        raw = args.packages_file.read_bytes()
        text = gzip.decompress(raw).decode("utf-8") if args.packages_file.name.endswith(".gz") else raw.decode("utf-8")
        versions = published_versions(parse_packages(text))
        stamp = parse_stamp(args.stamp_file.read_text(encoding="utf-8")) if args.stamp_file else None
    else:
        try:
            versions, stamp = fetch_published(args.base_url)
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"ERRO: não foi possível acessar {args.base_url}: {exc}", file=sys.stderr)
            return 1

    if args.no_stamp:
        stamp = {"REIMS_COMMIT": expected_commit}

    ok, problems = evaluate(versions, expected_commit, stamp)
    if ok:
        print(f"✓ Repositório publicado está atualizado com o commit {expected_commit}.")
        return 0

    print(f"✗ Repositório publicado DESATUALIZADO (commit atual {expected_commit}):", file=sys.stderr)
    for problem in problems:
        print(f"  - {problem}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

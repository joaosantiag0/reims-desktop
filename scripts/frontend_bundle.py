#!/usr/bin/env python3
"""Source fingerprint for the reims-web React bundle.

The Vite build emits hashed bundles into
``reims-web/src/reims_web/static/assets``. Two builds of identical sources must
produce identical hashes, but Vite's content hashes also depend on toolchain
versions, and CI checkouts give every file the same mtime -- so mtime/filename
comparisons are unreliable. Instead we record a stable fingerprint of the
*inputs* that feed the bundle in ``static/.build-source-hash``. ``check``
recomputes it and fails when the committed bundle was built from different
sources (i.e. the shipped bundle is stale).

Usage:
  python3 scripts/frontend_bundle.py write   # after `npm run build`
  python3 scripts/frontend_bundle.py check   # CI/test guard
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from typing import Iterator, List

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "reims-web" / "frontend"
STATIC_DIR = REPO_ROOT / "reims-web" / "src" / "reims_web" / "static"
HASH_FILE = STATIC_DIR / ".build-source-hash"

# Diretórios de fonte cujo conteúdo inteiro entra no bundle.
SOURCE_DIRS: tuple[str, ...] = ("src", "public")
# Arquivos de configuração na raiz do frontend.
SOURCE_FILES: tuple[str, ...] = (
    "index.html",
    "package.json",
    "package-lock.json",
    "vite.config.ts",
    "tsconfig.json",
    "tsconfig.node.json",
    "tsconfig.app.json",
)
# Artefatos derivados/transitórios que não devem influenciar o fingerprint.
IGNORED_NAMES = {"tsconfig.tsbuildinfo"}


def _iter_dir_files(directory: Path) -> Iterator[Path]:
    if not directory.is_dir():
        return
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(FRONTEND_DIR).parts
        if any(part in ("node_modules", "dist") for part in rel_parts):
            continue
        if path.name in IGNORED_NAMES:
            continue
        yield path


def source_files() -> List[Path]:
    """Returns the frontend source files, deterministically ordered by path."""
    files: dict[str, Path] = {}
    for dir_name in SOURCE_DIRS:
        for path in _iter_dir_files(FRONTEND_DIR / dir_name):
            files[path.relative_to(FRONTEND_DIR).as_posix()] = path
    for name in SOURCE_FILES:
        path = FRONTEND_DIR / name
        if path.is_file() and path.name not in IGNORED_NAMES:
            files[path.relative_to(FRONTEND_DIR).as_posix()] = path
    return [files[key] for key in sorted(files)]


def compute_source_hash() -> str:
    """Returns a SHA-256 fingerprint of the frontend sources (path + content)."""
    digest = hashlib.sha256()
    for path in source_files():
        rel = path.relative_to(FRONTEND_DIR).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def write_hash() -> str:
    value = compute_source_hash()
    HASH_FILE.parent.mkdir(parents=True, exist_ok=True)
    HASH_FILE.write_text(value + "\n", encoding="utf-8")
    return value


def read_hash() -> str | None:
    if not HASH_FILE.is_file():
        return None
    return HASH_FILE.read_text(encoding="utf-8").strip() or None


def check() -> tuple[bool, str]:
    expected = compute_source_hash()
    recorded = read_hash()
    if recorded is None:
        return False, (
            f"Fingerprint ausente: {HASH_FILE.relative_to(REPO_ROOT)} não existe. "
            "Reconstrua o frontend (npm run build) e regenere o fingerprint."
        )
    if recorded != expected:
        return False, (
            "Bundle React desatualizado: o fingerprint das fontes "
            f"({expected[:12]}) difere do registrado ({recorded[:12]}). "
            "Rode `npm run build` em reims-web/frontend (ou "
            "packaging/scripts/build_web_deb.sh) e commit o resultado."
        )
    return True, f"Bundle React sincronizado com as fontes ({expected[:12]})."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Frontend bundle source fingerprint")
    parser.add_argument("action", choices=["write", "check", "hash"])
    args = parser.parse_args(argv)

    if args.action == "write":
        print(write_hash())
        return 0
    if args.action == "hash":
        print(compute_source_hash())
        return 0
    ok, message = check()
    print(message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

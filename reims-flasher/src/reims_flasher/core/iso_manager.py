"""ISO discovery, download (with resume), and SHA-256 verification."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from reims_flasher.core.models import FlashProgress, FlashStage, IsoRelease

logger = logging.getLogger(__name__)

DEFAULT_GITHUB_REPO = "joaosantiag0/reims-desktop"
# Site próprio (nginx + Traefik): serve as ISOs que não cabem no limite de 2 GiB
# por asset do GitHub Releases, como o remaster do Lubuntu.
DEFAULT_ISO_SITE_URL = "https://reims-desktop.stageapps.com.br"
CHUNK_SIZE = 1024 * 1024  # 1 MiB

# GitHub's unauthenticated API allows 60 requests/hour per IP; a fresh cache keeps
# repeated app launches from burning that quota (and breaking "fetch releases").
RELEASES_CACHE_TTL_SECONDS = 60 * 60


def _default_cache_file() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "reims-flasher" / "releases.json"


def _default_manifest_cache_file() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "reims-flasher" / "site-manifest.json"


def _ssl_context() -> ssl.SSLContext:
    """HTTPS context with a CA bundle.

    Python on macOS does not use the system keychain, so urllib fails every
    GitHub request with CERTIFICATE_VERIFY_FAILED unless a bundle is provided.
    certifi ships the Mozilla bundle on every platform.
    """
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


class IsoManager:
    """Manages fetching, downloading, and verifying ISO images."""

    def __init__(
        self,
        repo: Optional[str] = None,
        cache_file: Optional[Path] = None,
        site_url: Optional[str] = None,
        manifest_cache_file: Optional[Path] = None,
    ) -> None:
        self.repo = repo or os.environ.get("REIMS_GITHUB_REPO", DEFAULT_GITHUB_REPO)
        self.cache_file = cache_file or _default_cache_file()
        self.site_url = (
            site_url if site_url is not None else os.environ.get("REIMS_ISO_SITE_URL", DEFAULT_ISO_SITE_URL)
        ).rstrip("/")
        self.manifest_cache_file = manifest_cache_file or _default_manifest_cache_file()
        self.ssl_context = _ssl_context()
        # True when the last fetch had to use the on-disk cache; lets the UI say so.
        self.last_fetch_from_cache = False
        # True when the GitHub list came from cache AND the site complemented it.
        self.last_site_from_cache = False

    def fetch_releases(
        self,
        timeout: float = 10.0,
        force_refresh: bool = False,
    ) -> List[IsoRelease]:
        """Fetch available ISOs from GitHub Releases plus the Reims download site.

        GitHub is the primary list (cached on disk); the site's manifest adds the
        ISOs that cannot live in Releases (Lubuntu remaster, > 2 GiB) and is
        merged without duplicating a version already returned by GitHub. A site
        failure never hides the GitHub results.
        """
        github = self._fetch_github_releases(timeout=timeout, force_refresh=force_refresh)
        if not self.site_url:
            return github
        try:
            site = self.fetch_manifest(timeout=timeout, force_refresh=force_refresh)
        except Exception as exc:  # site fora do ar não pode esconder as ISOs do GitHub
            logger.warning("Could not fetch %s/manifest.json: %s", self.site_url, exc)
            return github
        return self.merge_releases(github, site)

    def _fetch_github_releases(
        self,
        timeout: float = 10.0,
        force_refresh: bool = False,
    ) -> List[IsoRelease]:
        """Fetch available ISO releases from GitHub Releases API.

        A fresh on-disk cache is used without touching the network; on any failure
        a (possibly stale) cache is used instead of leaving the user with nothing.
        """
        if os.environ.get("REIMS_FLASHER_MOCK") == "1":
            self.last_fetch_from_cache = False
            return [
                IsoRelease(
                    tag_name="v0.1.0",
                    name="Reims Desktop 0.1.0 (Mock)",
                    asset_name="reims-desktop-0.1.0-amd64.iso",
                    download_url="https://example.invalid/reims-desktop-0.1.0-amd64.iso",
                    size_bytes=2 * 1024 * 1024 * 1024,
                    expected_sha256="0" * 64,
                    published_at="2026-11-28T00:00:00Z",
                )
            ]

        if not force_refresh:
            cached = self._read_cache(max_age=RELEASES_CACHE_TTL_SECONDS)
            if cached is not None:
                logger.debug("Using cached release list from %s", self.cache_file)
                self.last_fetch_from_cache = True
                return self.parse_releases_json(cached)

        url = f"https://api.github.com/repos/{self.repo}/releases"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "reims-flasher/0.1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self.ssl_context) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            logger.error("Failed to fetch releases from %s: %s", url, exc)
            cached = self._read_cache()
            if cached is not None:
                logger.warning("Serving cached releases after HTTP failure")
                self.last_fetch_from_cache = True
                return self.parse_releases_json(cached)
            raise RuntimeError(self._describe_http_error(exc)) from exc
        except Exception as exc:
            logger.error("Failed to fetch releases from %s: %s", url, exc)
            cached = self._read_cache()
            if cached is not None:
                logger.warning("Serving cached releases after network failure")
                self.last_fetch_from_cache = True
                return self.parse_releases_json(cached)
            raise RuntimeError(f"Failed to fetch releases: {exc}") from exc

        self._write_cache(payload)
        self.last_fetch_from_cache = False
        return self.parse_releases_json(payload)

    @staticmethod
    def _describe_http_error(exc: urllib.error.HTTPError) -> str:
        headers = exc.headers or {}
        remaining = headers.get("X-RateLimit-Remaining")
        reset = headers.get("X-RateLimit-Reset")
        if exc.code == 403 and remaining == "0":
            message = (
                "GitHub API rate limit reached: unauthenticated requests are limited "
                "to 60 per hour"
            )
            if reset and str(reset).isdigit():
                when = time.strftime("%H:%M", time.localtime(int(reset)))
                message = f"{message}; it resets at {when}"
            return f"{message}. Try again later or pick a local ISO."
        return f"Failed to fetch releases: HTTP {exc.code} {exc.reason}"

    def _read_cache(self, max_age: Optional[float] = None) -> Optional[List[Any]]:
        try:
            data = json.loads(self.cache_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or data.get("repo") != self.repo:
            return None
        payload = data.get("releases")
        fetched_at = data.get("fetched_at")
        if not isinstance(payload, list) or not isinstance(fetched_at, (int, float)):
            return None
        if max_age is not None and time.time() - float(fetched_at) > max_age:
            return None
        return payload

    def _write_cache(self, payload: Any) -> None:
        if not isinstance(payload, list):
            return
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = self.cache_file.with_suffix(".tmp")
            tmp_file.write_text(
                json.dumps(
                    {"repo": self.repo, "fetched_at": int(time.time()), "releases": payload}
                ),
                encoding="utf-8",
            )
            os.replace(tmp_file, self.cache_file)
        except OSError as exc:
            logger.warning("Could not write releases cache %s: %s", self.cache_file, exc)

    def fetch_manifest(
        self,
        timeout: float = 10.0,
        force_refresh: bool = False,
    ) -> List[IsoRelease]:
        """Fetch the ISO catalog from the Reims download site (manifest.json).

        The manifest lists every ISO the site serves, including the ones too big
        for a GitHub Release asset. A stale on-disk copy is used when the site is
        unreachable, and the caller decides what to do with failures.
        """
        if not self.site_url:
            return []
        if not force_refresh:
            cached = self._read_manifest_cache(max_age=RELEASES_CACHE_TTL_SECONDS)
            if cached is not None:
                self.last_site_from_cache = True
                return self.parse_manifest_json(cached, base_url=self.site_url)

        url = f"{self.site_url}/manifest.json"
        req = urllib.request.Request(
            url, headers={"User-Agent": "reims-flasher/0.1.0", "Cache-Control": "no-cache"}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self.ssl_context) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception:
            cached = self._read_manifest_cache()
            if cached is not None:
                logger.warning("Serving cached site manifest after failure (%s)", url)
                self.last_site_from_cache = True
                return self.parse_manifest_json(cached, base_url=self.site_url)
            raise

        self._write_manifest_cache(payload)
        self.last_site_from_cache = False
        return self.parse_manifest_json(payload, base_url=self.site_url)

    @staticmethod
    def parse_manifest_json(payload: Any, base_url: str = "") -> List[IsoRelease]:
        """Parse the ISO site manifest ({"generated_at": ..., "isos": [...]})."""
        if not isinstance(payload, dict):
            return []
        items = payload.get("isos")
        if not isinstance(items, list):
            return []

        releases: List[IsoRelease] = []
        base = base_url.rstrip("/") + "/" if base_url else ""
        for item in items:
            if not isinstance(item, dict):
                continue
            asset_name = str(item.get("name") or "")
            url = str(item.get("url") or "")
            if not asset_name.lower().endswith((".iso", ".img")) or not url:
                continue
            if base:
                url = urllib.parse.urljoin(base, url)

            sha = str(item.get("sha256") or "").strip().lower()
            expected_sha = sha if IsoManager.parse_sha256_text(sha) else None
            try:
                size_bytes = int(item.get("size") or 0)
            except (TypeError, ValueError):
                size_bytes = 0

            version = str(item.get("version") or "")
            releases.append(
                IsoRelease(
                    tag_name=version,
                    name=str(item.get("label") or version or asset_name),
                    asset_name=asset_name,
                    download_url=url,
                    size_bytes=size_bytes,
                    expected_sha256=expected_sha,
                    published_at=str(item.get("published_at") or ""),
                    flavor=str(item.get("flavor") or ""),
                )
            )
        return releases

    @staticmethod
    def _release_key(release: IsoRelease) -> tuple[str, str]:
        """Version + flavor, so the same release from two sources dedupes."""
        version = release.tag_name.strip().lower()
        if version.startswith("v"):
            version = version[1:]
        flavor = release.flavor.lower() or (
            "lubuntu" if "lubuntu" in release.asset_name.lower() else "minimal"
        )
        return version, flavor

    @classmethod
    def merge_releases(
        cls, primary: Iterable[IsoRelease], extra: Iterable[IsoRelease]
    ) -> List[IsoRelease]:
        """Append site-only ISOs and fill in checksums from the site manifest.

        The GitHub asset stays the download source (CDN, and it exists even when
        the site is down), but the manifest gives us the SHA-256 that Releases
        don't always publish — the flasher can then verify every download.
        """
        site_by_key = {cls._release_key(release): release for release in extra}

        merged: List[IsoRelease] = []
        for release in primary:
            match = site_by_key.get(cls._release_key(release))
            if match is not None and match.expected_sha256 and not release.expected_sha256:
                release = dataclasses.replace(release, expected_sha256=match.expected_sha256)
            merged.append(release)

        seen = {cls._release_key(release) for release in merged}
        for release in extra:
            key = cls._release_key(release)
            if key in seen:
                continue
            seen.add(key)
            merged.append(release)
        merged.sort(key=lambda release: release.published_at, reverse=True)
        return merged

    def _read_manifest_cache(self, max_age: Optional[float] = None) -> Optional[Any]:
        try:
            data = json.loads(self.manifest_cache_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict) or data.get("site_url") != self.site_url:
            return None
        payload = data.get("manifest")
        fetched_at = data.get("fetched_at")
        if not isinstance(payload, dict) or not isinstance(fetched_at, (int, float)):
            return None
        if max_age is not None and time.time() - float(fetched_at) > max_age:
            return None
        return payload

    def _write_manifest_cache(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        try:
            self.manifest_cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_file = self.manifest_cache_file.with_suffix(".tmp")
            tmp_file.write_text(
                json.dumps(
                    {
                        "site_url": self.site_url,
                        "fetched_at": int(time.time()),
                        "manifest": payload,
                    }
                ),
                encoding="utf-8",
            )
            os.replace(tmp_file, self.manifest_cache_file)
        except OSError as exc:
            logger.warning(
                "Could not write site manifest cache %s: %s", self.manifest_cache_file, exc
            )

    @staticmethod
    def parse_releases_json(payload: Any) -> List[IsoRelease]:
        """Parse GitHub releases JSON list into IsoRelease entries."""
        if not isinstance(payload, list):
            return []

        releases: List[IsoRelease] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            assets = item.get("assets") or []
            if not isinstance(assets, list):
                continue

            sha_map: dict[str, str] = {}
            for asset in assets:
                name = str(asset.get("name", ""))
                dl = str(asset.get("browser_download_url", ""))
                if name.endswith(".sha256") and dl:
                    base_name = name[: -len(".sha256")]
                    sha_map[base_name] = dl

            for asset in assets:
                name = str(asset.get("name", ""))
                if not name.lower().endswith((".iso", ".img")):
                    continue
                dl = str(asset.get("browser_download_url", ""))
                if not dl:
                    continue
                releases.append(
                    IsoRelease(
                        tag_name=str(item.get("tag_name", "")),
                        name=str(item.get("name") or item.get("tag_name") or name),
                        asset_name=name,
                        download_url=dl,
                        size_bytes=int(asset.get("size", 0) or 0),
                        sha256_url=sha_map.get(name),
                        published_at=str(item.get("published_at", "")),
                    )
                )
        return releases

    @staticmethod
    def compute_sha256(
        file_path: Path,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> str:
        """Compute SHA-256 hex digest of a local file."""
        total = file_path.stat().st_size
        hasher = hashlib.sha256()
        done = 0
        with open(file_path, "rb") as f:
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
                done += len(chunk)
                if progress_cb:
                    progress_cb(done, total)
        return hasher.hexdigest()

    @staticmethod
    def parse_sha256_text(text: str) -> Optional[str]:
        """Extract a 64-char hex SHA-256 digest from a .sha256 checksum file."""
        for token in text.strip().split():
            cleaned = token.strip().lower()
            if len(cleaned) == 64 and all(c in "0123456789abcdef" for c in cleaned):
                return cleaned
        return None

    def fetch_expected_sha256(self, sha256_url: str, timeout: float = 10.0) -> Optional[str]:
        """Download and parse a .sha256 sidecar file."""
        req = urllib.request.Request(sha256_url, headers={"User-Agent": "reims-flasher/0.1.0"})
        with urllib.request.urlopen(req, timeout=timeout, context=self.ssl_context) as resp:
            content = resp.read().decode("utf-8", errors="replace")
        return self.parse_sha256_text(content)

    def download_iso(
        self,
        release: IsoRelease,
        dest_dir: Path,
        progress_cb: Optional[Callable[[FlashProgress], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        timeout: float = 30.0,
    ) -> tuple[Path, str]:
        """Download an ISO release with HTTP Range resume support and SHA-256 verification."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        final_path = dest_dir / release.asset_name
        part_path = dest_dir / f"{release.asset_name}.part"

        expected_sha = release.expected_sha256
        if not expected_sha and release.sha256_url:
            try:
                expected_sha = self.fetch_expected_sha256(release.sha256_url, timeout=timeout)
            except Exception as exc:
                logger.warning("Could not fetch .sha256 sidecar (%s): %s", release.sha256_url, exc)

        existing_bytes = part_path.stat().st_size if part_path.exists() else 0
        headers = {"User-Agent": "reims-flasher/0.1.0"}
        if existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"

        req = urllib.request.Request(release.download_url, headers=headers)
        try:
            resp = urllib.request.urlopen(req, timeout=timeout, context=self.ssl_context)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and existing_bytes > 0:
                # Range not satisfiable; restart cleanly
                part_path.unlink(missing_ok=True)
                existing_bytes = 0
                req = urllib.request.Request(
                    release.download_url, headers={"User-Agent": "reims-flasher/0.1.0"}
                )
                resp = urllib.request.urlopen(req, timeout=timeout, context=self.ssl_context)
            else:
                raise RuntimeError(f"HTTP error downloading ISO: {exc.code} {exc.reason}") from exc

        with resp:
            status = getattr(resp, "status", 200)
            resuming = status == 206 and existing_bytes > 0
            mode = "ab" if resuming else "wb"
            bytes_done = existing_bytes if resuming else 0

            content_len = resp.headers.get("Content-Length")
            total_bytes = (
                bytes_done + int(content_len)
                if content_len and content_len.isdigit()
                else release.size_bytes
            )

            start_t = time.monotonic()
            session_bytes = 0
            with open(part_path, mode) as out_f:
                while True:
                    if cancel_check and cancel_check():
                        raise RuntimeError("Download cancelled by user")
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    bytes_done += len(chunk)
                    session_bytes += len(chunk)
                    elapsed = max(0.001, time.monotonic() - start_t)
                    if progress_cb:
                        progress_cb(
                            FlashProgress(
                                stage=FlashStage.DOWNLOADING,
                                bytes_done=bytes_done,
                                bytes_total=max(total_bytes, bytes_done),
                                speed_bps=session_bytes / elapsed,
                            )
                        )

        part_path.replace(final_path)

        if progress_cb:
            progress_cb(
                FlashProgress(
                    stage=FlashStage.VERIFYING_DOWNLOAD,
                    bytes_done=0,
                    bytes_total=final_path.stat().st_size,
                )
            )

        actual_sha = self.compute_sha256(final_path)
        if expected_sha and actual_sha.lower() != expected_sha.lower():
            raise RuntimeError(
                f"SHA-256 mismatch for {final_path.name}: expected {expected_sha}, got {actual_sha}"
            )

        return final_path, actual_sha

    @staticmethod
    def validate_local_iso(iso_path: Path) -> tuple[int, str]:
        """Validate a local ISO/IMG file exists and return (size_bytes, sha256)."""
        if not iso_path.exists() or not iso_path.is_file():
            raise FileNotFoundError(f"ISO file not found: {iso_path}")
        size = iso_path.stat().st_size
        if size == 0:
            raise ValueError(f"ISO file is empty: {iso_path}")
        digest = IsoManager.compute_sha256(iso_path)
        return size, digest

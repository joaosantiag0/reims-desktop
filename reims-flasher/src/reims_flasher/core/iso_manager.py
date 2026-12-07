"""ISO discovery, download (with resume), and SHA-256 verification."""
from __future__ import annotations

import dataclasses
import hashlib
import http.client
import json
import logging
import os
import queue
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from reims_flasher.core.models import FlashProgress, FlashStage, IsoRelease

logger = logging.getLogger(__name__)

DEFAULT_GITHUB_REPO = "joaosantiag0/reims-desktop"
# Site próprio (nginx + Traefik): serve as ISOs que não cabem no limite de 2 GiB
# por asset do GitHub Releases, como o remaster do Lubuntu.
DEFAULT_ISO_SITE_URL = "https://reims-desktop.stageapps.com.br"
CHUNK_SIZE = 1024 * 1024  # 1 MiB

# Segmentated download: one TCP connection cannot fill a high-RTT link (a ~130 Mbit/s
# path with 0.2 s RTT and 0.1% loss caps at well under 1 MB/s per stream), so the ISO
# is fetched through several parallel Range requests and stitched together in place.
# Measured against a high-latency mirror: 1 stream 0.02 MB/s, 8 -> 2.5, 16 -> 3.3,
# 24 -> 3.9, 32 -> 5.4 MB/s; beyond ~32 the link (not the connection count) is the
# limit, so that is the default. Override with REIMS_FLASHER_DOWNLOAD_CONNECTIONS.
DOWNLOAD_CONNECTIONS = 32
DOWNLOAD_SEGMENT_SIZE = 16 * 1024 * 1024  # 16 MiB per segment
# Below this size the overhead of extra connections is not worth it.
DOWNLOAD_PARALLEL_MIN_BYTES = 32 * 1024 * 1024

# GitHub's unauthenticated API allows 60 requests/hour per IP; a fresh cache keeps
# repeated app launches from burning that quota (and breaking "fetch releases").
RELEASES_CACHE_TTL_SECONDS = 60 * 60


def _default_cache_file() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "reims-flasher" / "releases.json"


def _default_manifest_cache_file() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "reims-flasher" / "site-manifest.json"


class _RangeUnsupported(RuntimeError):
    """Raised when a server answers a Range request with the full body (status 200)."""


def _segment_ranges(total_bytes: int, segment_size: int) -> List[Tuple[int, int]]:
    """Split ``[0, total_bytes)`` into inclusive ``(start, end)`` ranges."""
    if total_bytes <= 0:
        return []
    ranges: List[Tuple[int, int]] = []
    start = 0
    while start < total_bytes:
        end = min(start + segment_size, total_bytes) - 1
        ranges.append((start, end))
        start = end + 1
    return ranges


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
        # Guards the atomic writes of download state (segment workers share it).
        self._state_lock = threading.Lock()
        # State files already reported as unwritable, so a broken temp dir logs once.
        self._state_warned: set[str] = set()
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
        connections: Optional[int] = None,
    ) -> tuple[Path, str]:
        """Download an ISO release with HTTP Range resume support and SHA-256 verification.

        Large images are fetched through several parallel Range requests
        (`_download_segmented`), because a single TCP stream cannot saturate a
        high-latency link. Servers that ignore Range fall back to one stream.
        """
        dest_dir.mkdir(parents=True, exist_ok=True)
        final_path = dest_dir / release.asset_name
        part_path = dest_dir / f"{release.asset_name}.part"

        expected_sha = release.expected_sha256
        if not expected_sha and release.sha256_url:
            try:
                expected_sha = self.fetch_expected_sha256(release.sha256_url, timeout=timeout)
            except Exception as exc:
                logger.warning("Could not fetch .sha256 sidecar (%s): %s", release.sha256_url, exc)

        workers = self._resolve_connections(connections)
        total_bytes = release.size_bytes
        if total_bytes <= 0:
            total_bytes = self._probe_total_bytes(release.download_url, timeout=timeout)

        used_segments = False
        if workers > 1 and total_bytes >= DOWNLOAD_PARALLEL_MIN_BYTES:
            used_segments = self._download_segmented(
                release,
                part_path,
                total_bytes,
                progress_cb=progress_cb,
                cancel_check=cancel_check,
                timeout=timeout,
                connections=workers,
            )

        if not used_segments:
            self._download_stream(
                release,
                part_path,
                progress_cb=progress_cb,
                cancel_check=cancel_check,
                timeout=timeout,
                total_bytes=total_bytes,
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
    def _resolve_connections(connections: Optional[int]) -> int:
        """Parallel HTTP range requests to use (0/1 disables segmentation)."""
        if connections is None:
            raw = os.environ.get("REIMS_FLASHER_DOWNLOAD_CONNECTIONS")
            if raw:
                try:
                    connections = int(raw)
                except ValueError:
                    connections = None
        if connections is None:
            return DOWNLOAD_CONNECTIONS
        return max(1, min(int(connections), 32))

    @staticmethod
    def _state_path(part_path: Path) -> Path:
        return part_path.with_name(f"{part_path.name}.json")

    def _probe_total_bytes(self, url: str, timeout: float = 30.0) -> int:
        """Ask the server for the object size when the catalog did not provide it."""
        req = urllib.request.Request(
            url, headers={"User-Agent": "reims-flasher/0.1.0", "Range": "bytes=0-0"}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self.ssl_context) as resp:
                content_range = resp.headers.get("Content-Range") or ""
                if "/" in content_range:
                    tail = content_range.rsplit("/", 1)[1].strip()
                    if tail.isdigit():
                        return int(tail)
                length = resp.headers.get("Content-Length")
                if length and str(length).isdigit():
                    return int(length)
        except Exception as exc:
            logger.warning("Could not probe size of %s: %s", url, exc)
        return 0

    def _download_stream(
        self,
        release: IsoRelease,
        part_path: Path,
        progress_cb: Optional[Callable[[FlashProgress], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        timeout: float = 30.0,
        total_bytes: int = 0,
    ) -> None:
        """Single-connection download (fallback, and the whole path for small files)."""
        existing_bytes = part_path.stat().st_size if part_path.exists() else 0
        # A partially written sparse file from a segmented run cannot be resumed here.
        state_path = self._state_path(part_path)
        if state_path.exists():
            state_path.unlink(missing_ok=True)
            part_path.unlink(missing_ok=True)
            existing_bytes = 0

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
            expected_total = (
                bytes_done + int(content_len)
                if content_len and content_len.isdigit()
                else total_bytes or release.size_bytes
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
                                bytes_total=max(expected_total, bytes_done),
                                speed_bps=session_bytes / elapsed,
                            )
                        )

    def _download_segmented(
        self,
        release: IsoRelease,
        part_path: Path,
        total_bytes: int,
        progress_cb: Optional[Callable[[FlashProgress], None]],
        cancel_check: Optional[Callable[[], bool]],
        timeout: float,
        connections: int,
    ) -> bool:
        """Fetch `total_bytes` through parallel Range requests, in place.

        Returns False when the server ignores Range, so the caller can fall back to
        a single stream (the partially allocated file is discarded first).

        Resume safety: the arrived segments are recorded in a ``<part>.json``
        sidecar, and because the ``.part`` is pre-allocated (sparse), the file size
        says nothing about progress. A segment counts as done only once it is
        complete and fsynced, so an interrupted run never leaves silent holes.
        """
        segment_size = DOWNLOAD_SEGMENT_SIZE
        segments = _segment_ranges(total_bytes, segment_size)
        state_path = self._state_path(part_path)

        state = self._load_state(state_path, release.download_url, total_bytes, segment_size)
        completed: set[int] = set(state["completed"]) if state else set()
        partial: Dict[int, int] = dict(state["partial"]) if state else {}
        existing = part_path.stat().st_size if part_path.exists() else 0

        if state is not None:
            # Our own sidecar: the file holds sparse holes, so only what the state
            # records may be trusted. Never infer progress from the file size.
            pass
        elif 0 < existing < total_bytes:
            # No sidecar: a `.part` from the single-stream downloader, which always
            # wrote a contiguous prefix. Keep the segments it fully covers.
            covered = min(existing // segment_size, len(segments))
            completed = set(range(covered))
        elif existing >= total_bytes:
            # Full size without a sidecar can only be a stale/foreign file.
            logger.warning("Discarding %s: full size but no download state", part_path)
            part_path.unlink(missing_ok=True)
            existing = 0

        if not part_path.exists():
            part_path.touch()
        with open(part_path, "r+b") as handle:
            handle.truncate(total_bytes)

        pending = [index for index in range(len(segments)) if index not in completed]
        if not pending:
            state_path.unlink(missing_ok=True)
            return True

        lock = threading.Lock()
        progress_lock = threading.Lock()
        stop = threading.Event()
        errors: List[BaseException] = []
        # Bytes already on disk from a previous run count as progress right away, so a
        # resumed download does not appear to restart from zero in the UI.
        segment_progress: Dict[int, int] = {index: written for index, written in partial.items()}
        completed_bytes = sum(segments[i][1] - segments[i][0] + 1 for i in completed)
        # Bytes kept from a previous run count towards the current progress.
        start_bytes = completed_bytes + sum(partial.values())
        start_t = time.monotonic()
        save_lock = threading.Lock()
        last_save = [0.0]

        # Write the sidecar immediately: from here on the .part is sparse, so a
        # crash must leave proof that file size is not download progress.
        self._save_state(
            state_path, release.download_url, total_bytes, segment_size, completed, partial
        )

        work: "queue.Queue[int]" = queue.Queue()
        for index in pending:
            work.put(index)

        def save_state(force: bool = False) -> None:
            """Persist progress so an interrupted run resumes instead of restarting."""
            now = time.monotonic()
            with save_lock:
                if not force and now - last_save[0] < 1.0:
                    return
                last_save[0] = now
                with lock:
                    done_snapshot = set(completed)
                    partial_snapshot = dict(partial)
                self._save_state(
                    state_path,
                    release.download_url,
                    total_bytes,
                    segment_size,
                    done_snapshot,
                    partial_snapshot,
                )

        def emit(done: int, now: float) -> None:
            """Publish one progress event; serialised so callers see a sane order."""
            if progress_cb is None:
                return
            elapsed = max(0.001, now - start_t)
            event = FlashProgress(
                stage=FlashStage.DOWNLOADING,
                bytes_done=done,
                bytes_total=max(total_bytes, done),
                speed_bps=max(0, done - start_bytes) / elapsed,
            )
            with progress_lock:
                progress_cb(event)

        # Announce the resumed position immediately (bytes already on disk).
        emit(start_bytes, start_t)

        def report(index: int, written: int) -> None:
            if progress_cb is None:
                return
            with lock:
                segment_progress[index] = written
                done = completed_bytes + sum(segment_progress.values())
            emit(done, time.monotonic())

        def remember_partial(index: int, written: int) -> None:
            with lock:
                partial[index] = written
            save_state()

        def worker() -> None:
            while not stop.is_set():
                try:
                    index = work.get_nowait()
                except queue.Empty:
                    return
                start, end = segments[index]
                already = partial.get(index, 0)
                try:
                    self._fetch_range_to_file(
                        release.download_url,
                        start + already,
                        end,
                        part_path,
                        lambda written, i=index, base=already: report(i, base + written),
                        cancel_check,
                        timeout,
                        start_offset=already,
                        on_progress=lambda written, i=index, base=already: remember_partial(
                            i, base + written
                        ),
                    )
                except _RangeUnsupported:
                    errors.append(_RangeUnsupported())
                    stop.set()
                    return
                except BaseException as exc:  # noqa: BLE001 - surfaced to the caller
                    errors.append(exc)
                    stop.set()
                    return
                with lock:
                    completed.add(index)
                    partial.pop(index, None)
                    segment_progress.pop(index, None)
                    done = sum(segments[i][1] - segments[i][0] + 1 for i in completed)
                emit(done, time.monotonic())
                save_state(force=True)

        threads = [
            threading.Thread(target=worker, name=f"reims-download-{i}", daemon=True)
            for i in range(min(connections, len(pending)))
        ]
        for thread in threads:
            thread.start()
        try:
            for thread in threads:
                while thread.is_alive():
                    thread.join(timeout=0.2)
        except BaseException:
            stop.set()
            for thread in threads:
                thread.join(timeout=5.0)
            save_state(force=True)
            raise

        if errors:
            save_state(force=True)
            first_error = errors[0]
            if isinstance(first_error, _RangeUnsupported):
                state_path.unlink(missing_ok=True)
                part_path.unlink(missing_ok=True)
                logger.warning(
                    "Server ignores HTTP Range for %s; falling back to one connection",
                    release.download_url,
                )
                return False
            # Keep the original message: a user cancellation must still read as such.
            raise first_error

        state_path.unlink(missing_ok=True)
        return True

    def _fetch_range_to_file(
        self,
        url: str,
        start: int,
        end: int,
        part_path: Path,
        report: Callable[[int], None],
        cancel_check: Optional[Callable[[], bool]],
        timeout: float,
        retries: int = 3,
        start_offset: int = 0,
        on_progress: Optional[Callable[[int], None]] = None,
    ) -> None:
        """Download bytes[start..end] into `part_path`, retrying a failed segment.

        ``start_offset`` is the number of bytes of this segment already on disk from
        an earlier, interrupted run; `report`/`on_progress` receive the segment-local
        progress including that prefix.
        """
        expected = end - start + 1
        last_error: Optional[BaseException] = None

        for attempt in range(retries):
            if cancel_check and cancel_check():
                raise RuntimeError("Download cancelled by user")
            report(start_offset)
            written = 0
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": "reims-flasher/0.1.0",
                        "Range": f"bytes={start}-{end}",
                    },
                )
                with urllib.request.urlopen(req, timeout=timeout, context=self.ssl_context) as resp:
                    if getattr(resp, "status", 200) != 206:
                        raise _RangeUnsupported()
                    with open(part_path, "r+b") as out_f:
                        out_f.seek(start)
                        while written < expected:
                            if cancel_check and cancel_check():
                                raise RuntimeError("Download cancelled by user")
                            chunk = resp.read(min(CHUNK_SIZE, expected - written))
                            if not chunk:
                                break
                            out_f.write(chunk)
                            written += len(chunk)
                            report(start_offset + written)
                            if on_progress is not None:
                                on_progress(start_offset + written)
                if written != expected:
                    raise IOError(
                        f"short range read: got {written} of {expected} bytes "
                        f"({start}-{end})"
                    )
                # Durability before the caller records the segment as complete.
                with open(part_path, "r+b") as out_f:
                    os.fsync(out_f.fileno())
                return
            except (_RangeUnsupported, RuntimeError):
                raise
            except (OSError, http.client.HTTPException) as exc:
                last_error = exc
                if attempt + 1 < retries:
                    time.sleep(0.5 * (attempt + 1))

        raise RuntimeError(f"Could not download bytes {start}-{end}: {last_error}") from last_error

    def _load_state(
        self, state_path: Path, url: str, total_bytes: int, segment_size: int
    ) -> Optional[Dict[str, Any]]:
        """Read the resume sidecar, or None when it is missing or for another file.

        A sidecar marks the `.part` as sparse: progress may only come from its
        ``completed``/``partial`` maps, never from the file size.
        """
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        if (
            data.get("url") != url
            or data.get("total") != total_bytes
            or data.get("segment_size") != segment_size
        ):
            return None
        count = len(_segment_ranges(total_bytes, segment_size))
        offsets = segment_size
        completed_raw = data.get("completed")
        completed = {
            int(index)
            for index in (completed_raw if isinstance(completed_raw, list) else [])
            if isinstance(index, int) and 0 <= index < count
        }
        partial: Dict[int, int] = {}
        partial_raw = data.get("partial")
        if isinstance(partial_raw, dict):
            for key, value in partial_raw.items():
                try:
                    index = int(key)
                    written = int(value)
                except (TypeError, ValueError):
                    continue
                if index in completed or not (0 <= index < count):
                    continue
                if 0 < written <= offsets:
                    partial[index] = written
        return {"completed": sorted(completed), "partial": partial}

    def _save_state(
        self,
        state_path: Path,
        url: str,
        total_bytes: int,
        segment_size: int,
        completed: Iterable[int],
        partial: Optional[Dict[int, int]] = None,
    ) -> None:
        payload = {
            "url": url,
            "total": total_bytes,
            "segment_size": segment_size,
            "completed": sorted(int(index) for index in completed),
            "partial": {str(index): int(written) for index, written in (partial or {}).items()},
        }
        # Segment workers may finish at the same instant: unique temp names plus a
        # lock keep the last atomic replace readable instead of racing on one file.
        with self._state_lock:
            tmp_file = state_path.with_name(
                f".{state_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                tmp_file.write_text(json.dumps(payload), encoding="utf-8")
                os.replace(tmp_file, state_path)
                self._state_warned.discard(str(state_path))
            except OSError as exc:
                # State is an optimisation: a flaky cache/temp dir must not spam the
                # log once per chunk while the download itself is still fine.
                if str(state_path) not in self._state_warned:
                    self._state_warned.add(str(state_path))
                    logger.warning("Could not persist download state %s: %s", state_path, exc)
                try:
                    tmp_file.unlink(missing_ok=True)
                except OSError:
                    pass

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

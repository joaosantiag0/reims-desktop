"""Tests for ISO release parsing, local validation, and HTTP download/SHA-256."""
from __future__ import annotations

import email.message
import hashlib
import json
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from reims_flasher.core.iso_manager import IsoManager
from reims_flasher.core.models import IsoRelease


def test_parse_releases_json_filters_iso_and_pairs_sha256() -> None:
    payload = [
        {
            "tag_name": "v0.2.0",
            "name": "Reims Desktop 0.2.0",
            "published_at": "2026-11-28T12:00:00Z",
            "assets": [
                {
                    "name": "reims-0.2.0.iso",
                    "size": 1024,
                    "browser_download_url": "https://example.com/reims-0.2.0.iso",
                },
                {
                    "name": "reims-0.2.0.iso.sha256",
                    "size": 64,
                    "browser_download_url": "https://example.com/reims-0.2.0.iso.sha256",
                },
                {
                    "name": "notes.txt",
                    "size": 10,
                    "browser_download_url": "https://example.com/notes.txt",
                },
            ],
        }
    ]
    releases = IsoManager.parse_releases_json(payload)
    assert len(releases) == 1
    assert releases[0].asset_name == "reims-0.2.0.iso"
    assert releases[0].sha256_url == "https://example.com/reims-0.2.0.iso.sha256"


def test_validate_local_iso(tmp_path: Path) -> None:
    iso = tmp_path / "test.iso"
    data = b"REIMS-ISO-HEADER" * 100
    iso.write_bytes(data)

    size, digest = IsoManager.validate_local_iso(iso)
    assert size == len(data)
    assert digest == hashlib.sha256(data).hexdigest()


def test_download_iso_with_sha256_verification(tmp_path: Path) -> None:
    content = b"BOOTABLE-IMAGE-DATA-" * 500
    expected_sha = hashlib.sha256(content).hexdigest()

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/test.iso":
                self.send_response(200)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            elif self.path == "/test.iso.sha256":
                body = f"{expected_sha}  test.iso\n".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        release = IsoRelease(
            tag_name="v0.1.0",
            name="Test",
            asset_name="test.iso",
            download_url=f"http://127.0.0.1:{port}/test.iso",
            size_bytes=len(content),
            sha256_url=f"http://127.0.0.1:{port}/test.iso.sha256",
        )
        progress_events = []
        out_path, actual_sha = IsoManager().download_iso(
            release, tmp_path / "dl", progress_cb=progress_events.append
        )
        assert out_path.exists()
        assert out_path.read_bytes() == content
        assert actual_sha == expected_sha
        assert len(progress_events) >= 1
    finally:
        server.shutdown()
        server.server_close()


def test_download_iso_fails_on_sha_mismatch(tmp_path: Path) -> None:
    content = b"CORRUPT-DATA"

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        release = IsoRelease(
            tag_name="v0.1.0",
            name="Bad",
            asset_name="bad.iso",
            download_url=f"http://127.0.0.1:{port}/bad.iso",
            size_bytes=len(content),
            expected_sha256="f" * 64,
        )
        with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
            IsoManager().download_iso(release, tmp_path)
    finally:
        server.shutdown()
        server.server_close()


def _releases_payload() -> list[dict]:
    return [
        {
            "tag_name": "v1.0.0",
            "name": "Reims Desktop 1.0.0",
            "assets": [
                {
                    "name": "reims-1.0.0.iso",
                    "size": 10,
                    "browser_download_url": "https://example.invalid/reims-1.0.0.iso",
                }
            ],
        }
    ]


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def test_fetch_releases_uses_fresh_cache_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "releases.json"
    cache.write_text(
        json.dumps(
            {"repo": "owner/repo", "fetched_at": int(time.time()), "releases": _releases_payload()}
        ),
        encoding="utf-8",
    )
    manager = IsoManager(repo="owner/repo", cache_file=cache, site_url="")

    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("a fresh cache must not hit the network")

    monkeypatch.setattr("urllib.request.urlopen", boom)

    releases = manager.fetch_releases()
    assert [release.asset_name for release in releases] == ["reims-1.0.0.iso"]
    assert manager.last_fetch_from_cache is True


def test_fetch_releases_writes_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "releases.json"
    manager = IsoManager(repo="owner/repo", cache_file=cache, site_url="")
    body = json.dumps(_releases_payload()).encode("utf-8")
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _FakeResponse(body))

    releases = manager.fetch_releases(force_refresh=True)

    assert [release.asset_name for release in releases] == ["reims-1.0.0.iso"]
    assert manager.last_fetch_from_cache is False
    cached = json.loads(cache.read_text(encoding="utf-8"))
    assert cached["repo"] == "owner/repo"
    assert cached["releases"] == _releases_payload()


def test_fetch_releases_falls_back_to_stale_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "releases.json"
    cache.write_text(
        json.dumps({"repo": "owner/repo", "fetched_at": 1_000, "releases": _releases_payload()}),
        encoding="utf-8",
    )
    manager = IsoManager(repo="owner/repo", cache_file=cache, site_url="")

    def offline(*args: object, **kwargs: object) -> None:
        raise urllib.error.URLError("offline")

    monkeypatch.setattr("urllib.request.urlopen", offline)

    releases = manager.fetch_releases(force_refresh=True)
    assert [release.asset_name for release in releases] == ["reims-1.0.0.iso"]


def test_fetch_releases_reports_rate_limit_without_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = email.message.Message()
    headers["X-RateLimit-Remaining"] = "0"
    headers["X-RateLimit-Reset"] = "1700000000"

    def rate_limited(*args: object, **kwargs: object) -> None:
        raise urllib.error.HTTPError("https://api.github.com/x", 403, "rate limit", headers, None)

    monkeypatch.setattr("urllib.request.urlopen", rate_limited)
    manager = IsoManager(repo="owner/repo", cache_file=tmp_path / "releases.json", site_url="")

    with pytest.raises(RuntimeError, match="rate limit"):
        manager.fetch_releases(force_refresh=True)


def test_ssl_context_uses_a_ca_bundle() -> None:
    """macOS: sem bundle de CA o urllib falha com CERTIFICATE_VERIFY_FAILED."""
    pytest.importorskip("certifi")
    import ssl

    from reims_flasher.core.iso_manager import _ssl_context

    ctx = _ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.get_ca_certs(), "contexto SSL sem certificados de CA"


# --- Site de downloads (manifest.json) --------------------------------------


def test_parse_manifest_json_resolves_urls_and_entries() -> None:
    payload = {
        "generated_at": "2026-12-04T00:00:00Z",
        "isos": [
            {
                "name": "reims-os-lubuntu-24.04-0.3.0.iso",
                "version": "0.3.0",
                "flavor": "lubuntu",
                "label": "Reims Desktop 0.3.0 (Lubuntu)",
                "url": "/reims-os-lubuntu-24.04-0.3.0.iso",
                "size": 2704592896,
                "sha256": "a" * 64,
                "published_at": "2026-12-04T00:00:00Z",
            },
            {"name": "README.md", "url": "/README.md"},
            {"name": "sem-url.iso"},
        ],
    }

    releases = IsoManager.parse_manifest_json(payload, base_url="https://example.com/")

    assert len(releases) == 1
    release = releases[0]
    assert release.asset_name == "reims-os-lubuntu-24.04-0.3.0.iso"
    assert release.download_url == "https://example.com/reims-os-lubuntu-24.04-0.3.0.iso"
    assert release.expected_sha256 == "a" * 64
    assert release.flavor == "lubuntu"
    assert release.name == "Reims Desktop 0.3.0 (Lubuntu)"
    assert release.size_bytes == 2704592896
    assert release.tag_name == "0.3.0"


def test_merge_releases_keeps_site_only_flavors() -> None:
    github = [
        IsoRelease(
            tag_name="v0.2.0",
            name="Reims Desktop 0.2.0",
            asset_name="reims-os-24.04-amd64.iso",
            download_url="https://github.com/x/reims-os-24.04-amd64.iso",
            size_bytes=100,
            published_at="2026-12-02T00:00:00Z",
        )
    ]
    site = [
        # mesmo release, mesma flavor: o do GitHub já cobre
        IsoRelease(
            tag_name="0.2.0",
            name="Reims Desktop 0.2.0",
            asset_name="reims-os-24.04-amd64-0.2.0.iso",
            download_url="https://site/x.iso",
            size_bytes=100,
            published_at="2026-12-02T00:00:00Z",
            flavor="minimal",
            expected_sha256="c" * 64,
        ),
        # mesmo release, outra flavor: é o Lubuntu, entra
        IsoRelease(
            tag_name="0.2.0",
            name="Reims Desktop 0.2.0 (Lubuntu)",
            asset_name="reims-os-lubuntu-24.04-0.2.0.iso",
            download_url="https://site/lubuntu.iso",
            size_bytes=200,
            published_at="2026-12-02T00:00:00Z",
            flavor="lubuntu",
        ),
    ]

    merged = IsoManager.merge_releases(github, site)

    assert [release.asset_name for release in merged] == [
        "reims-os-24.04-amd64.iso",
        "reims-os-lubuntu-24.04-0.2.0.iso",
    ]
    # Continua baixando do GitHub, mas verifica com o sha256 do manifesto.
    assert merged[0].download_url.startswith("https://github.com/")
    assert merged[0].expected_sha256 == "c" * 64


def test_merge_releases_sorts_by_published_at() -> None:
    older = IsoRelease(
        tag_name="0.1.0",
        name="old",
        asset_name="old.iso",
        download_url="https://site/old.iso",
        size_bytes=1,
        published_at="2026-01-01T00:00:00Z",
    )
    newer = IsoRelease(
        tag_name="0.2.0",
        name="new",
        asset_name="new.iso",
        download_url="https://site/new.iso",
        size_bytes=1,
        published_at="2026-06-01T00:00:00Z",
    )

    merged = IsoManager.merge_releases([older], [newer])

    assert [release.name for release in merged] == ["new", "old"]


def test_fetch_manifest_downloads_the_site_catalog(tmp_path: Path) -> None:
    payload = {
        "generated_at": "2026-12-04T00:00:00Z",
        "isos": [
            {
                "name": "reims-os-lubuntu-24.04-0.3.0.iso",
                "version": "0.3.0",
                "flavor": "lubuntu",
                "url": "/reims-os-lubuntu-24.04-0.3.0.iso",
                "size": 1024,
                "sha256": "b" * 64,
                "published_at": "2026-12-04T00:00:00Z",
            }
        ],
    }

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path != "/manifest.json":
                self.send_response(404)
                self.end_headers()
                return
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        manager = IsoManager(
            site_url=f"http://127.0.0.1:{port}",
            cache_file=tmp_path / "releases.json",
            manifest_cache_file=tmp_path / "site-manifest.json",
        )
        releases = manager.fetch_manifest(force_refresh=True)
        assert [release.asset_name for release in releases] == [
            "reims-os-lubuntu-24.04-0.3.0.iso"
        ]
        assert releases[0].download_url == (
            f"http://127.0.0.1:{port}/reims-os-lubuntu-24.04-0.3.0.iso"
        )
    finally:
        server.shutdown()
        server.server_close()


def test_fetch_releases_survives_an_offline_site(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    github_release = IsoRelease(
        tag_name="v0.2.0",
        name="Reims Desktop 0.2.0",
        asset_name="reims-os-24.04-amd64.iso",
        download_url="https://github.com/x.iso",
        size_bytes=10,
        published_at="2026-12-02T00:00:00Z",
    )
    manager = IsoManager(
        site_url="http://127.0.0.1:9",
        cache_file=tmp_path / "releases.json",
        manifest_cache_file=tmp_path / "site-manifest.json",
    )
    monkeypatch.setattr(
        manager, "_fetch_github_releases", lambda **kwargs: [github_release]
    )

    assert manager.fetch_releases(force_refresh=True) == [github_release]


def test_fetch_releases_adds_the_site_lubuntu_iso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    github_release = IsoRelease(
        tag_name="v0.3.0",
        name="Reims Desktop 0.3.0",
        asset_name="reims-os-24.04-amd64.iso",
        download_url="https://github.com/x.iso",
        size_bytes=10,
        published_at="2026-12-01T00:00:00Z",
    )
    lubuntu = IsoRelease(
        tag_name="0.3.0",
        name="Reims Desktop 0.3.0 (Lubuntu)",
        asset_name="reims-os-lubuntu-24.04-0.3.0.iso",
        download_url="https://site/lubuntu.iso",
        size_bytes=2048,
        published_at="2026-12-03T00:00:00Z",
        flavor="lubuntu",
    )
    manager = IsoManager(
        site_url="https://site.invalid",
        cache_file=tmp_path / "releases.json",
        manifest_cache_file=tmp_path / "site-manifest.json",
    )
    monkeypatch.setattr(
        manager, "_fetch_github_releases", lambda **kwargs: [github_release]
    )
    monkeypatch.setattr(manager, "fetch_manifest", lambda **kwargs: [lubuntu])

    releases = manager.fetch_releases(force_refresh=True)

    assert [release.asset_name for release in releases] == [
        "reims-os-lubuntu-24.04-0.3.0.iso",
        "reims-os-24.04-amd64.iso",
    ]

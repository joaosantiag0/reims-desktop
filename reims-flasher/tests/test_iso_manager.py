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
    manager = IsoManager(repo="owner/repo", cache_file=cache)

    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("a fresh cache must not hit the network")

    monkeypatch.setattr("urllib.request.urlopen", boom)

    releases = manager.fetch_releases()
    assert [release.asset_name for release in releases] == ["reims-1.0.0.iso"]
    assert manager.last_fetch_from_cache is True


def test_fetch_releases_writes_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "releases.json"
    manager = IsoManager(repo="owner/repo", cache_file=cache)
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
    manager = IsoManager(repo="owner/repo", cache_file=cache)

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
    manager = IsoManager(repo="owner/repo", cache_file=tmp_path / "releases.json")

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

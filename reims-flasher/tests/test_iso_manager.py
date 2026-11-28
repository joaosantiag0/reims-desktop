"""Tests for ISO release parsing, local validation, and HTTP download/SHA-256."""
from __future__ import annotations

import hashlib
import threading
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

"""Tests for the segmented (parallel Range) ISO download.

Kept apart from ``test_iso_manager`` so the range/Range-fixture plumbing lives in
one place: these tests exercise the multi-connection path that speeds up
high-latency links.
"""
from __future__ import annotations

import email.message
import hashlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

import pytest

from reims_flasher.core import iso_manager
from reims_flasher.core.iso_manager import IsoManager, _segment_ranges
from reims_flasher.core.models import FlashProgress, IsoRelease

SEGMENT = 8 * 1024  # small segments keep the fixture payloads tiny


class _RangeServer:
    """Minimal HTTP server with real Range support and optional sabotage knobs."""

    def __init__(
        self,
        content: bytes,
        supports_range: bool = True,
        delay: float = 0.0,
        fail_first: Optional[dict[tuple[int, int], int]] = None,
    ) -> None:
        self.content = content
        self.supports_range = supports_range
        self.delay = delay
        # (start, end) -> how many attempts must fail before serving the range.
        self.fail_first = dict(fail_first or {})
        self.requests: list[tuple[int, int]] = []
        self.peak_concurrency = 0
        self._active = 0
        self._lock = threading.Lock()
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer._handle(self)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        body = self.content
        header = handler.headers.get("Range") or ""
        status = 200
        payload = body
        extra: list[tuple[str, str]] = [("Content-Length", str(len(payload)))]

        with self._lock:
            self._active += 1
            self.peak_concurrency = max(self.peak_concurrency, self._active)
        try:
            if header.startswith("bytes=") and self.supports_range:
                spec = header[len("bytes=") :].split("-")
                start = int(spec[0])
                end = int(spec[1]) if len(spec) > 1 and spec[1] else len(body) - 1
                end = min(end, len(body) - 1)
                with self._lock:
                    self.requests.append((start, end))
                    remaining_failures = self.fail_first.get((start, end), 0)
                    if remaining_failures > 0:
                        self.fail_first[(start, end)] = remaining_failures - 1
                if remaining_failures > 0:
                    handler.send_response(500)
                    handler.end_headers()
                    return
                payload = body[start : end + 1]
                status = 206
                extra = [
                    ("Content-Length", str(len(payload))),
                    ("Content-Range", f"bytes {start}-{end}/{len(body)}"),
                ]

            handler.send_response(status)
            for key, value in extra:
                handler.send_header(key, value)
            handler.end_headers()
            if self.delay:
                time.sleep(self.delay)
            try:
                handler.wfile.write(payload)
            except OSError:
                pass
        finally:
            with self._lock:
                self._active -= 1

    def shutdown(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _release(port: int, content: bytes, name: str = "test.iso") -> IsoRelease:
    return IsoRelease(
        tag_name="v1.0.0",
        name="Test",
        asset_name=name,
        download_url=f"http://127.0.0.1:{port}/{name}",
        size_bytes=len(content),
    )


@pytest.fixture(autouse=True)
def _small_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(iso_manager, "DOWNLOAD_SEGMENT_SIZE", SEGMENT)
    monkeypatch.setattr(iso_manager, "DOWNLOAD_PARALLEL_MIN_BYTES", 0)


def _payload(size: int) -> bytes:
    return bytes((index * 7 + 11) % 256 for index in range(size))


def test_segment_ranges_covers_the_whole_file() -> None:
    assert _segment_ranges(10, 4) == [(0, 3), (4, 7), (8, 9)]
    assert _segment_ranges(8, 4) == [(0, 3), (4, 7)]
    assert _segment_ranges(0, 4) == []


def test_constant_time_checksum_of_a_segmented_download(tmp_path: Path) -> None:
    content = _payload(SEGMENT * 5 + 123)
    server = _RangeServer(content)
    try:
        release = _release(server.port, content)
        out_path, digest = IsoManager().download_iso(
            release, tmp_path, connections=4, timeout=10
        )
        assert out_path.read_bytes() == content
        assert digest == hashlib.sha256(content).hexdigest()
        # More than one Range request proves the segmented path ran.
        assert len(server.requests) > 1
    finally:
        server.shutdown()


def test_segmented_download_uses_several_connections(tmp_path: Path) -> None:
    content = _payload(SEGMENT * 8)
    server = _RangeServer(content, delay=0.05)
    try:
        release = _release(server.port, content)
        out_path, _ = IsoManager().download_iso(release, tmp_path, connections=8, timeout=15)
        assert out_path.read_bytes() == content
        # Concurrency, not wall time: slow CI machines must not make this flaky.
        assert server.peak_concurrency > 1, (
            f"expected overlapping Range requests, peak was {server.peak_concurrency}"
        )
    finally:
        server.shutdown()


def test_progress_reaches_the_full_size(tmp_path: Path) -> None:
    content = _payload(SEGMENT * 6 + 77)
    server = _RangeServer(content)
    try:
        release = _release(server.port, content)
        events: list[FlashProgress] = []
        IsoManager().download_iso(
            release, tmp_path, progress_cb=events.append, connections=4, timeout=10
        )
        downloads = [event for event in events if event.stage.value == "downloading"]
        assert downloads, "no download progress reported"
        assert downloads[-1].bytes_done == len(content)
        assert downloads[-1].bytes_total == len(content)
        assert all(event.bytes_done <= event.bytes_total for event in downloads)
        assert any(event.speed_bps > 0 for event in downloads)
        # The stage then switches to checksum verification.
        assert events[-1].stage.value == "verifying_download"
    finally:
        server.shutdown()


def test_server_without_range_support_falls_back_to_one_stream(tmp_path: Path) -> None:
    content = _payload(SEGMENT * 4)
    server = _RangeServer(content, supports_range=False)
    try:
        release = _release(server.port, content)
        out_path, digest = IsoManager().download_iso(
            release, tmp_path, connections=8, timeout=10
        )
        assert out_path.read_bytes() == content
        assert digest == hashlib.sha256(content).hexdigest()
    finally:
        server.shutdown()


def test_cancelled_download_resumes_only_missing_segments(tmp_path: Path) -> None:
    content = _payload(SEGMENT * 6)
    server = _RangeServer(content)
    try:
        release = _release(server.port, content)
        manager = IsoManager()

        cancelled = threading.Event()
        seen = {"bytes": 0}

        def watch_progress(event: FlashProgress) -> None:
            if event.stage.value == "downloading":
                seen["bytes"] = max(seen["bytes"], event.bytes_done)
                if seen["bytes"] >= SEGMENT * 2:
                    cancelled.set()

        with pytest.raises(RuntimeError, match="cancelled"):
            manager.download_iso(
                release,
                tmp_path,
                progress_cb=watch_progress,
                cancel_check=cancelled.is_set,
                connections=2,
                timeout=10,
            )

        part_path = tmp_path / f"{release.asset_name}.part"
        state_path = manager._state_path(part_path)
        assert part_path.exists()
        state = manager._load_state(state_path, release.download_url, len(content), SEGMENT)
        assert state is not None, "cancelled download left no resume state"
        completed_before = set(state["completed"])
        partial_before = dict(state["partial"])
        assert completed_before or partial_before, "nothing was persisted to resume from"

        server.requests.clear()
        out_path, digest = manager.download_iso(release, tmp_path, connections=2, timeout=10)
        assert out_path.read_bytes() == content
        assert digest == hashlib.sha256(content).hexdigest()

        # Only the missing data is fetched again: completed segments are skipped and
        # partially downloaded ones resume from their recorded offset.
        all_ranges = _segment_ranges(len(content), SEGMENT)
        expected_requests = len(all_ranges) - len(completed_before)
        assert len(server.requests) <= expected_requests
        for start, _ in server.requests:
            assert start not in {all_ranges[i][0] for i in completed_before}
    finally:
        server.shutdown()


def test_segment_failure_is_retried(tmp_path: Path) -> None:
    content = _payload(SEGMENT * 3)
    ranges = _segment_ranges(len(content), SEGMENT)
    server = _RangeServer(content, fail_first={ranges[1]: 1})
    try:
        release = _release(server.port, content)
        # The first attempt on segment 1 returns 500; the retry succeeds.
        out_path, _ = IsoManager().download_iso(
            release, tmp_path, connections=3, timeout=10
        )
        assert out_path.read_bytes() == content
        served = [request for request in server.requests if request == ranges[1]]
        assert len(served) == 2, "expected one failed attempt and one successful retry"
    finally:
        server.shutdown()


def test_preload_of_a_legacy_part_file_is_reused(tmp_path: Path) -> None:
    """A `.part` left by the single-stream downloader keeps its covering segments."""
    content = _payload(SEGMENT * 5)
    prefix = content[: SEGMENT * 2]
    name = "legacy.iso"
    (tmp_path / f"{name}.part").write_bytes(prefix)

    server = _RangeServer(content)
    try:
        release = _release(server.port, content, name=name)
        out_path, digest = IsoManager().download_iso(release, tmp_path, connections=4, timeout=10)
        assert out_path.read_bytes() == content
        assert digest == hashlib.sha256(content).hexdigest()
        # Segment 0 and 1 were already on disk; they must not be requested again.
        requested = {start for start, _ in server.requests}
        assert 0 not in requested
        assert SEGMENT not in requested
    finally:
        server.shutdown()


def test_legacy_part_with_a_partial_trailing_segment_is_refetched(tmp_path: Path) -> None:
    """Only whole segments of a legacy prefix count; the cut one is downloaded again."""
    content = _payload(SEGMENT * 4)
    name = "legacy2.iso"
    prefix_len = SEGMENT * 2 + SEGMENT // 2  # 2.5 segments
    (tmp_path / f"{name}.part").write_bytes(content[:prefix_len])

    server = _RangeServer(content)
    try:
        release = _release(server.port, content, name=name)
        out_path, digest = IsoManager().download_iso(release, tmp_path, connections=4, timeout=10)
        assert out_path.read_bytes() == content
        assert digest == hashlib.sha256(content).hexdigest()
        requested = {start for start, _ in server.requests}
        assert 0 not in requested and SEGMENT not in requested
        # The half-downloaded third segment must be fetched whole again.
        assert SEGMENT * 2 in requested
    finally:
        server.shutdown()


def test_cancel_before_any_segment_completes_still_resumes_correctly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a sparse full-size `.part` must never be treated as complete.

    Cancelling early used to leave an allocated file of the final size with every
    segment missing; resuming then trusted the size and produced a corrupt ISO.
    """
    # Large segments so cancelling lands mid-segment (the real-world case).
    # Each segment is read in several chunks, so the cancel check fires mid-flight.
    big_segment = 8 * 1024 * 1024
    monkeypatch.setattr(iso_manager, "DOWNLOAD_SEGMENT_SIZE", big_segment)
    # The autouse fixture also lowers the parallel threshold; keep it low on purpose.
    monkeypatch.setattr(iso_manager, "DOWNLOAD_PARALLEL_MIN_BYTES", 0)
    content = _payload(big_segment * 2)
    server = _RangeServer(content)
    try:
        release = _release(server.port, content, name="early.iso")
        manager = IsoManager()

        cancelled = threading.Event()
        seen = {"bytes": 0}

        def watch(event: FlashProgress) -> None:
            if event.stage.value == "downloading":
                seen["bytes"] = max(seen["bytes"], event.bytes_done)
                # Cancel while only part of the first segments exist.
                if seen["bytes"] >= big_segment // 2:
                    cancelled.set()

        with pytest.raises(RuntimeError, match="cancelled"):
            manager.download_iso(
                release,
                tmp_path,
                progress_cb=watch,
                cancel_check=cancelled.is_set,
                connections=4,
                timeout=10,
            )

        part_path = tmp_path / "early.iso.part"
        state_path = manager._state_path(part_path)
        state = manager._load_state(state_path, release.download_url, len(content), big_segment)
        assert state is not None
        assert not state["completed"], "test needs the 'no completed segment' case"
        assert state["partial"], "partial progress must be persisted"
        # The .part is allocated at full size even though almost nothing was fetched.
        assert part_path.stat().st_size == len(content)

        out_path, digest = manager.download_iso(release, tmp_path, connections=4, timeout=10)
        assert out_path.read_bytes() == content
        assert digest == hashlib.sha256(content).hexdigest()
    finally:
        server.shutdown()


def test_full_size_part_without_state_restarts_instead_of_shipping_holes(
    tmp_path: Path,
) -> None:
    """A truncated/empty full-size `.part` with no sidecar must not be trusted."""
    content = _payload(SEGMENT * 4)
    name = "sparse.iso"
    # Sparse file of the final size: looks complete, contains zeros.
    with open(tmp_path / f"{name}.part", "wb") as handle:
        handle.truncate(len(content))

    server = _RangeServer(content)
    try:
        release = _release(server.port, content, name=name)
        out_path, digest = IsoManager().download_iso(release, tmp_path, connections=4, timeout=10)
        assert out_path.read_bytes() == content
        assert digest == hashlib.sha256(content).hexdigest()
    finally:
        server.shutdown()


def test_sha_mismatch_still_fails_on_segmented_download(tmp_path: Path) -> None:
    content = _payload(SEGMENT * 2)
    server = _RangeServer(content)
    try:
        release = IsoRelease(
            tag_name="v1.0.0",
            name="Bad",
            asset_name="bad.iso",
            download_url=f"http://127.0.0.1:{server.port}/bad.iso",
            size_bytes=len(content),
            expected_sha256="f" * 64,
        )
        with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
            IsoManager().download_iso(release, tmp_path, connections=4, timeout=10)
    finally:
        server.shutdown()


def test_size_is_probed_when_the_catalog_omits_it(tmp_path: Path) -> None:
    content = _payload(SEGMENT * 3)
    server = _RangeServer(content)
    try:
        release = IsoRelease(
            tag_name="v1.0.0",
            name="NoSize",
            asset_name="nosize.iso",
            download_url=f"http://127.0.0.1:{server.port}/nosize.iso",
            size_bytes=0,
        )
        out_path, digest = IsoManager().download_iso(release, tmp_path, connections=3, timeout=10)
        assert out_path.read_bytes() == content
        assert digest == hashlib.sha256(content).hexdigest()
    finally:
        server.shutdown()


def test_connections_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """REIMS_FLASHER_DOWNLOAD_CONNECTIONS=1 must disable segmentation entirely."""
    content = _payload(SEGMENT * 4)
    server = _RangeServer(content)
    try:
        monkeypatch.setenv("REIMS_FLASHER_DOWNLOAD_CONNECTIONS", "1")
        release = _release(server.port, content)
        out_path, _ = IsoManager().download_iso(release, tmp_path, timeout=10)
        assert out_path.read_bytes() == content
        # No Range request at all: the single-stream downloader was used.
        assert server.requests == []
    finally:
        server.shutdown()


def test_small_files_use_one_connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(iso_manager, "DOWNLOAD_PARALLEL_MIN_BYTES", 10 * 1024 * 1024)
    content = _payload(4096)
    server = _RangeServer(content)
    try:
        release = _release(server.port, content)
        out_path, _ = IsoManager().download_iso(release, tmp_path, connections=8, timeout=10)
        assert out_path.read_bytes() == content
        # Tiny payload: the plain single-stream path must be used, not segments.
        assert len(server.requests) <= 1
    finally:
        server.shutdown()

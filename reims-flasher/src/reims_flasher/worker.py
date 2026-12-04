"""Privileged worker entrypoint for flashing USB drives."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import List, Optional

from reims_flasher.core.flasher import RESULT_MARKER, ImageFlasher
from reims_flasher.core.models import FlashProgress, FlashStage, UsbDrive

# Minimum interval between progress-file writes; the last event of a stage is always
# written so the parent never misses DONE / a stage transition.
PROGRESS_MIN_INTERVAL_SECONDS = 0.25


def _emit(line: str, stream: object) -> None:
    """Write one line to `stream`, tolerating a missing or closed stream.

    PyInstaller windowed builds (`console=False`) run with ``sys.stdout``/``stderr``
    set to ``None``, and pkexec/osascript may close the pipe at any moment. No I/O
    error here may turn a finished flash into a crash.
    """
    if stream is None:
        return
    try:
        print(line, file=stream, flush=True)  # type: ignore[arg-type]
    except (OSError, ValueError):
        pass


def _atomic_write_text(path: Path, text: str) -> None:
    """Write text so a polling parent never observes a half-written document."""
    tmp_file = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_file, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        # The parent runs as the unprivileged user and must be able to read it.
        os.chmod(tmp_file, 0o644)
        os.replace(tmp_file, path)
    except OSError:
        try:
            tmp_file.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _write_result_file(result_file: Path, text: str) -> None:
    """Best-effort result file for the unprivileged parent process.

    Never fatal: stdout is the primary channel, so a read-only or foreign-owned
    temp path must not turn a successful flash into a crash. The payload is written
    atomically, so a parent polling the path never reads a partial JSON document.
    """
    try:
        _atomic_write_text(result_file, text)
    except OSError as exc:
        _emit(
            f"reims-flasher worker: could not write {result_file}: {exc}",
            sys.stderr,
        )


class _ProgressPublisher:
    """Publish progress for the parent to poll.

    The parent cannot read our stdout live (osascript buffers `do shell script` and
    ShellExecuteW exposes no stdout at all), so progress travels through a file.
    Writes are throttled, but every stage change and the final DONE are always
    published. Progress is cosmetic: a failure here never fails the flash.
    """

    def __init__(self, progress_file: Path) -> None:
        self._path = progress_file
        self._last_stage: Optional[FlashStage] = None
        self._last_write = 0.0

    def __call__(self, progress: FlashProgress) -> None:
        now = time.monotonic()
        if (
            progress.stage == self._last_stage
            and now - self._last_write < PROGRESS_MIN_INTERVAL_SECONDS
        ):
            return
        self._last_stage = progress.stage
        self._last_write = now
        payload = {
            "stage": progress.stage.value,
            "bytes_done": progress.bytes_done,
            "bytes_total": progress.bytes_total,
            "speed_bps": progress.speed_bps,
            "message": progress.message,
        }
        try:
            _atomic_write_text(self._path, json.dumps(payload))
        except OSError:
            pass


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Reims Flasher privileged write worker")
    parser.add_argument("--iso", required=True, help="Path to source ISO/IMG")
    parser.add_argument("--device", required=True, help="Target USB device path")
    parser.add_argument("--raw-device", required=True, help="Target raw USB device path")
    parser.add_argument("--size", type=int, required=True, help="Target drive size in bytes")
    parser.add_argument("--verify", action="store_true", help="Verify written blocks")
    parser.add_argument("--result-file", required=False, help="Path to write JSON result")
    parser.add_argument("--progress-file", required=False, help="Path to publish progress JSON")
    parser.add_argument("--target-override", required=False, help="Optional file target for testing")
    args = parser.parse_args(argv)

    drive = UsbDrive(
        device_path=args.device,
        raw_device_path=args.raw_device,
        model="Target USB",
        size_bytes=args.size,
        is_removable=True,
    )
    progress_cb = _ProgressPublisher(Path(args.progress_file)) if args.progress_file else None
    flasher = ImageFlasher()
    try:
        res = flasher.flash_direct(
            iso_path=Path(args.iso),
            drive=drive,
            verify=args.verify,
            progress_cb=progress_cb,
            target_override=Path(args.target_override) if args.target_override else None,
        )
        payload = {
            "success": res.success,
            "device_path": res.device_path,
            "iso_path": res.iso_path,
            "bytes_written": res.bytes_written,
            "sha256": res.sha256,
            "verified": res.verified,
        }
        code = 0
    except Exception as exc:
        payload = {"success": False, "error": str(exc)}
        code = 1

    text = json.dumps(payload)
    # The file goes first so platforms without a usable stdout (Windows
    # ShellExecuteW) can poll it while the process is still finishing. stdout is the
    # primary channel everywhere else: the elevated parent captures it directly, so a
    # failure to write the result file never masks the real outcome.
    if args.result_file:
        _write_result_file(Path(args.result_file), text)
    _emit(f"{RESULT_MARKER}{text}", sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())

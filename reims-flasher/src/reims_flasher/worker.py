"""Privileged worker entrypoint for flashing USB drives."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

from reims_flasher.core.flasher import RESULT_MARKER, ImageFlasher
from reims_flasher.core.models import UsbDrive


def _write_result_file(result_file: Path, text: str) -> None:
    """Best-effort result file for the unprivileged parent process.

    Never fatal: stdout is the primary channel, so a read-only or foreign-owned
    temp path must not turn a successful flash into a crash.
    """
    try:
        result_file.parent.mkdir(parents=True, exist_ok=True)
        result_file.write_text(text, encoding="utf-8")
    except OSError as exc:
        print(
            f"reims-flasher worker: could not write {result_file}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return
    try:
        # The parent runs as the unprivileged user and must be able to read it.
        os.chmod(result_file, 0o644)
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
    parser.add_argument("--target-override", required=False, help="Optional file target for testing")
    args = parser.parse_args(argv)

    drive = UsbDrive(
        device_path=args.device,
        raw_device_path=args.raw_device,
        model="Target USB",
        size_bytes=args.size,
        is_removable=True,
    )
    flasher = ImageFlasher()
    try:
        res = flasher.flash_direct(
            iso_path=Path(args.iso),
            drive=drive,
            verify=args.verify,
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
    # stdout is the primary result channel: the elevated parent captures it directly,
    # so a failure to write the result file never masks the real outcome.
    print(f"{RESULT_MARKER}{text}", flush=True)
    if args.result_file:
        _write_result_file(Path(args.result_file), text)
    return code


if __name__ == "__main__":
    sys.exit(main())

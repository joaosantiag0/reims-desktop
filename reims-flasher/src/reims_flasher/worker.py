"""Privileged worker entrypoint for flashing USB drives."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from reims_flasher.core.flasher import ImageFlasher
from reims_flasher.core.models import UsbDrive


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
    if args.result_file:
        Path(args.result_file).write_text(text, encoding="utf-8")
    else:
        print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())

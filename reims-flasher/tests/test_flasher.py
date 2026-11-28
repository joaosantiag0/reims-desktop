"""Tests for raw USB flashing, capacity safety, verification, and worker CLI."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from reims_flasher import worker
from reims_flasher.core.flasher import FlashError, ImageFlasher
from reims_flasher.core.models import FlashStage, UsbDrive


def test_flash_direct_writes_and_verifies_target_file(tmp_path: Path) -> None:
    iso_path = tmp_path / "source.iso"
    payload = b"REIMS-BOOT-SECTOR-" * 2048
    iso_path.write_bytes(payload)

    target_dev = tmp_path / "usb_block.img"
    target_dev.write_bytes(b"\x00" * (len(payload) + 4096))

    drive = UsbDrive(
        device_path=str(target_dev),
        raw_device_path=str(target_dev),
        model="Test USB",
        size_bytes=target_dev.stat().st_size,
        is_removable=True,
    )

    stages: list[FlashStage] = []
    result = ImageFlasher().flash_direct(
        iso_path=iso_path,
        drive=drive,
        verify=True,
        progress_cb=lambda p: stages.append(p.stage),
        target_override=target_dev,
    )

    assert result.success is True
    assert result.verified is True
    assert result.bytes_written == len(payload)
    assert result.sha256 == hashlib.sha256(payload).hexdigest()
    assert target_dev.read_bytes()[: len(payload)] == payload
    assert FlashStage.WRITING in stages
    assert FlashStage.VERIFYING_WRITE in stages
    assert FlashStage.DONE in stages


def test_flash_rejects_non_removable_drive(tmp_path: Path) -> None:
    iso = tmp_path / "a.iso"
    iso.write_bytes(b"1234")
    internal = UsbDrive(
        device_path="/dev/disk0",
        raw_device_path="/dev/rdisk0",
        model="Internal NVMe",
        size_bytes=100_000,
        is_removable=False,
    )
    with pytest.raises(FlashError, match="non-removable"):
        ImageFlasher().flash_direct(iso, internal)


def test_flash_rejects_oversized_iso(tmp_path: Path) -> None:
    iso = tmp_path / "big.iso"
    iso.write_bytes(b"x" * 2048)
    small_usb = UsbDrive(
        device_path="/dev/disk9",
        raw_device_path="/dev/rdisk9",
        model="Small USB",
        size_bytes=1024,
        is_removable=True,
    )
    with pytest.raises(FlashError, match="larger than target drive"):
        ImageFlasher().flash_direct(iso, small_usb)


def test_worker_cli_writes_result_json(tmp_path: Path) -> None:
    iso_path = tmp_path / "cli.iso"
    iso_path.write_bytes(b"WORKER-TEST-DATA" * 64)
    target_dev = tmp_path / "target.img"
    target_dev.write_bytes(b"\x00" * 4096)
    result_file = tmp_path / "result.json"

    rc = worker.main(
        [
            "--iso",
            str(iso_path),
            "--device",
            str(target_dev),
            "--raw-device",
            str(target_dev),
            "--size",
            "4096",
            "--verify",
            "--result-file",
            str(result_file),
            "--target-override",
            str(target_dev),
        ]
    )
    assert rc == 0
    data = json.loads(result_file.read_text(encoding="utf-8"))
    assert data["success"] is True
    assert data["verified"] is True
    assert data["bytes_written"] == iso_path.stat().st_size

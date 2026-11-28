"""Tests for cross-platform USB drive detection and safety filters."""
from __future__ import annotations

import os
from reims_flasher.core.drive_manager import DriveManager


def test_macos_disk_info_accepts_external_usb() -> None:
    info = {
        "Internal": False,
        "WholeDisk": True,
        "WritableMedia": True,
        "BusProtocol": "USB",
        "RemovableMedia": True,
        "TotalSize": 32_000_000_000,
        "MediaName": "SanDisk Ultra",
        "MediaVendor": "SanDisk",
    }
    drive = DriveManager.parse_macos_disk_info("disk4", info)
    assert drive is not None
    assert drive.device_path == "/dev/disk4"
    assert drive.raw_device_path == "/dev/rdisk4"
    assert drive.model == "SanDisk Ultra"
    assert drive.size_bytes == 32_000_000_000


def test_macos_disk_info_rejects_internal_disk() -> None:
    info = {
        "Internal": True,
        "WholeDisk": True,
        "WritableMedia": True,
        "BusProtocol": "Apple Fabric",
        "TotalSize": 500_000_000_000,
    }
    assert DriveManager.parse_macos_disk_info("disk0", info) is None


def test_linux_lsblk_filters_only_usb_and_skips_root() -> None:
    payload = {
        "blockdevices": [
            {
                "name": "nvme0n1",
                "size": 512_000_000_000,
                "rm": False,
                "tran": "nvme",
                "model": "Samsung SSD",
                "type": "disk",
                "children": [{"name": "nvme0n1p1", "mountpoint": "/"}],
            },
            {
                "name": "sda",
                "size": 16_000_000_000,
                "rm": True,
                "tran": "usb",
                "model": "Kingston DataTraveler",
                "vendor": "Kingston",
                "type": "disk",
                "children": [{"name": "sda1", "mountpoint": "/media/user/USB"}],
            },
        ]
    }
    drives = DriveManager.parse_linux_lsblk(payload)
    assert len(drives) == 1
    assert drives[0].device_path == "/dev/sda"
    assert drives[0].mount_points == ("/media/user/USB",)


def test_windows_get_disk_parsing_single_and_list() -> None:
    single = {
        "Number": 2,
        "FriendlyName": "Corsair Voyager",
        "Manufacturer": "Corsair",
        "Size": 64_000_000_000,
        "IsBoot": False,
        "IsSystem": False,
        "BusType": "USB",
    }
    drives = DriveManager.parse_windows_disks(single)
    assert len(drives) == 1
    assert drives[0].device_path == "\\\\.\\PhysicalDrive2"
    assert drives[0].model == "Corsair Voyager"

    system_disk = {**single, "IsSystem": True}
    assert DriveManager.parse_windows_disks([system_disk]) == []


def test_mock_mode_returns_virtual_drive(monkeypatch) -> None:
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    drives = DriveManager().list_usb_drives()
    assert len(drives) == 1
    assert drives[0].is_mock is True
    assert drives[0].is_removable is True

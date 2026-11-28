"""Cross-platform removable USB drive detection (Windows, macOS, Linux)."""
from __future__ import annotations

import json
import logging
import os
import plistlib
import platform
import subprocess
from typing import Any, List, Optional

from reims_flasher.core.models import UsbDrive

logger = logging.getLogger(__name__)


class DriveManager:
    """Lists and inspects removable USB drives safely across Windows, macOS, and Linux."""

    def __init__(self, system_name: Optional[str] = None) -> None:
        self.system_name = (system_name or platform.system()).lower()

    def list_usb_drives(self) -> List[UsbDrive]:
        """Return only removable USB drives on the current OS."""
        if os.environ.get("REIMS_FLASHER_MOCK") == "1":
            return [
                UsbDrive(
                    device_path="/dev/mockusb0",
                    raw_device_path="/dev/rmockusb0",
                    model="Reims Virtual USB 3.0",
                    size_bytes=32 * 1024 * 1024 * 1024,
                    vendor="Reims",
                    is_removable=True,
                    is_mock=True,
                )
            ]

        if self.system_name == "darwin":
            return self._list_macos()
        if self.system_name == "linux":
            return self._list_linux()
        if self.system_name == "windows":
            return self._list_windows()
        logger.warning("Unsupported platform for USB detection: %s", self.system_name)
        return []

    def _list_macos(self) -> List[UsbDrive]:
        try:
            res = subprocess.run(
                ["diskutil", "list", "-plist", "external", "physical"],
                capture_output=True,
                check=True,
                timeout=10,
            )
            plist_data = plistlib.loads(res.stdout)
        except Exception as exc:
            logger.error("macOS diskutil list failed: %s", exc)
            return []

        whole_disks = plist_data.get("WholeDisks") or []
        drives: List[UsbDrive] = []
        for disk_id in whole_disks:
            dev_node = f"/dev/{disk_id}"
            try:
                info_res = subprocess.run(
                    ["diskutil", "info", "-plist", dev_node],
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
                info = plistlib.loads(info_res.stdout)
            except Exception as exc:
                logger.debug("Skipping %s: diskutil info failed (%s)", dev_node, exc)
                continue

            drive = self.parse_macos_disk_info(disk_id, info)
            if drive is not None:
                drives.append(drive)
        return drives

    @staticmethod
    def parse_macos_disk_info(disk_id: str, info: dict[str, Any]) -> Optional[UsbDrive]:
        """Parse `diskutil info -plist` dictionary into UsbDrive if safe & removable."""
        if info.get("Internal", True):
            return None
        if not info.get("WholeDisk", True):
            return None
        if not info.get("WritableMedia", False):
            return None

        protocol = str(info.get("BusProtocol", "")).upper()
        is_removable = bool(info.get("RemovableMedia", False) or info.get("Ejectable", False))
        if protocol and protocol != "USB" and not is_removable:
            return None

        size_bytes = int(info.get("TotalSize") or info.get("Size") or 0)
        if size_bytes <= 0:
            return None

        model = str(info.get("MediaName") or info.get("IORegistryEntryName") or disk_id).strip()
        vendor = str(info.get("MediaVendor") or "").strip()
        return UsbDrive(
            device_path=f"/dev/{disk_id}",
            raw_device_path=f"/dev/r{disk_id}",
            model=model,
            size_bytes=size_bytes,
            vendor=vendor,
            is_removable=True,
        )

    def _list_linux(self) -> List[UsbDrive]:
        try:
            res = subprocess.run(
                [
                    "lsblk",
                    "-J",
                    "-b",
                    "-o",
                    "NAME,SIZE,RM,TRAN,MODEL,VENDOR,MOUNTPOINT,TYPE",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            payload = json.loads(res.stdout)
        except Exception as exc:
            logger.error("Linux lsblk failed: %s", exc)
            return []
        return self.parse_linux_lsblk(payload)

    @staticmethod
    def parse_linux_lsblk(payload: dict[str, Any]) -> List[UsbDrive]:
        """Parse `lsblk -J -b` output and return only removable/USB whole disks."""
        devices = payload.get("blockdevices") or []
        drives: List[UsbDrive] = []
        for dev in devices:
            if str(dev.get("type", "")).lower() != "disk":
                continue

            rm_flag = dev.get("rm") in (True, 1, "1", "true")
            tran = str(dev.get("tran") or "").lower()
            if not (rm_flag or tran == "usb"):
                continue

            mount_points: list[str] = []
            if dev.get("mountpoint"):
                mount_points.append(str(dev["mountpoint"]))
            for child in dev.get("children") or []:
                mp = child.get("mountpoint")
                if mp:
                    mount_points.append(str(mp))

            # Extra safety: never expose a disk containing /, /boot, or /home
            if any(mp in ("/", "/boot", "/boot/efi", "/home") for mp in mount_points):
                continue

            name = str(dev.get("name", "")).strip()
            size_bytes = int(dev.get("size") or 0)
            if not name or size_bytes <= 0:
                continue

            model = str(dev.get("model") or name).strip()
            vendor = str(dev.get("vendor") or "").strip()
            dev_path = f"/dev/{name}"
            drives.append(
                UsbDrive(
                    device_path=dev_path,
                    raw_device_path=dev_path,
                    model=model,
                    size_bytes=size_bytes,
                    vendor=vendor,
                    mount_points=tuple(mount_points),
                    is_removable=True,
                )
            )
        return drives

    def _list_windows(self) -> List[UsbDrive]:
        ps_cmd = (
            "Get-Disk | Where-Object { $_.BusType -eq 'USB' -and $_.IsSystem -eq $false } | "
            "Select-Object Number,FriendlyName,Manufacturer,Size,IsBoot,IsSystem,BusType | "
            "ConvertTo-Json -Compress"
        )
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            raw = res.stdout.strip()
            if not raw:
                return []
            payload = json.loads(raw)
        except Exception as exc:
            logger.error("Windows Get-Disk failed: %s", exc)
            return []
        return self.parse_windows_disks(payload)

    @staticmethod
    def parse_windows_disks(payload: Any) -> List[UsbDrive]:
        """Parse PowerShell `Get-Disk | ConvertTo-Json` into UsbDrive objects."""
        items = payload if isinstance(payload, list) else [payload] if isinstance(payload, dict) else []
        drives: List[UsbDrive] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("IsSystem") or item.get("IsBoot"):
                continue
            bus_type = str(item.get("BusType") or "").upper()
            if bus_type and bus_type != "USB":
                continue

            number = item.get("Number")
            size_bytes = int(item.get("Size") or 0)
            if number is None or size_bytes <= 0:
                continue

            phys_path = f"\\\\.\\PhysicalDrive{int(number)}"
            model = str(item.get("FriendlyName") or f"USB Drive {number}").strip()
            vendor = str(item.get("Manufacturer") or "").strip()
            drives.append(
                UsbDrive(
                    device_path=phys_path,
                    raw_device_path=phys_path,
                    model=model,
                    size_bytes=size_bytes,
                    vendor=vendor,
                    is_removable=True,
                )
            )
        return drives

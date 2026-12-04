"""Data models and formatting helpers for Reims Flasher."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class FlashStage(str, Enum):
    """Stages of the ISO download and USB flashing pipeline."""

    IDLE = "idle"
    DOWNLOADING = "downloading"
    VERIFYING_DOWNLOAD = "verifying_download"
    UNMOUNTING = "unmounting"
    WRITING = "writing"
    SYNCING = "syncing"
    VERIFYING_WRITE = "verifying_write"
    DONE = "done"
    ERROR = "error"


@dataclass(frozen=True)
class UsbDrive:
    """Represents a removable USB storage device."""

    device_path: str
    raw_device_path: str
    model: str
    size_bytes: int
    vendor: str = ""
    mount_points: tuple[str, ...] = field(default_factory=tuple)
    is_removable: bool = True
    is_mock: bool = False

    @property
    def human_size(self) -> str:
        return format_bytes(self.size_bytes)


@dataclass(frozen=True)
class IsoRelease:
    """Represents a downloadable ISO release from GitHub Releases."""

    tag_name: str
    name: str
    asset_name: str
    download_url: str
    size_bytes: int
    sha256_url: Optional[str] = None
    expected_sha256: Optional[str] = None
    published_at: str = ""
    # "minimal" | "lubuntu" (vazio = inferir pelo nome do asset)
    flavor: str = ""

    @property
    def human_size(self) -> str:
        return format_bytes(self.size_bytes)


@dataclass(frozen=True)
class FlashProgress:
    """Progress update emitted during download, write, or verification."""

    stage: FlashStage
    bytes_done: int
    bytes_total: int
    speed_bps: float = 0.0
    message: str = ""

    @property
    def percent(self) -> int:
        if self.bytes_total <= 0:
            return 0
        return min(100, max(0, int((self.bytes_done * 100) / self.bytes_total)))


@dataclass(frozen=True)
class FlashResult:
    """Final outcome of a flash operation."""

    success: bool
    device_path: str
    iso_path: str
    bytes_written: int
    sha256: str = ""
    verified: bool = False
    error: Optional[str] = None


def format_bytes(num_bytes: int) -> str:
    """Format byte count into a human-readable string."""
    if num_bytes < 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(num_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"

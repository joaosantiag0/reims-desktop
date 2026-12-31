from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional


class VmStatus(str, Enum):
    RUNNING = "running"
    STOPPED = "stopped"
    ERROR = "error"
    STARTING = "starting"
    STOPPING = "stopping"


class GraphicsType(str, Enum):
    REIMS_VGPU = "reims-vgpu"
    VMWARE_SVGA = "vmware-svga"


@dataclass
class GpuDevice:
    name: str
    vendor_id: int
    device_id: int
    is_default: bool = False

    @property
    def id_string(self) -> str:
        return f"{self.vendor_id:#06x}:{self.device_id:#06x}"


@dataclass
class VmInfo:
    name: str
    status: VmStatus
    cpus: int
    memory_mib: int
    disk_path: str
    disk_size_gb: Optional[float] = None
    graphics: GraphicsType = GraphicsType.REIMS_VGPU
    gpu_name: Optional[str] = None
    macos_version: str = "macOS 26 Tahoe"
    ssh_port: Optional[int] = None
    pid: Optional[int] = None
    ip_address: Optional[str] = None
    vgpu_version: Optional[str] = None

    @property
    def memory_gib(self) -> float:
        return round(self.memory_mib / 1024, 1)


@dataclass
class DoctorHealth:
    kvm_ok: bool = True
    kvm_details: str = "/dev/kvm accessible with read/write permissions"
    udmabuf_ok: bool = True
    udmabuf_details: str = "/dev/udmabuf loaded in the kernel and accessible"
    vulkan_ok: bool = True
    vulkan_details: str = "Vulkan 1.3 driver detected"
    qemu_ok: bool = True
    qemu_details: str = "qemu-reims-vgpu binary installed and functional"
    kernel_ok: bool = True
    kernel_details: str = ""
    all_ok: bool = True

    def evaluate(self) -> bool:
        self.all_ok = (
            self.kvm_ok
            and self.udmabuf_ok
            and self.vulkan_ok
            and self.qemu_ok
            and self.kernel_ok
        )
        return self.all_ok


@dataclass
class VmSettings:
    cpus: int = 4
    memory_mib: int = 8192
    graphics: str = "reims-vgpu"
    gpu_name: Optional[str] = None
    displays: int = 1
    resolution: str = "1920x1080"
    refresh_rate: str = ""
    # A VM roda sempre em tela cheia (janela sem bordas); a opção de janela
    # foi removida a pedido.
    borderless: bool = True
    capture: bool = True
    audio_enabled: bool = True
    audio_backend: str = "auto"
    network_enabled: bool = True
    ssh_port: int = 0
    mac_address: str = ""
    # Host ports forwarded into the guest over user-mode networking, in the
    # upstream `--forward` spelling (e.g. "tcp:0.0.0.0:1445-:445").
    forwards: List[str] = field(default_factory=list)
    disk_controller: str = "ahci"
    logs_enabled: bool = False
    log_level: str = "info"
    stop_timeout_secs: int = 90
    extra_args: str = ""
    # Host folder exposed to the guest as a QEMU vvfat USB drive (exFAT/FAT
    # mountable by macOS without extra drivers). Rendered into extra_args.
    shared_folder: str = ""
    extra_env: Dict[str, str] = field(default_factory=dict)


@dataclass
class NewVmRequest:
    name: str
    macos_release: str
    cpus: int
    memory_mib: int
    disk_size_gb: float
    gpu: Optional[GpuDevice] = None
    use_online_installer: bool = True
    custom_installer_path: Optional[str] = None
    offline_installer: bool = False
    existing_disk_path: Optional[str] = None
    disk_mode: str = "copy"
    opencore_path: Optional[str] = None
    ipsw: Optional[str] = None
    vm_dir: Optional[str] = None
    graphics: str = "reims-vgpu"
    displays: int = 1
    resolution: Optional[str] = None
    refresh_rate: Optional[str] = None
    borderless: Optional[bool] = None
    audio_enabled: Optional[bool] = None
    network_enabled: Optional[bool] = None
    ssh_port: Optional[int] = None
    mac_address: Optional[str] = None
    forwards: List[str] = field(default_factory=list)
    prev_lang: str = ""
    logs_enabled: Optional[bool] = None
    usb_devices: List[str] = field(default_factory=list)
    vgpu_version: Optional[str] = None

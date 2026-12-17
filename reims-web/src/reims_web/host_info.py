"""Host hardware, storage, and VM log inspection helpers for Reims Web.

Collects real host metrics where the OS exposes them and returns `None` for
metrics that cannot be collected (e.g. NVK/nouveau VRAM or CPU temperature on
hosts without sysfs thermal sensors), so the UI never fabricates hardware data.
"""
from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

from reims_gui.core.ctl_client import build_upstream_set_cmd, parse_vm_toml_data
from reims_gui.core.models import VmInfo, VmSettings
from reims_gui.core.system_stats import read_cpu_temp_celsius


def _read_cpu_model() -> Optional[str]:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        for line in cpuinfo.read_text(errors="ignore").splitlines():
            if line.lower().startswith("model name"):
                _, val = line.split(":", 1)
                return val.strip()
    proc = platform.processor()
    return proc.strip() or None


def _read_cpu_temp_celsius() -> Optional[float]:
    return read_cpu_temp_celsius()


def _vms_root() -> Path:
    return Path.home() / ".local" / "share" / "reims-ctl" / "vms"


def _read_meminfo_bytes() -> Dict[str, Optional[int]]:
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        vals: Dict[str, int] = {}
        for line in meminfo.read_text(errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                vals[parts[0].rstrip(":")] = int(parts[1]) * 1024
        total = vals.get("MemTotal")
        avail = vals.get("MemAvailable", vals.get("MemFree"))
        if total is not None and avail is not None:
            return {
                "total_bytes": total,
                "available_bytes": avail,
                "used_bytes": max(0, total - avail),
            }
    return {"total_bytes": None, "available_bytes": None, "used_bytes": None}


def get_host_overview(vms: List[VmInfo], mock: bool = False) -> Dict[str, Any]:
    if mock:
        vm_ram_bytes = sum(v.memory_mib * 1024 * 1024 for v in vms)
        return {
            "hostname": "reims-dev-mock",
            "os": f"{platform.system()} {platform.release()} (mock)",
            "cpu": {
                "model": _read_cpu_model() or "Mock x86_64 CPU",
                "cores": os.cpu_count() or 8,
                "threads": os.cpu_count() or 8,
                "temp_celsius": None,
            },
            "memory": {
                "total_bytes": 16 * 1024**3,
                "used_bytes": 4 * 1024**3,
                "available_bytes": 12 * 1024**3,
                "vm_reserved_bytes": vm_ram_bytes,
            },
            "storage": {
                "total_bytes": 512 * 1024**3,
                "used_bytes": 148 * 1024**3,
                "available_bytes": 364 * 1024**3,
                "vm_used_bytes": 64 * 1024**3,
                "volumes_count": len(vms),
            },
        }

    mem = _read_meminfo_bytes()
    vm_ram_bytes = sum(v.memory_mib * 1024 * 1024 for v in vms)

    vms_dir = _vms_root()
    usage_target = vms_dir if vms_dir.exists() else Path.home()
    disk = shutil.disk_usage(usage_target)

    vm_used_bytes = 0
    volumes_count = 0
    if vms_dir.is_dir():
        for vm_dir in vms_dir.iterdir():
            if not vm_dir.is_dir():
                continue
            for img in vm_dir.iterdir():
                if img.suffix in (".qcow2", ".img", ".raw") and img.is_file():
                    volumes_count += 1
                    try:
                        vm_used_bytes += img.stat().st_size
                    except OSError:
                        pass

    threads = os.cpu_count() or 1
    return {
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "cpu": {
            "model": _read_cpu_model(),
            "cores": threads,
            "threads": threads,
            "temp_celsius": _read_cpu_temp_celsius(),
        },
        "memory": {
            **mem,
            "vm_reserved_bytes": vm_ram_bytes,
        },
        "storage": {
            "total_bytes": disk.total,
            "used_bytes": disk.used,
            "available_bytes": disk.free,
            "vm_used_bytes": vm_used_bytes,
            "volumes_count": volumes_count,
        },
    }


def read_vm_logs(
    name: str,
    tail_lines: int = 120,
    serial: bool = False,
    mock: bool = False,
) -> List[str]:
    if mock:
        if serial:
            return [
                f"[mock] Serial console for '{name}'",
                "[mock] OpenCore 1.0.x boot log",
            ]
        return [
            f"[mock] VM '{name}' initialized",
            "[mock] OpenCore EFI bootloader loaded",
            "[mock] reims-graphics-pci Vulkan surface ready",
        ]
    log_name = "serial.log" if serial else "qemu.log"
    log_path = _vms_root() / name / "logs" / log_name
    if not log_path.is_file():
        return []
    lines = log_path.read_text(errors="ignore").splitlines()
    return lines[-tail_lines:]


def _settings_to_dict(s: VmSettings) -> Dict[str, Any]:
    return {
        "cpus": s.cpus,
        "memory_mib": s.memory_mib,
        "graphics": s.graphics,
        "gpu_name": s.gpu_name,
        "displays": s.displays,
        "resolution": s.resolution,
        "refresh_rate": s.refresh_rate,
        "borderless": s.borderless,
        "capture": s.capture,
        "audio_enabled": s.audio_enabled,
        "audio_backend": s.audio_backend,
        "network_enabled": s.network_enabled,
        "ssh_port": s.ssh_port,
        "mac_address": s.mac_address,
        "forwards": list(s.forwards),
        "disk_controller": s.disk_controller,
        "logs_enabled": s.logs_enabled,
        "log_level": s.log_level,
        "stop_timeout_secs": s.stop_timeout_secs,
        "extra_args": s.extra_args,
        "shared_folder": s.shared_folder,
        "extra_env": dict(s.extra_env),
    }


def read_vm_settings(name: str, vm: Optional[VmInfo] = None, mock: bool = False) -> Dict[str, Any]:
    if mock or tomllib is None:
        return _settings_to_dict(
            VmSettings(
                cpus=vm.cpus if vm else 4,
                memory_mib=vm.memory_mib if vm else 8192,
                graphics=vm.graphics.value if vm else "reims-vgpu",
                gpu_name=vm.gpu_name if vm else None,
                ssh_port=vm.ssh_port or 0 if vm else 0,
            )
        )

    toml_path = _vms_root() / name / "vm.toml"
    if not toml_path.is_file():
        raise FileNotFoundError(f"vm.toml not found for {name}")

    data = tomllib.loads(toml_path.read_text(encoding="utf-8", errors="ignore"))
    return _settings_to_dict(parse_vm_toml_data(data, vm=vm))


def update_vm_settings(
    name: str,
    payload: Dict[str, Any],
    ctl_binary: str,
    mock: bool = False,
) -> Dict[str, Any]:
    raw_env = payload.get("extra_env") or {}
    extra_env = (
        {str(k).strip(): str(v) for k, v in raw_env.items() if str(k).strip()}
        if isinstance(raw_env, dict)
        else {}
    )
    raw_forwards = payload.get("forwards") or []
    if isinstance(raw_forwards, str):
        forwards = [line.strip() for line in raw_forwards.splitlines() if line.strip()]
    elif isinstance(raw_forwards, list):
        forwards = [str(f).strip() for f in raw_forwards if str(f).strip()]
    else:
        forwards = []
    settings = VmSettings(
        cpus=max(1, int(payload.get("cpus", 4))),
        memory_mib=max(2048, int(payload.get("memory_mib", 8192))),
        graphics=str(payload.get("graphics", "reims-vgpu"))
        if payload.get("graphics") in ("reims-vgpu", "vmware-svga")
        else "reims-vgpu",
        gpu_name=str(payload["gpu_name"]).strip() if payload.get("gpu_name") else None,
        displays=max(1, min(4, int(payload.get("displays", 1)))),
        resolution=str(payload.get("resolution") or "1920x1080").strip(),
        refresh_rate=str(payload.get("refresh_rate") or "").strip(),
        borderless=bool(payload.get("borderless", False)),
        capture=bool(payload.get("capture", True)),
        audio_enabled=bool(payload.get("audio_enabled", True)),
        audio_backend=str(payload.get("audio_backend") or "auto").strip(),
        network_enabled=bool(payload.get("network_enabled", True)),
        ssh_port=max(0, int(payload.get("ssh_port", 0) or 0)),
        mac_address=str(payload.get("mac_address") or "").strip(),
        forwards=forwards,
        disk_controller=str(payload.get("disk_controller", "ahci"))
        if payload.get("disk_controller") in ("ahci", "nvme", "virtio")
        else "ahci",
        logs_enabled=bool(payload.get("logs_enabled", False)),
        log_level=str(payload.get("log_level") or "info").strip(),
        stop_timeout_secs=max(0, int(payload.get("stop_timeout_secs", 90) or 0)),
        extra_args=str(payload.get("extra_args") or "").strip(),
        shared_folder=str(payload.get("shared_folder") or "").strip(),
        extra_env=extra_env,
    )
    if mock:
        return _settings_to_dict(settings)

    args = build_upstream_set_cmd(ctl_binary, name, settings)
    res = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "reims-ctl set failed").strip()
        raise RuntimeError(err)

    return read_vm_settings(name, mock=False)

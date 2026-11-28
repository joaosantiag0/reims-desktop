"""Portable host CPU/RAM/IO/thermal usage sampler for the Reims Control Center.

Lê o uso de CPU, RAM, I/O de disco, tráfego de rede, temperatura e GPU do host
de forma portátil e sem dependências obrigatórias:
- Linux (alvo do ReimsOS): /proc/stat, /proc/meminfo, /proc/diskstats,
  /proc/net/dev, /sys/class/hwmon, /sys/class/thermal e /sys/class/drm;
- macOS (ambiente de desenvolvimento): vm_stat/sysctl/top/netstat como melhor esforço;
- psutil é usado automaticamente quando instalado.

Todas as leituras são best-effort: em caso de falha ou sensor ausente, os campos
opcionais retornam None (sem fabricar valores) e `sample()` retorna None apenas
se CPU/RAM falharem completamente.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Set, Tuple

logger = logging.getLogger(__name__)


@dataclass
class SystemSample:
    """One host telemetry reading (CPU/RAM in 0-100%, optional IO and thermals)."""

    cpu_percent: float
    ram_percent: float
    ram_used_gb: float
    ram_total_gb: float
    disk_io_mbps: Optional[float] = None
    net_mbps: Optional[float] = None
    cpu_temp_celsius: Optional[float] = None
    gpu_percent: Optional[float] = None
    gpu_temp_celsius: Optional[float] = None


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, value))


def parse_proc_stat(text: str) -> Tuple[int, int]:
    """Parse /proc/stat aggregate "cpu" line -> (total_delta_units, idle_units).

    Returns cumulative counters (not a delta); the sampler subtracts the
    previous reading to compute the busy fraction between two samples.
    """
    for line in text.splitlines():
        if line.startswith("cpu "):
            fields = [int(f) for f in line.split()[1:] if f.isdigit()]
            if not fields:
                break
            # user nice system idle iowait irq softirq steal ...
            idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
            total = sum(fields)
            return total, idle
    raise ValueError("no aggregate 'cpu' line in /proc/stat")


def parse_proc_meminfo(text: str) -> Tuple[int, int]:
    """Parse /proc/meminfo -> (total_kib, available_kib)."""
    total_kib = available_kib = None
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            total_kib = int(line.split()[1])
        elif line.startswith("MemAvailable:"):
            available_kib = int(line.split()[1])
    if total_kib is None or available_kib is None:
        raise ValueError("MemTotal/MemAvailable missing in /proc/meminfo")
    return total_kib, available_kib


def parse_vm_stat(text: str) -> Tuple[float, float]:
    """Parse macOS `vm_stat` output -> (used_gb, total_gb), best-effort."""
    page_size = 4096.0
    m = re.search(r"page size of (\d+) bytes", text)
    if m:
        page_size = float(m.group(1))

    def pages(key: str) -> float:
        m = re.search(rf"^{re.escape(key)}:\s+(\d+)", text, re.MULTILINE)
        return float(m.group(1)) if m else 0.0

    total_b = 0.0
    try:
        out = subprocess.run(
            ["sysctl", "-n", "hw.memsize"],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        )
        total_b = float(out.stdout.strip())
    except Exception as e:
        logger.debug(f"sysctl hw.memsize failed: {e}")

    if total_b <= 0:
        # Sem sysctl (ex.: CI Linux, mocks): estima o total somando as classes
        # principais de páginas do próprio vm_stat — suficiente para testes e
        # ambientes onde o sysctl BSD não existe.
        total_b = (
            pages("Pages free")
            + pages("Pages active")
            + pages("Pages inactive")
            + pages("Pages speculative")
            + pages("Pages wired down")
            + pages("Pages compressed")
            + pages("Pages purgeable")
            + pages("Pages occupied by compressor")
        ) * page_size

    if total_b <= 0:
        raise ValueError("could not determine total RAM via sysctl")

    # Available ~= free + inactive + speculative (what macOS can hand out fast).
    available_b = (pages("Pages free") + pages("Pages inactive") + pages("Pages speculative")) * page_size
    used_b = max(0.0, total_b - available_b)
    return used_b / (1024 ** 3), total_b / (1024 ** 3)


def parse_top_cpu(text: str) -> float:
    """Parse macOS `top -l 1 -n 0` "CPU usage" line -> busy percent."""
    m = re.search(r"CPU usage:\s*([\d.]+)%\s*user,\s*([\d.]+)%\s*sys,\s*([\d.]+)%\s*idle", text)
    if not m:
        raise ValueError("no 'CPU usage' line in top output")
    user, sys_, idle = (float(m.group(i)) for i in (1, 2, 3))
    return _clamp(user + sys_)


def parse_proc_diskstats(text: str, block_devices: Optional[Set[str]] = None) -> int:
    """Parse /proc/diskstats -> cumulative bytes (read + written) across whole disks.

    When `block_devices` is provided, only devices in that set are summed.
    Otherwise, partitions/virtual devices (loop, ram, zram, dm-) are filtered out
    using common Linux naming heuristics so callers don't double-count partitions.
    """
    total_sectors = 0
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 10:
            continue
        dev = parts[2]
        if block_devices is not None:
            if dev not in block_devices:
                continue
        else:
            if dev.startswith(("loop", "ram", "zram", "dm-", "sr", "fd")):
                continue
            # Skip partition suffixes like sda1, nvme0n1p1, mmcblk0p1
            if re.match(r"^(sd[a-z]+|vd[a-z]+|hd[a-z]+|xvd[a-z]+)\d+$", dev):
                continue
            if re.match(r"^(nvme\d+n\d+|mmcblk\d+)p\d+$", dev):
                continue
        try:
            sectors_read = int(parts[5])
            sectors_written = int(parts[9])
            total_sectors += sectors_read + sectors_written
        except ValueError:
            continue
    return total_sectors * 512


def parse_proc_net_dev(text: str) -> int:
    """Parse /proc/net/dev -> cumulative bytes (rx + tx) across non-loopback interfaces."""
    total_bytes = 0
    for line in text.splitlines():
        if ":" not in line:
            continue
        iface, rest = line.split(":", 1)
        iface = iface.strip()
        if not iface or iface == "lo":
            continue
        fields = rest.split()
        if len(fields) < 9:
            continue
        try:
            rx_bytes = int(fields[0])
            tx_bytes = int(fields[8])
            total_bytes += rx_bytes + tx_bytes
        except ValueError:
            continue
    return total_bytes


def parse_netstat_ib_macos(text: str) -> int:
    """Parse macOS `netstat -ibn` -> cumulative bytes (Ibytes + Obytes) for Link# rows."""
    lines = text.splitlines()
    if not lines:
        return 0
    headers = lines[0].split()
    try:
        ib_idx = headers.index("Ibytes")
        ob_idx = headers.index("Obytes")
    except ValueError:
        return 0
    seen_ifaces: Set[str] = set()
    total = 0
    for line in lines[1:]:
        parts = line.split()
        if len(parts) <= max(ib_idx, ob_idx):
            continue
        iface = parts[0]
        if iface.startswith("lo") or iface in seen_ifaces:
            continue
        # Only count the <Link#N> row so we don't sum per-address duplicates
        if not any(p.startswith("<Link#") for p in parts[:4]):
            continue
        try:
            total += int(parts[ib_idx]) + int(parts[ob_idx])
            seen_ifaces.add(iface)
        except ValueError:
            continue
    return total


def _parse_millidegrees(raw_text: str) -> Optional[float]:
    try:
        raw = int(raw_text.strip())
    except ValueError:
        return None
    c = raw / 1000.0 if raw > 200 else float(raw)
    if 0.0 < c < 130.0:
        return round(c, 1)
    return None


_CPU_HWMON_NAMES = frozenset({"coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz", "thinkpad", "dell_smm"})


def read_cpu_temp_celsius(
    hwmon_root: Path = Path("/sys/class/hwmon"),
    thermal_root: Path = Path("/sys/class/thermal"),
) -> Optional[float]:
    """Read host CPU temperature in Celsius from Linux hwmon/thermal_zone sysfs."""
    preferred: Optional[float] = None
    fallback: Optional[float] = None

    if hwmon_root.is_dir():
        for hwmon in sorted(hwmon_root.glob("hwmon*")):
            name_file = hwmon / "name"
            sensor_name = name_file.read_text(errors="ignore").strip().lower() if name_file.is_file() else ""
            is_cpu = sensor_name in _CPU_HWMON_NAMES
            # Skip known GPU/NVMe hwmon devices when looking for CPU temp
            if sensor_name in ("amdgpu", "nouveau", "nvidia", "radeon", "nvme"):
                continue
            for temp_file in sorted(hwmon.glob("temp*_input")):
                val = _parse_millidegrees(temp_file.read_text(errors="ignore"))
                if val is None:
                    continue
                if is_cpu:
                    if preferred is None or val > preferred:
                        preferred = val
                elif fallback is None or val > fallback:
                    fallback = val

    if preferred is not None:
        return preferred

    if thermal_root.is_dir():
        for zone in sorted(thermal_root.glob("thermal_zone*")):
            temp_file = zone / "temp"
            if not temp_file.is_file():
                continue
            val = _parse_millidegrees(temp_file.read_text(errors="ignore"))
            if val is None:
                continue
            type_file = zone / "type"
            ztype = type_file.read_text(errors="ignore").strip().lower() if type_file.is_file() else ""
            if any(k in ztype for k in ("x86_pkg", "cpu", "tctl", "core", "acpitz")):
                if preferred is None or val > preferred:
                    preferred = val
            elif fallback is None or val > fallback:
                fallback = val

    return preferred if preferred is not None else fallback


def read_gpu_telemetry(drm_root: Path = Path("/sys/class/drm")) -> Tuple[Optional[float], Optional[float]]:
    """Best-effort host GPU utilization (%) and temperature (°C) on Linux."""
    gpu_percent: Optional[float] = None
    gpu_temp: Optional[float] = None

    if drm_root.is_dir():
        for card in sorted(drm_root.glob("card[0-9]*")):
            dev_dir = card / "device"
            if not dev_dir.is_dir():
                continue
            busy_file = dev_dir / "gpu_busy_percent"
            if gpu_percent is None and busy_file.is_file():
                try:
                    gpu_percent = _clamp(float(busy_file.read_text(errors="ignore").strip()))
                except ValueError:
                    pass
            hwmon_dir = dev_dir / "hwmon"
            if gpu_temp is None and hwmon_dir.is_dir():
                for hw in sorted(hwmon_dir.glob("hwmon*")):
                    for temp_file in sorted(hw.glob("temp*_input")):
                        val = _parse_millidegrees(temp_file.read_text(errors="ignore"))
                        if val is not None:
                            gpu_temp = val
                            break
                    if gpu_temp is not None:
                        break

    if (gpu_percent is None or gpu_temp is None) and shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=utilization.gpu,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=True,
            ).stdout.strip()
            first_line = out.splitlines()[0] if out else ""
            parts = [p.strip() for p in first_line.split(",")]
            if len(parts) >= 2:
                if gpu_percent is None and parts[0].replace(".", "", 1).isdigit():
                    gpu_percent = _clamp(float(parts[0]))
                if gpu_temp is None and parts[1].replace(".", "", 1).isdigit():
                    t_val = float(parts[1])
                    if 0.0 < t_val < 130.0:
                        gpu_temp = round(t_val, 1)
        except Exception:
            pass

    return gpu_percent, gpu_temp


class SystemStatsSampler:
    """Reads host CPU/RAM/IO/thermal usage. Call `sample()` periodically (e.g. every 4 s)."""

    def __init__(self) -> None:
        self._prev_cpu: Optional[Tuple[int, int]] = None
        self._prev_disk: Optional[Tuple[float, int]] = None
        self._prev_net: Optional[Tuple[float, int]] = None
        self._sample_psutil: Optional[SystemSample] = None

    def _compute_rate_mbps(
        self,
        prev: Optional[Tuple[float, int]],
        now: float,
        total_bytes: Optional[int],
        *,
        bits: bool = False,
    ) -> Tuple[Optional[float], Optional[Tuple[float, int]]]:
        if total_bytes is None:
            return None, prev
        if prev is None:
            return 0.0, (now, total_bytes)
        prev_t, prev_b = prev
        dt = now - prev_t
        if dt <= 0 or total_bytes < prev_b:
            return 0.0, (now, total_bytes)
        delta_b = total_bytes - prev_b
        rate = (delta_b * 8.0 / (dt * 1_000_000.0)) if bits else (delta_b / (dt * 1024.0 * 1024.0))
        return round(rate, 2), (now, total_bytes)

    def sample(self) -> Optional[SystemSample]:
        try:
            if self._try_psutil():
                return self._sample_psutil
            if os.path.exists("/proc/stat") and os.path.exists("/proc/meminfo"):
                return self._sample_proc()
            if os.uname().sysname == "Darwin":
                return self._sample_macos()
        except Exception as e:
            logger.debug(f"system stats sample failed: {e}")
        return None

    # --- psutil (opcional) -------------------------------------------------
    def _try_psutil(self) -> bool:
        try:
            import psutil  # type: ignore
        except ImportError:
            return False
        now = time.monotonic()
        vm = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=None)
        if cpu <= 0 and self._prev_cpu is None:
            # Primeira chamada do psutil sempre devolve 0.0; use 0.5 s bloqueante
            # apenas uma vez para sembrar a medição.
            cpu = psutil.cpu_percent(interval=0.5)

        disk_bytes: Optional[int] = None
        try:
            dio = psutil.disk_io_counters()
            if dio is not None:
                disk_bytes = int(dio.read_bytes + dio.write_bytes)
        except Exception:
            pass
        disk_io_mbps, self._prev_disk = self._compute_rate_mbps(self._prev_disk, now, disk_bytes, bits=False)

        net_bytes: Optional[int] = None
        try:
            nio = psutil.net_io_counters()
            if nio is not None:
                net_bytes = int(nio.bytes_sent + nio.bytes_recv)
        except Exception:
            pass
        net_mbps, self._prev_net = self._compute_rate_mbps(self._prev_net, now, net_bytes, bits=True)

        cpu_temp = read_cpu_temp_celsius()
        if cpu_temp is None and hasattr(psutil, "sensors_temperatures"):
            try:
                temps = psutil.sensors_temperatures() or {}
                for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz"):
                    entries = temps.get(key)
                    if entries:
                        vals = [e.current for e in entries if e.current and 0 < e.current < 130]
                        if vals:
                            cpu_temp = round(max(vals), 1)
                            break
            except Exception:
                pass

        gpu_percent, gpu_temp = read_gpu_telemetry()

        self._sample_psutil = SystemSample(
            cpu_percent=_clamp(float(cpu)),
            ram_percent=_clamp(float(vm.percent)),
            ram_used_gb=float(vm.used) / (1024 ** 3),
            ram_total_gb=float(vm.total) / (1024 ** 3),
            disk_io_mbps=disk_io_mbps,
            net_mbps=net_mbps,
            cpu_temp_celsius=cpu_temp,
            gpu_percent=gpu_percent,
            gpu_temp_celsius=gpu_temp,
        )
        return True

    # --- Linux /proc --------------------------------------------------------
    def _sample_proc(self) -> SystemSample:
        now = time.monotonic()
        with open("/proc/stat", "r", encoding="utf-8") as f:
            total, idle = parse_proc_stat(f.read())
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            total_kib, available_kib = parse_proc_meminfo(f.read())

        cpu_percent = 0.0
        if self._prev_cpu is not None:
            d_total = total - self._prev_cpu[0]
            d_idle = idle - self._prev_cpu[1]
            if d_total > 0:
                cpu_percent = _clamp(100.0 * (1.0 - d_idle / d_total))
        self._prev_cpu = (total, idle)

        disk_bytes: Optional[int] = None
        if os.path.exists("/proc/diskstats"):
            try:
                sys_block = Path("/sys/block")
                block_devs: Optional[Set[str]] = None
                if sys_block.is_dir():
                    block_devs = {
                        p.name
                        for p in sys_block.iterdir()
                        if not p.name.startswith(("loop", "ram", "zram"))
                    }
                with open("/proc/diskstats", "r", encoding="utf-8") as f:
                    disk_bytes = parse_proc_diskstats(f.read(), block_devices=block_devs)
            except Exception:
                pass
        disk_io_mbps, self._prev_disk = self._compute_rate_mbps(self._prev_disk, now, disk_bytes, bits=False)

        net_bytes: Optional[int] = None
        if os.path.exists("/proc/net/dev"):
            try:
                with open("/proc/net/dev", "r", encoding="utf-8") as f:
                    net_bytes = parse_proc_net_dev(f.read())
            except Exception:
                pass
        net_mbps, self._prev_net = self._compute_rate_mbps(self._prev_net, now, net_bytes, bits=True)

        cpu_temp = read_cpu_temp_celsius()
        gpu_percent, gpu_temp = read_gpu_telemetry()

        total_gb = total_kib / (1024 ** 2)
        used_gb = (total_kib - available_kib) / (1024 ** 2)
        return SystemSample(
            cpu_percent=cpu_percent,
            ram_percent=_clamp(100.0 * used_gb / total_gb) if total_gb > 0 else 0.0,
            ram_used_gb=used_gb,
            ram_total_gb=total_gb,
            disk_io_mbps=disk_io_mbps,
            net_mbps=net_mbps,
            cpu_temp_celsius=cpu_temp,
            gpu_percent=gpu_percent,
            gpu_temp_celsius=gpu_temp,
        )

    # --- macOS (ambiente de dev) --------------------------------------------
    def _sample_macos(self) -> SystemSample:
        now = time.monotonic()
        used_gb, total_gb = parse_vm_stat(
            subprocess.run(
                ["vm_stat"], capture_output=True, text=True, timeout=5, check=True
            ).stdout
        )
        cpu_percent = 0.0
        try:
            top_out = subprocess.run(
                ["top", "-l", "1", "-n", "0"],
                capture_output=True,
                text=True,
                timeout=8,
                check=True,
            ).stdout
            cpu_percent = parse_top_cpu(top_out)
        except Exception as e:
            logger.debug(f"macOS top CPU read failed: {e}")

        net_bytes: Optional[int] = None
        try:
            net_out = subprocess.run(
                ["netstat", "-ibn"],
                capture_output=True,
                text=True,
                timeout=3,
                check=True,
            ).stdout
            net_bytes = parse_netstat_ib_macos(net_out)
        except Exception:
            pass
        net_mbps, self._prev_net = self._compute_rate_mbps(self._prev_net, now, net_bytes, bits=True)

        if total_gb <= 0:
            raise ValueError("macOS RAM total unavailable")
        return SystemSample(
            cpu_percent=cpu_percent,
            ram_percent=_clamp(100.0 * used_gb / total_gb),
            ram_used_gb=used_gb,
            ram_total_gb=total_gb,
            disk_io_mbps=None,
            net_mbps=net_mbps,
            cpu_temp_celsius=None,
            gpu_percent=None,
            gpu_temp_celsius=None,
        )

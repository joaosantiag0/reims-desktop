from __future__ import annotations
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

from reims_gui.core.models import (
    DoctorHealth,
    GpuDevice,
    GraphicsType,
    NewVmRequest,
    VmInfo,
    VmSettings,
    VmStatus,
)
from reims_gui.core.vm_network import resolve_vm_ip
from reims_gui.core import vgpu_versions, version_caps
from reims_gui.core.snapshots import SnapshotManager
from reims_gui.i18n.translator import t

logger = logging.getLogger(__name__)

# Marker in `reims-ctl --help` of the upstream Rust tool (steelbrain/reims-vgpu),
# whose CLI differs from the bundled `reims-desktop-ctl` bash fallback.
UPSTREAM_HELP_MARKER = "reims-vgpu"

# Flags each backend's `create` accepts. Read from `create --help` as a second
# signal: the marker above is only present while upstream's top-level `about`
# text mentions the project name, and a build that words it differently made
# the GUI send `--memory-mib` to the Rust binary ("unexpected argument"). Asking
# the CLI what it accepts is not tied to any version's help wording.
UPSTREAM_CREATE_FLAGS = ("--macos", "--ipsw", "--disk-size", "--opencore", "--capture")
DESKTOP_CREATE_FLAGS = ("--memory-mib", "--disk-gb")

# What the Rust binary answers when it is handed the bash fallback's flags.
UPSTREAM_REJECTS_DESKTOP_FLAGS = re.compile(r"unexpected argument '--(?:memory-mib|disk-gb)'")
# GUI release names -> values upstream `create --macos` accepts (a name like
# "tahoe", or a number: Sequoia is 15, Sonoma is 14, Ventura is 13).
MACOS_RELEASE_MAP: Dict[str, str] = {
    "latest": "latest",
    "tahoe": "tahoe",
    "26": "tahoe",
    "sequoia": "15",
    "15": "15",
    "sonoma": "14",
    "14": "14",
    "ventura": "13",
    "13": "13",
}

GOLDEN_GATE_RELEASES = {"golden-gate", "goldengate", "golden_gate", "27", "26b131"}


def is_golden_gate_release(release: Any) -> bool:
    value = str(release or "").strip().lower().replace(" ", "-")
    return value in GOLDEN_GATE_RELEASES or "golden gate" in value


def build_golden_gate_create_cmd(binary_path: str, req: NewVmRequest) -> List[str]:
    """Map a Golden Gate NewVmRequest onto `reims-golden-gate build` flags."""
    cmd = [binary_path, "build", "--ipsw", str(req.ipsw or ""), "--name", str(req.name)]
    cmd += ["--cpus", str(int(req.cpus))]
    memory_mib = int(req.memory_mib)
    if memory_mib % 1024 == 0:
        cmd += ["--memory", f"{memory_mib // 1024}G"]
    else:
        cmd += ["--memory", f"{memory_mib}M"]
    gpu_name = req.gpu.name.strip() if req.gpu and req.gpu.name else "auto"
    cmd += ["--gpu", gpu_name or "auto"]
    if req.ssh_port and int(req.ssh_port) > 0:
        cmd += ["--ssh-port", str(int(req.ssh_port))]
    if req.resolution:
        cmd += ["--resolution", str(req.resolution).strip()]
    cmd += ["--borderless", "true"]
    out_dir = Path.home() / ".local/share/reims-ctl/golden-gate" / str(req.name)
    cmd += ["--out-dir", str(out_dir)]
    return cmd


# VM-mode helper (reims-desktop-suspend): pauses/kills the LXQt desktop while a
# VM runs and restores it afterwards, freeing CPU/RAM for the guest. Best-effort
# and idempotent: safe to call regardless of backend (the bundled bash ctl also
# does this on its own).
_SUSPEND_BINARY_CANDIDATES = (
    "/usr/bin/reims-desktop-suspend",
    "reims-desktop-suspend",
)


def find_suspend_binary() -> Optional[str]:
    path = os.environ.get("REIMS_SUSPEND_BIN") or ""
    if path and (os.path.isfile(path) and os.access(path, os.X_OK)):
        return path
    for candidate in _SUSPEND_BINARY_CANDIDATES:
        resolved = shutil.which(candidate) if "/" not in candidate else candidate
        if resolved and os.path.isfile(resolved) and os.access(resolved, os.X_OK):
            return resolved
    return None


def suspend_desktop_for_vm() -> None:
    """Pause/kill the desktop right before a VM starts (best-effort, silent)."""
    binary = find_suspend_binary()
    if not binary:
        return
    try:
        env = dict(os.environ)
        env.setdefault("REIMS_VM_MODE", "kill")
        subprocess.run(
            [binary, "pause"],
            check=False,
            timeout=15,
            env=env,
            capture_output=True,
            text=True,
        )
        logger.info("VM mode: desktop suspended for VM run")
    except Exception as e:  # pragma: no cover - defensive: never block VM start
        logger.debug(f"VM mode: could not suspend desktop: {e}")


def resume_desktop_after_vm() -> bool:
    """Restore the desktop after a VM stops (best-effort, silent).

    Returns True when the helper accepted the resume call.
    """
    binary = find_suspend_binary()
    if not binary:
        return False
    try:
        res = subprocess.run(
            [binary, "resume"],
            check=False,
            timeout=30,
            capture_output=True,
            text=True,
        )
        logger.info("VM mode: desktop restored after VM stop")
        return res.returncode == 0
    except Exception as e:  # pragma: no cover - defensive: never block VM stop
        logger.debug(f"VM mode: could not restore desktop: {e}")
        return False


# Desktop states reported by `reims-desktop-suspend status` (and this module).
DESKTOP_STATE_RUNNING = "running"
DESKTOP_STATE_SUSPENDED = "suspended"
DESKTOP_STATE_UNAVAILABLE = "unavailable"


def desktop_vm_mode_status(timeout: float = 5.0) -> str:
    """Return the desktop state left by VM mode.

    One of DESKTOP_STATE_RUNNING (desktop is up), DESKTOP_STATE_SUSPENDED
    (a VM run paused/killed the desktop and it was never restored) or
    DESKTOP_STATE_UNAVAILABLE (helper not installed / call failed).
    """
    binary = find_suspend_binary()
    if not binary:
        return DESKTOP_STATE_UNAVAILABLE
    try:
        res = subprocess.run(
            [binary, "status"],
            check=False,
            timeout=timeout,
            capture_output=True,
            text=True,
        )
    except Exception as e:
        logger.debug(f"VM mode: could not query desktop status: {e}")
        return DESKTOP_STATE_UNAVAILABLE
    out = ((res.stdout or "") + (res.stderr or "")).strip().lower()
    if out.startswith("paused") or "suspended" in out:
        return DESKTOP_STATE_SUSPENDED
    if out.startswith("running") or out.startswith("active"):
        return DESKTOP_STATE_RUNNING
    return DESKTOP_STATE_UNAVAILABLE


def ensure_desktop_restored() -> bool:
    """Restore the desktop only when VM mode left it suspended.

    Safe to call at any time: a healthy desktop is never touched. Returns True
    when a suspended desktop was actually brought back.
    """
    if desktop_vm_mode_status() != DESKTOP_STATE_SUSPENDED:
        return False
    resume_desktop_after_vm()
    return desktop_vm_mode_status() != DESKTOP_STATE_SUSPENDED


def _cli_help_text(binary_path: str, *args: str, timeout: float = 5.0) -> str:
    """Return the combined stdout/stderr of `<binary> [args] --help`."""
    try:
        res = subprocess.run(
            [binary_path, *args, "--help"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except Exception:
        return ""
    return (res.stdout or "") + (res.stderr or "")


_SET_HELP_CACHE: Dict[str, str] = {}


def _set_help_text(binary_path: str) -> str:
    """Return `<binary> set --help`, cached per binary path.

    Upstream `reims-ctl set` does not accept `--capture`; older builds and
    forks that do advertise it in their help. Checking the help lets the
    settings dialog work with both instead of failing every save with
    `unexpected argument '--capture'`.
    """
    if binary_path not in _SET_HELP_CACHE:
        _SET_HELP_CACHE[binary_path] = _cli_help_text(binary_path, "set")
    return _SET_HELP_CACHE[binary_path]


def detect_ctl_backend(binary_path: str) -> str:
    """Return "upstream" for the Rust reims-ctl, "desktop" for the bash fallback.

    Two signals, in order: the project marker in the top-level help, then the
    flags `create` accepts. The second exists because builds whose `about` line
    does not say "reims-vgpu" were silently treated as the bash fallback, and
    every create then failed with `unexpected argument '--memory-mib'`.
    """
    top_help = _cli_help_text(binary_path)
    if UPSTREAM_HELP_MARKER in top_help:
        return "upstream"

    create_help = _cli_help_text(binary_path, "create")
    if any(flag in create_help for flag in DESKTOP_CREATE_FLAGS):
        return "desktop"
    if any(flag in create_help for flag in UPSTREAM_CREATE_FLAGS):
        return "upstream"
    return "desktop"


def _parse_mib(value: str) -> Optional[int]:
    """Parse an upstream size string such as "16G", "512M" or "8192" into MiB."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([GgMm]?)", str(value).strip())
    if not m:
        return None
    number = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "g":
        return int(number * 1024)
    if unit == "m":
        return int(number)
    # A bare number is KiB in upstream's format_mib output; treat it as MiB anyway.
    return int(number)


def format_disk_size(value: Any) -> str:
    """Format a disk size in GB compactly ("100" or "100.5")."""
    try:
        disk_gb = float(value)
    except (TypeError, ValueError):
        return "100"
    if abs(disk_gb - round(disk_gb)) < 0.005:
        return str(int(round(disk_gb)))
    return f"{disk_gb:g}"


def parse_upstream_doctor(output: str) -> Tuple[Dict[str, bool], Dict[str, str]]:
    """Parse upstream `doctor` lines: "ok  <what>: <detail>" / "FAIL <what>: <detail>".

    A key appears with qualifiers too: upstream prints ``qemu:`` for the host's
    own emulator and then ``qemu for vmapple-arm64 VMs:`` which can FAIL on
    x86-64 hosts simply because no aarch64 binary is installed. A substring
    match with last-line-wins reported the healthy x86-64 QEMU as broken and
    blocked every VM start. The exact ``<what> == <key>`` line is authoritative;
    a qualified line only fills the key when no exact one exists.
    """
    ok: Dict[str, bool] = {"kvm": False, "udmabuf": False, "vulkan": False, "qemu": False, "kernel": True}
    details: Dict[str, str] = {}
    for raw in output.splitlines():
        m = re.match(r"^(ok|FAIL)\s+(.+?):\s*(.*)$", raw.strip())
        if not m:
            continue
        passed = m.group(1) == "ok"
        what = m.group(2).strip().lower()
        detail = m.group(3).strip()
        for key in ok:
            if what == key:
                ok[key] = passed
                details[key] = detail
            elif key in what and key not in details:
                # Qualified line (e.g. "qemu for vmapple-arm64 VMs"): keep the
                # detail, but never let it override the exact line above.
                ok[key] = passed
                details[key] = detail
    return ok, details


def parse_desktop_doctor(output: str) -> Tuple[Dict[str, bool], Dict[str, str]]:
    """Heuristic parse of the bundled bash ctl's `doctor` output."""
    low = output.lower()
    ok = {
        "kvm": "kvm" not in low or "ok" in low,
        "udmabuf": "udmabuf" in low and "error" not in low,
        "vulkan": "vulkan" in low and "error" not in low,
        "qemu": "qemu" in low and "error" not in low,
        # O stub não checa kernel; não inventa uma falha aqui.
        "kernel": True,
    }
    return ok, {}


def parse_upstream_gpus(output: str) -> List[GpuDevice]:
    """Parse upstream `gpus` lines: " 1. Name  [10de:2520]  /path/icd.json"."""
    gpus: List[GpuDevice] = []
    for raw in output.splitlines():
        m = re.match(
            r"^\s*\d+\.\s+(.+?)\s+\[([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\]",
            raw.strip(),
        )
        if not m:
            continue
        try:
            vendor_id = int(m.group(2), 16)
            device_id = int(m.group(3), 16)
        except ValueError:
            vendor_id = device_id = 0
        gpus.append(
            GpuDevice(
                name=m.group(1).strip(),
                vendor_id=vendor_id,
                device_id=device_id,
                is_default=len(gpus) == 0,
            )
        )
    return gpus


def parse_desktop_gpus(output: str) -> List[GpuDevice]:
    """Parse the bundled bash ctl's `gpus` lines: "[vendor:device] Name"."""
    gpus: List[GpuDevice] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or not line.startswith("["):
            continue
        m = re.match(r"^\[([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\]\s*(.*)$", line)
        if not m:
            continue
        try:
            vendor_id = int(m.group(1), 16)
            device_id = int(m.group(2), 16)
        except ValueError:
            vendor_id = device_id = 0
        gpus.append(
            GpuDevice(
                name=m.group(3).strip() or m.group(0),
                vendor_id=vendor_id,
                device_id=device_id,
                is_default=len(gpus) == 0,
            )
        )
    return gpus


_USB_LINE_RE = re.compile(
    r"^\s*\d+\.\s+(?:\[(?P<mark>[^\]]*)\]\s+)?"
    r"(?P<name>.+?)\s+\[(?P<vendor>[0-9a-fA-F]{4}):(?P<product>[0-9a-fA-F]{4})\]"
    r"(?:\s+(?P<rest>.*))?$"
)
_ATTACHED_MARKERS = frozenset({"x", "✓", "*", "+"})
_USB_PORT_RE = re.compile(r"^\d+-\d+(?:\.\d+)*$")


def parse_usb_devices(output: str) -> List[Dict[str, Any]]:
    """Parse upstream `reims-ctl usb [VM]` lines.

    Examples:
      " 1. SanDisk Cruzer Blade  [0781:5567]  storage, you can't open it"
      " 1. [ ] SanDisk Cruzer Blade  [0781:5567]  storage, you can't open it"
      " 1. [x] SanDisk Cruzer Blade  [0781:5567]  storage, you can't open it"
    """
    devices: List[Dict[str, Any]] = []
    for raw in output.splitlines():
        m = _USB_LINE_RE.match(raw)
        if not m:
            continue
        mark = (m.group("mark") or "").strip()
        rest = (m.group("rest") or "").strip()
        port = ""
        if rest:
            first = rest.split(None, 1)[0]
            if _USB_PORT_RE.match(first):
                port = first
        devices.append(
            {
                "id": f"{m.group('vendor').lower()}:{m.group('product').lower()}",
                "name": m.group("name").strip(),
                "port": port,
                "attached": bool(mark) and mark.lower() in _ATTACHED_MARKERS,
            }
        )
    return devices


_DISK_LINE_RE = re.compile(
    r"^\s*\d+\.\s+(?:\[(?P<mark>[^\]]*)\]\s+)?"
    r"(?P<name>.+?)\s+(?P<path>/dev/\S+)(?:\s+\(.*\))?\s*$"
)


def parse_host_disks(output: str) -> List[Dict[str, Any]]:
    """Parse upstream `reims-ctl disks [VM]` lines."""
    disks: List[Dict[str, Any]] = []
    for raw in output.splitlines():
        m = _DISK_LINE_RE.match(raw)
        if not m:
            continue
        mark = (m.group("mark") or "").strip()
        disks.append(
            {
                "path": m.group("path").strip(),
                "name": m.group("name").strip(),
                "attached": bool(mark) and mark.lower() in _ATTACHED_MARKERS,
            }
        )
    return disks


def parse_upstream_show(text: str) -> Dict[str, str]:
    """Parse upstream `show NAME`: indented key/value lines under the VM's name."""
    fields: Dict[str, str] = {}
    for raw in text.splitlines():
        m = re.match(r"^\s+([a-z ]+?)\s{2,}(.+?)\s*$", raw)
        if m:
            fields[m.group(1).strip()] = m.group(2)
    return fields


def _read_upstream_network_info(directory: str) -> Tuple[bool, Optional[int], Optional[str]]:
    """Read network settings (enabled, ssh_port, mac) from `vm.toml` if present."""
    if not directory:
        return True, None, None
    toml_path = os.path.join(directory, "vm.toml")
    if not os.path.isfile(toml_path):
        return True, None, None
    try:
        if tomllib is not None:
            with open(toml_path, "rb") as fh:
                data = tomllib.load(fh)
            net = data.get("network", {})
            if not isinstance(net, dict):
                return True, None, None
            enabled = bool(net.get("enabled", True))
            raw_ssh = net.get("ssh_port")
            ssh_port = int(raw_ssh) if raw_ssh else None
            mac = str(net.get("mac") or "").strip() or None
            return enabled, ssh_port, mac

        # Minimal fallback for Python < 3.11 when tomllib is unavailable.
        text = Path(toml_path).read_text(encoding="utf-8", errors="replace")
        net_section = re.search(r"(?ms)^\[network\]\s*(.*?)(?:^\[|\Z)", text)
        block = net_section.group(1) if net_section else ""
        enabled_m = re.search(r"^\s*enabled\s*=\s*(true|false)\b", block, re.MULTILINE)
        ssh_m = re.search(r"^\s*ssh_port\s*=\s*(\d+)\b", block, re.MULTILINE)
        mac_m = re.search(r'^\s*mac\s*=\s*"([^"]+)"', block, re.MULTILINE)
        enabled = enabled_m.group(1) != "false" if enabled_m else True
        ssh_port = int(ssh_m.group(1)) if ssh_m and int(ssh_m.group(1)) > 0 else None
        mac = mac_m.group(1).strip() if mac_m else None
        return enabled, ssh_port, mac
    except Exception:
        return True, None, None


def vm_info_from_upstream(item: dict, show_fields: Optional[Dict[str, str]] = None) -> VmInfo:
    """Build a VmInfo from an upstream `list --json` item plus `show` details."""
    state = str(item.get("state", "stopped"))
    status = VmStatus.RUNNING if state == "running" else VmStatus.STOPPED
    fields = show_fields or {}
    directory = str(item.get("dir", ""))
    disk = fields.get("disk", "")
    disk_name = disk.split(" ", 1)[0] if disk else ""
    graphics = fields.get("graphics", "").lower()
    gpu = fields.get("gpu", "")
    if gpu.startswith("automatic"):
        gpu = "Auto"
    cpus = int(fields["cpus"]) if fields.get("cpus", "").isdigit() else 4
    memory_mib = _parse_mib(fields.get("memory", "")) or 8192
    pid = item.get("pid") if status == VmStatus.RUNNING else None
    net_enabled, ssh_port, mac_addr = _read_upstream_network_info(directory)
    if not mac_addr and fields.get("mac"):
        mac_addr = fields.get("mac")
    ip_address = resolve_vm_ip(
        is_running=(status == VmStatus.RUNNING),
        vm_dir=directory or None,
        mac_address=mac_addr,
        network_enabled=net_enabled,
        ssh_port=ssh_port,
        pid=int(pid) if isinstance(pid, (int, str)) and str(pid).isdigit() else None,
    )
    return VmInfo(
        name=str(item.get("name", "Unknown")),
        status=status,
        cpus=cpus,
        memory_mib=memory_mib,
        disk_path=os.path.join(directory, disk_name) if directory and disk_name else directory,
        disk_size_gb=None,
        graphics=GraphicsType.VMWARE_SVGA if "vmware" in graphics else GraphicsType.REIMS_VGPU,
        gpu_name=gpu or "Auto",
        macos_version="macOS",
        ssh_port=ssh_port,
        pid=pid,
        ip_address=ip_address,
    )


def _cap_support(capabilities: Optional[Dict[str, Any]], key: str) -> bool:
    if capabilities is None:
        return True
    supports = capabilities.get("supports") or {}
    return bool(supports.get(key, False))


def build_upstream_create_cmd(
    binary_path: str,
    req: NewVmRequest,
    capabilities: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Map a NewVmRequest onto upstream `reims-ctl create` flags.

    When ``capabilities`` is given, flags unknown to that pinned version are
    omitted instead of failing the whole create command.
    """
    cmd = [binary_path, "create", req.name]
    if req.vm_dir and _cap_support(capabilities, "create_dir"):
        cmd += ["--dir", str(req.vm_dir)]
    if _cap_support(capabilities, "create_cpus"):
        cmd += ["--cpus", str(req.cpus)]
    memory_mib = int(req.memory_mib)
    if _cap_support(capabilities, "create_memory"):
        if memory_mib % 1024 == 0:
            cmd += ["--memory", f"{memory_mib // 1024}G"]
        else:
            cmd += ["--memory", f"{memory_mib}M"]

    if req.prev_lang and str(req.prev_lang).strip() and _cap_support(capabilities, "create_prev_lang"):
        cmd += ["--prev-lang", str(req.prev_lang).strip()]

    if req.ipsw:
        if _cap_support(capabilities, "create_ipsw"):
            cmd += ["--ipsw", str(req.ipsw)]
    else:
        if req.existing_disk_path and _cap_support(capabilities, "create_disk"):
            cmd += ["--disk", str(req.existing_disk_path)]
            if req.disk_mode in ("copy", "in-place") and _cap_support(capabilities, "create_disk_mode"):
                cmd += ["--disk-mode", req.disk_mode]
        elif _cap_support(capabilities, "create_disk_size"):
            cmd += ["--disk-size", f"{format_disk_size(req.disk_size_gb)}G"]

        if req.opencore_path and _cap_support(capabilities, "create_opencore"):
            cmd += ["--opencore", str(req.opencore_path)]

        if req.custom_installer_path and _cap_support(capabilities, "create_installer"):
            cmd += ["--installer", str(req.custom_installer_path)]
        elif not req.existing_disk_path and _cap_support(capabilities, "create_macos"):
            raw_rel = str(req.macos_release).strip()
            macos = MACOS_RELEASE_MAP.get(raw_rel.lower(), raw_rel or "latest")
            cmd += ["--macos", macos]
            if req.offline_installer and _cap_support(capabilities, "create_offline"):
                cmd.append("--offline")

    if req.graphics in ("reims-vgpu", "vmware-svga") and req.graphics != "reims-vgpu" and _cap_support(capabilities, "create_graphics"):
        cmd += ["--graphics", req.graphics]
    if req.displays and int(req.displays) > 1 and _cap_support(capabilities, "create_displays"):
        cmd += ["--displays", str(int(req.displays))]
    if req.resolution and _cap_support(capabilities, "create_resolution"):
        cmd += ["--resolution", str(req.resolution).strip()]
    if req.refresh_rate and str(req.refresh_rate).strip() and _cap_support(capabilities, "create_refresh_rate"):
        cmd += ["--refresh-rate", str(req.refresh_rate).strip()]
    # Sempre tela cheia: a opção de janela foi removida.
    if _cap_support(capabilities, "create_borderless"):
        cmd += ["--borderless", "true"]
    if req.audio_enabled is not None and _cap_support(capabilities, "create_audio"):
        cmd += ["--audio", "true" if req.audio_enabled else "false"]
    if req.network_enabled is not None and _cap_support(capabilities, "create_network"):
        cmd += ["--network", "true" if req.network_enabled else "false"]
    if req.ssh_port is not None and int(req.ssh_port) > 0 and _cap_support(capabilities, "create_ssh_port"):
        cmd += ["--ssh-port", str(int(req.ssh_port))]
    if req.mac_address and _cap_support(capabilities, "create_mac"):
        cmd += ["--mac", str(req.mac_address).strip()]
    for forward in req.forwards or []:
        value = str(forward).strip()
        if value and _cap_support(capabilities, "create_forward"):
            cmd += ["--forward", value]
    if req.logs_enabled is not None and _cap_support(capabilities, "create_logs"):
        cmd += ["--logs", "true" if req.logs_enabled else "false"]
    if req.gpu and req.gpu.name and req.gpu.name.lower() != "auto" and _cap_support(capabilities, "create_gpu"):
        cmd += ["--gpu", req.gpu.name]
    return cmd


def build_upstream_set_cmd(
    binary_path: str,
    name: str,
    settings: VmSettings,
    capabilities: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Map a VmSettings instance onto upstream `reims-ctl set` flags.

    When ``capabilities`` is given, flags unknown to that pinned version are
    omitted. Without it, the legacy help-text probe is used for compatibility.
    """
    import shlex

    cmd = [binary_path, "set", name]
    set_help = "" if capabilities is not None else _set_help_text(binary_path)

    def can(key: str, flag: str) -> bool:
        if capabilities is not None:
            return _cap_support(capabilities, key)
        if key in ("set_refresh_rate", "set_forward", "set_capture"):
            return not set_help or bool(re.search(rf"(?m)^\s*--{re.escape(flag)}\b", set_help))
        return True

    if can("set_cpus", "cpus"):
        cmd += ["--cpus", str(max(1, int(settings.cpus)))]
    if can("set_memory", "memory"):
        mem_mib = max(2048, int(settings.memory_mib))
        cmd += ["--memory", f"{mem_mib}M"]
    if settings.graphics in ("reims-vgpu", "vmware-svga") and can("set_graphics", "graphics"):
        cmd += ["--graphics", settings.graphics]
    if can("set_gpu", "gpu"):
        cmd += ["--gpu", settings.gpu_name.strip() if settings.gpu_name else "auto"]
    if settings.graphics == "reims-vgpu" and can("set_displays", "displays"):
        cmd += ["--displays", str(max(1, min(4, int(settings.displays))))]
    if settings.resolution.strip() and can("set_resolution", "resolution"):
        cmd += ["--resolution", settings.resolution.strip()]
    # Sempre tela cheia (opção de janela removida).
    if can("set_borderless", "borderless"):
        cmd += ["--borderless", "true"]
    # Options that exist only in newer builds: sending one to an older CLI
    # makes every settings save fail before any option is applied.
    if settings.refresh_rate and settings.refresh_rate.strip() and can("set_refresh_rate", "refresh-rate"):
        cmd += ["--refresh-rate", settings.refresh_rate.strip()]
    if can("set_forward", "forward"):
        forwards = [str(f).strip() for f in (settings.forwards or []) if str(f).strip()]
        if forwards:
            for forward in forwards:
                cmd += ["--forward", forward]
        else:
            cmd += ["--forward", "none"]
    if can("set_capture", "capture"):
        cmd += ["--capture", "true" if settings.capture else "false"]
    if can("set_audio", "audio"):
        cmd += ["--audio", "true" if settings.audio_enabled else "false"]
    if settings.audio_backend and can("set_audio_backend", "audio-backend"):
        cmd += ["--audio-backend", settings.audio_backend]
    if can("set_network", "network"):
        cmd += ["--network", "true" if settings.network_enabled else "false"]
    if can("set_ssh_port", "ssh-port"):
        cmd += ["--ssh-port", str(max(0, int(settings.ssh_port or 0)))]
    if settings.mac_address.strip() and can("set_mac", "mac"):
        cmd += ["--mac", settings.mac_address.strip()]
    if settings.disk_controller in ("ahci", "nvme", "virtio") and can("set_disk_controller", "disk-controller"):
        cmd += ["--disk-controller", settings.disk_controller]
    if can("set_logs", "logs"):
        cmd += ["--logs", "true" if settings.logs_enabled else "false"]
    if settings.log_level.strip() and can("set_log_level", "log-level"):
        cmd += ["--log-level", settings.log_level.strip()]
    if can("set_stop_timeout", "stop-timeout"):
        cmd += ["--stop-timeout", str(max(0, int(settings.stop_timeout_secs)))]
    user_extra = (settings.extra_args or "").strip()
    extra_tokens: List[str] = []
    if user_extra:
        # Validate quoting locally before passing to CLI.
        extra_tokens = shlex.split(user_extra)
    shared_folder = str(getattr(settings, "shared_folder", "") or "").strip()
    if shared_folder:
        # Drop a previous generated copy if one came through extra_args.
        _, extra_tokens = extract_shared_folder_args(extra_tokens)
        extra_tokens.extend(build_shared_folder_extra_args(shared_folder))
    if can("set_extra_args", "extra-args"):
        if extra_tokens:
            cmd += ["--extra-args", " ".join(shlex.quote(tok) for tok in extra_tokens)]
        elif settings.extra_args is not None:
            # Explicit empty value clears previously saved extra args (and shared
            # folder args) in the VM config.
            cmd += ["--extra-args", ""]
    if can("set_env", "env"):
        for key, val in settings.extra_env.items():
            k = key.strip()
            if k:
                cmd += ["--env", f"{k}={val}"]
    return cmd


def _format_refresh_rate(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        if float(value).is_integer():
            return str(int(value))
        return format(float(value), "g")
    return str(value).strip()


def _format_forward(raw: Any) -> Optional[str]:
    """Turn a `[[network.forwards]]` table or string into `--forward` spelling."""
    if isinstance(raw, str):
        value = raw.strip()
        return value or None
    if not isinstance(raw, dict):
        return None
    protocol = str(raw.get("protocol", "tcp") or "tcp").strip().lower()
    if protocol not in ("tcp", "udp"):
        protocol = "tcp"
    bind_raw = str(raw.get("bind", "loopback") or "loopback").strip().lower()
    if bind_raw in ("all", "0.0.0.0", "any"):
        bind = "0.0.0.0"
    elif bind_raw in ("loopback", "127.0.0.1", "localhost"):
        bind = "127.0.0.1"
    else:
        bind = str(raw.get("bind"))
    host_port = raw.get("host_port")
    guest_port = raw.get("guest_port")
    if host_port is None or guest_port is None:
        return None
    guest_addr = raw.get("guest_addr")
    if guest_addr is not None and str(guest_addr).strip():
        guest = f"{str(guest_addr).strip()}:{guest_port}"
    else:
        guest = f":{guest_port}"
    return f"{protocol}:{bind}:{host_port}-{guest}"


SHARED_FOLDER_DRIVE_ID = "reims-shared-folder"


def build_shared_folder_extra_args(folder: str) -> List[str]:
    """Return QEMU args exposing a host folder as a USB FAT drive (vvfat).

    macOS has no virtio-9p/virtiofs driver under QEMU, so a vvfat block drive
    behind usb-storage is used instead: macOS mounts it natively (read/write)
    as an external USB volume without installing any guest driver.
    """
    folder = str(folder or "").strip()
    if not folder:
        return []
    drive = (
        f"file=fat:rw:{folder},format=raw,if=none,id={SHARED_FOLDER_DRIVE_ID}"
    )
    device = f"usb-storage,drive={SHARED_FOLDER_DRIVE_ID},bus=xhci.0"
    return ["-drive", drive, "-device", device]


def extract_shared_folder_args(tokens: List[str]) -> Tuple[str, List[str]]:
    """Split generated shared-folder QEMU args out of an extra_args token list."""
    folder = ""
    remaining: List[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token == "-drive" and i + 1 < len(tokens):
            value = str(tokens[i + 1])
            m = re.search(
                rf"file=fat:rw:(.*?),format=raw,if=none,id={re.escape(SHARED_FOLDER_DRIVE_ID)}(?:,|$)",
                value,
            )
            if m:
                folder = m.group(1)
                i += 2
                if (
                    i + 1 < len(tokens)
                    and tokens[i] == "-device"
                    and f"drive={SHARED_FOLDER_DRIVE_ID}" in str(tokens[i + 1])
                ):
                    i += 2
                continue
        if (
            token == "-device"
            and i + 1 < len(tokens)
            and f"drive={SHARED_FOLDER_DRIVE_ID}" in str(tokens[i + 1])
        ):
            i += 2
            continue
        remaining.append(token)
        i += 1
    return folder, remaining


def parse_vm_toml_data(data: Dict[str, Any], vm: Optional[VmInfo] = None) -> VmSettings:
    """Parse a loaded `vm.toml` dictionary into a VmSettings object."""
    import shlex

    display = data.get("display", {})
    gpu = data.get("gpu", {})
    audio = data.get("audio", {})
    network = data.get("network", {})
    logs = data.get("logs", {})
    q35 = data.get("q35", {})
    raw_forwards = network.get("forwards") or []
    forwards: List[str] = []
    if isinstance(raw_forwards, list):
        for raw_forward in raw_forwards:
            formatted = _format_forward(raw_forward)
            if formatted:
                forwards.append(formatted)
    raw_extra_args = data.get("extra_args") or []
    if isinstance(raw_extra_args, list):
        tokens = [str(x) for x in raw_extra_args]
    else:
        try:
            tokens = shlex.split(str(raw_extra_args))
        except ValueError:
            tokens = str(raw_extra_args).split()
    shared_folder, remaining_tokens = extract_shared_folder_args(tokens)
    extra_args_str = (
        " ".join(shlex.quote(tok) for tok in remaining_tokens)
        if remaining_tokens
        else ""
    )
    raw_env = data.get("extra_env") or {}
    extra_env = {str(k): str(v) for k, v in raw_env.items()} if isinstance(raw_env, dict) else {}
    return VmSettings(
        cpus=int(data.get("cpus", vm.cpus if vm else 4)),
        memory_mib=int(data.get("memory_mib", vm.memory_mib if vm else 8192)),
        graphics=str(data.get("graphics", vm.graphics.value if vm else "reims-vgpu")),
        gpu_name=gpu.get("name") or None,
        displays=int(display.get("count", 1) or 1),
        resolution=str(display.get("resolution", "1920x1080")),
        refresh_rate=_format_refresh_rate(display.get("refresh_rate")),
        borderless=True,
        capture=bool(display.get("capture", True)),
        audio_enabled=bool(audio.get("enabled", True)),
        audio_backend=str(audio.get("backend") or "auto"),
        network_enabled=bool(network.get("enabled", True)),
        ssh_port=int(network.get("ssh_port", 0) or 0),
        mac_address=str(network.get("mac", "")),
        forwards=forwards,
        disk_controller=str(q35.get("disk_controller", "ahci")),
        logs_enabled=bool(logs.get("enabled", False)),
        log_level=str(logs.get("level", "info")),
        stop_timeout_secs=int(data.get("stop_timeout_secs", 90)),
        extra_args=extra_args_str,
        shared_folder=shared_folder,
        extra_env=extra_env,
    )


class ReimsCtlClient:
    """Client wrapper for calling the `reims-ctl` CLI tool.

    Speaks two backends: the upstream Rust reims-ctl (steelbrain/reims-vgpu),
    detected by its `--help` text, and the bundled bash `reims-desktop-ctl`.
    """

    # Minimum interval between attempts to (re)create the QEMU symlinks.
    QEMU_LINK_RETRY_SECONDS = 60.0

    def __init__(self, binary_path: Optional[str] = None, mock: bool = False):
        self.binary_path = (
            binary_path
            or shutil.which("reims-ctl")
            or shutil.which("reims-desktop-ctl")
            or os.path.expanduser("~/.cargo/bin/reims-ctl")
            or "/usr/bin/reims-desktop-ctl"
        )
        self.mock = mock or not os.path.exists(self.binary_path)
        self.backend = "mock" if self.mock else detect_ctl_backend(self.binary_path)
        self._show_cache: Dict[str, Dict[str, str]] = {}
        # Human-readable reason from the last failed start (shown by the GUI).
        self.last_start_error: str = ""
        # Throttle `reims-ctl-env-setup`: doctor health is refreshed every few
        # seconds, so retrying on every call would spawn a subprocess (up to 5s)
        # repeatedly and freeze the UI when the QEMU links cannot be created.
        self._qemu_links_attempt_at: Optional[float] = None

        # In-memory state for mock mode
        self._mock_vms: List[VmInfo] = [
            VmInfo(
                name="macOS-Tahoe-Dev",
                status=VmStatus.RUNNING,
                cpus=8,
                memory_mib=16384,
                disk_path="/home/user/.local/share/reims-ctl/vms/macOS-Tahoe-Dev/disk.qcow2",
                disk_size_gb=120.0,
                graphics=GraphicsType.REIMS_VGPU,
                gpu_name="NVIDIA GeForce RTX 4070 (Vulkan 1.3)",
                macos_version="macOS 26 Tahoe",
                ssh_port=2222,
                pid=14230,
                ip_address="10.0.2.15 (NAT)",
            ),
            VmInfo(
                name="macOS-Sequoia-Test",
                status=VmStatus.STOPPED,
                cpus=6,
                memory_mib=8192,
                disk_path="/home/user/.local/share/reims-ctl/vms/macOS-Sequoia-Test/disk.qcow2",
                disk_size_gb=80.0,
                graphics=GraphicsType.REIMS_VGPU,
                gpu_name="AMD Radeon 780M (RADV)",
                macos_version="macOS 15 Sequoia",
            ),
        ]

        self._mock_gpus: List[GpuDevice] = [
            GpuDevice(name="NVIDIA GeForce RTX 4070", vendor_id=0x10DE, device_id=0x2786, is_default=True),
            GpuDevice(name="AMD Radeon 780M (RADV)", vendor_id=0x1002, device_id=0x15BF, is_default=False),
        ]
        self._mock_settings: Dict[str, VmSettings] = {
            vm.name: VmSettings(
                cpus=vm.cpus,
                memory_mib=vm.memory_mib,
                graphics=vm.graphics.value,
                gpu_name=vm.gpu_name,
                ssh_port=vm.ssh_port or 0,
            )
            for vm in self._mock_vms
        }
        self._mock_usb: List[Dict[str, Any]] = [
            {"id": "046d:c52b", "port": "1-2", "name": "Logitech Unifying Receiver", "attached": False},
            {"id": "1050:0407", "port": "3-1", "name": "YubiKey 5C NFC", "attached": False},
        ]
        self._mock_disks: List[Dict[str, Any]] = [
            {"path": "/dev/disk/by-id/nvme-Samsung_SSD_980_PRO_1TB", "name": "Samsung SSD 980 PRO 1TB", "attached": False},
        ]
        self._mock_downloads: List[Dict[str, Any]] = [
            {"name": "tahoe-26.0", "size": "1.2 GB", "what": "macOS 26 Tahoe Recovery"},
        ]
        self._mock_vgpu_versions: Dict[str, str] = {}
        self._mock_gg_default: Optional[str] = None
        self._backup_manager = SnapshotManager(mock=self.mock)
        self._mock_snapshots: Dict[str, List[Dict[str, str]]] = {
            "macOS-Tahoe-Dev": [
                {"name": "before-update", "taken": "2026-01-10 12:00:00", "space": "1.2 GB"},
            ],
        }

    def refresh_backend(self) -> None:
        """Re-detect the CLI after the setup window installs the upstream stack.

        The backend is chosen once in ``__init__``. A window opened while the
        fallback was still in place kept sending the bash flags (``--memory-mib``)
        to the Rust binary even after the install succeeded; re-detecting here
        means the user never has to close and reopen the app.
        """
        if self.mock:
            return
        self.backend = detect_ctl_backend(self.binary_path)

    def is_available(self) -> bool:
        if self.mock:
            return True
        return os.path.exists(self.binary_path) and os.access(self.binary_path, os.X_OK)

    def run_doctor(self) -> DoctorHealth:
        if self.mock:
            return DoctorHealth(
                kvm_ok=True,
                kvm_details="/dev/kvm available and accessible (kvm group)",
                udmabuf_ok=True,
                udmabuf_details="/dev/udmabuf loaded successfully",
                vulkan_ok=True,
                vulkan_details="Vulkan 1.3 active (NVIDIA 550.54 / Mesa 24.0)",
                qemu_ok=True,
                qemu_details="qemu-reims-vgpu installed in /usr/lib/reims/",
                all_ok=True,
            )

        health = DoctorHealth()
        try:
            if self.backend == "upstream":
                self._ensure_upstream_qemu_links()
            res = subprocess.run([self.binary_path, "doctor"], capture_output=True, text=True, timeout=10)
            output = res.stdout + res.stderr
            if self.backend == "upstream":
                checks, details = parse_upstream_doctor(output)
            else:
                checks, details = parse_desktop_doctor(output.lower())
            health.kvm_ok = checks["kvm"]
            health.udmabuf_ok = checks["udmabuf"]
            health.vulkan_ok = checks["vulkan"]
            health.qemu_ok = checks["qemu"]
            health.kernel_ok = checks.get("kernel", True)
            if details.get("kvm"):
                health.kvm_details = details["kvm"]
            if details.get("udmabuf"):
                health.udmabuf_details = details["udmabuf"]
            if details.get("vulkan"):
                health.vulkan_details = details["vulkan"]
            if details.get("qemu"):
                health.qemu_details = details["qemu"]
            if details.get("kernel"):
                health.kernel_details = details["kernel"]
        except Exception as e:
            logger.warning(f"Failed to execute reims-ctl doctor: {e}")
            health.kvm_ok = os.path.exists("/dev/kvm") and os.access("/dev/kvm", os.R_OK | os.W_OK)
            health.udmabuf_ok = os.path.exists("/dev/udmabuf")
            health.vulkan_ok = True
            health.qemu_ok = True

        health.evaluate()
        return health

    def list_gpus(self) -> List[GpuDevice]:
        if self.mock:
            return self._mock_gpus

        try:
            res = subprocess.run([self.binary_path, "gpus"], capture_output=True, text=True, check=True, timeout=8)
        except Exception as e:
            logger.error(f"Error listing GPUs: {e}")
            # Never hand the sample GPUs to a real client: the window showed
            # "NVIDIA GeForce RTX 4070" even on machines with another card (or
            # none), as if that were real detection.
            return []

        output = res.stdout or ""
        if self.backend == "upstream":
            gpus = parse_upstream_gpus(output)
        else:
            gpus = parse_desktop_gpus(output)
        if not gpus:
            # Output of the other backend (detection may have missed on a
            # version whose help is worded differently).
            gpus = parse_desktop_gpus(output) if self.backend == "upstream" else parse_upstream_gpus(output)
        if not gpus:
            logger.warning("Could not parse GPU list from `%s gpus`; returning none", self.binary_path)
        return gpus

    def _upstream_vm_runtime(
        self, name: str, binary_path: Optional[str] = None
    ) -> Tuple[Optional[str], Optional[int]]:
        """Query `reims-ctl list --json` for a running upstream VM's dir and PID."""
        try:
            res = subprocess.run(
                [binary_path or self.binary_path, "list", "--json"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            data = json.loads(res.stdout)
            for item in data:
                if item.get("name") == name:
                    vm_dir = item.get("dir") or None
                    pid_val = item.get("pid") if item.get("state") == "running" else None
                    pid = int(pid_val) if isinstance(pid_val, (int, str)) and str(pid_val).isdigit() else None
                    return vm_dir, pid
        except Exception as e:
            logger.debug(f"Could not resolve upstream VM runtime for {name}: {e}")
        return None, None

    def _upstream_show(self, name: str) -> Dict[str, str]:
        cached = self._show_cache.get(name)
        if cached is not None:
            return cached
        try:
            res = subprocess.run(
                [self.binary_path, "show", name],
                capture_output=True,
                text=True,
                check=True,
                timeout=8,
            )
            fields = parse_upstream_show(res.stdout)
        except Exception as e:
            logger.warning(f"Error reading VM details for {name}: {e}")
            fields = {}
        self._show_cache[name] = fields
        return fields

    def list_vms(self) -> List[VmInfo]:
        if self.mock:
            return list(self._mock_vms)

        try:
            res = subprocess.run([self.binary_path, "list", "--json"], capture_output=True, text=True, check=True, timeout=10)
            data = json.loads(res.stdout)
        except Exception as e:
            logger.warning(f"Error fetching VM list with --json: {e}")
            return []

        vms: List[VmInfo] = []
        if self.backend == "upstream":
            for item in data:
                fields = self._upstream_show(str(item.get("name", "")))
                vms.append(vm_info_from_upstream(item, fields))
            return vms

        for item in data:
            status = VmStatus.RUNNING if item.get("running") else VmStatus.STOPPED
            config = item.get("config", {})
            disk_size = config.get("disk_size_gb")
            if disk_size is not None:
                try:
                    disk_size = float(disk_size)
                except (ValueError, TypeError):
                    disk_size = None

            gpu_val = config.get("gpu")
            macos_rel = str(config.get("macos_release", "Tahoe")).capitalize()
            vm_name = item.get("name", "Unknown")
            disk_path = config.get("disk", "")
            vm_dir = os.path.dirname(disk_path) if disk_path else os.path.expanduser(f"~/.local/share/reims-ctl/vms/{vm_name}")
            pid_val: Optional[int] = None
            if status == VmStatus.RUNNING:
                pid_file = os.path.join(vm_dir, "pid.txt")
                if os.path.isfile(pid_file):
                    try:
                        raw_pid = Path(pid_file).read_text(encoding="utf-8").strip()
                        if raw_pid.isdigit():
                            pid_val = int(raw_pid)
                    except OSError:
                        pass
            raw_ssh = config.get("ssh_port")
            ssh_port = int(raw_ssh) if raw_ssh else None
            net_enabled = bool(config.get("network_enabled", True))
            ip_address = resolve_vm_ip(
                is_running=(status == VmStatus.RUNNING),
                vm_dir=vm_dir,
                mac_address=config.get("mac"),
                network_enabled=net_enabled,
                ssh_port=ssh_port,
                pid=pid_val,
            )
            vms.append(
                VmInfo(
                    name=vm_name,
                    status=status,
                    cpus=config.get("cpus", 4),
                    memory_mib=config.get("memory_mib", 8192),
                    disk_path=disk_path,
                    disk_size_gb=disk_size,
                    graphics=GraphicsType.REIMS_VGPU if config.get("graphics") == "ReimsVgpu" else GraphicsType.VMWARE_SVGA,
                    gpu_name=gpu_val,
                    macos_version=f"macOS {macos_rel}",
                    ssh_port=ssh_port,
                    pid=pid_val,
                    ip_address=ip_address,
                )
            )
        return vms

    @staticmethod
    def _required_qemu_links() -> List[str]:
        """Names of the qemu-* binaries that must be linked for the upstream ctl.

        Driven by what the packaged stack actually shipped in /usr/lib/reims, so
        a new helper (qemu-img, qemu-io, ...) is picked up without editing this
        list. Falls back to the core set when the package directory is absent
        (for example a reims-ctl installed from cargo rather than the .deb).
        """
        qemu_dir = Path("/usr/lib/reims")
        names: List[str] = []
        if qemu_dir.is_dir():
            for entry in qemu_dir.iterdir():
                if entry.name.startswith("qemu-") and entry.is_file():
                    names.append(entry.name)
        if not names:
            names = ["qemu-system-x86_64", "qemu-img"]
        return names

    def _ensure_upstream_qemu_links(self, force: bool = False) -> None:
        """Ensure ~/.local/share/reims-ctl/qemu/current/bin/ symlinks exist.

        Runs `reims-ctl-env-setup` at most once per ``QEMU_LINK_RETRY_SECONDS``
        unless ``force`` is set (explicit user actions such as starting a VM
        should retry immediately). ``run_doctor`` is called on every UI
        refresh, so retrying on every call would spawn a subprocess (up to 5s)
        on the GUI thread and freeze the interface whenever the links cannot
        be created.
        """
        bin_dir = Path.home() / ".local" / "share" / "reims-ctl" / "qemu" / "current" / "bin"
        # A VM precisa de mais que o emulador: `reims-ctl create` chama
        # qemu-img. Antes, a checagem só olhava qemu-system-*, então um diretório
        # com apenas esse link passava como "pronto" e o create falhava com
        # "qemu-img is missing: reinstall with scripts/install-ctl.sh".
        # Só considera pronto quando todo binário qemu-* instalado em
        # /usr/lib/reims tem seu link aqui.
        required = self._required_qemu_links()
        if required and all((bin_dir / name).exists() for name in required):
            return
        setup_bin = "/usr/bin/reims-ctl-env-setup"
        if not (os.path.isfile(setup_bin) and os.access(setup_bin, os.X_OK)):
            return
        now = time.monotonic()
        if (
            not force
            and self._qemu_links_attempt_at is not None
            and now - self._qemu_links_attempt_at < self.QEMU_LINK_RETRY_SECONDS
        ):
            return
        self._qemu_links_attempt_at = now
        try:
            subprocess.run([setup_bin], capture_output=True, text=True, timeout=5)
        except Exception as e:
            logger.warning("Failed to run reims-ctl-env-setup: %s", e)

    def _force_fullscreen(self, name: str) -> None:
        """Garante `borderless = true` no vm.toml antes de abrir a janela.

        A opção de janela foi removida: o Modo VM esconde o desktop e o guest
        ocupa a tela. VMs antigas ainda têm borderless=false gravado, então
        ajustamos no start. Best-effort: falhar aqui não impede iniciar.
        """
        vm_toml = Path.home() / ".local" / "share" / "reims-ctl" / "vms" / name / "vm.toml"
        if not vm_toml.is_file():
            return
        try:
            text = vm_toml.read_text(encoding="utf-8")
        except OSError:
            return
        if re.search(r"^\s*borderless\s*=\s*true\s*$", text, re.M):
            return
        if re.search(r"^\s*borderless\s*=", text, re.M):
            new_text = re.sub(r"^(\s*)borderless\s*=\s*\S+", r"\1borderless = true", text, flags=re.M)
        else:
            # Sem a chave: acrescenta em [display].
            if re.search(r"^\[display\]", text, re.M):
                new_text = re.sub(r"^(\[display\])", r"\1\nborderless = true", text, count=1, flags=re.M)
            else:
                return
        try:
            vm_toml.write_text(new_text, encoding="utf-8")
        except OSError as e:
            logger.debug("Não foi possível forçar fullscreen em %s: %s", vm_toml, e)

    def start_vm(self, name: str) -> bool:
        self.last_start_error = ""
        if self.mock:
            for vm in self._mock_vms:
                if vm.name == name:
                    vm.status = VmStatus.RUNNING
                    vm.pid = 9999
                    vm.ip_address = "10.0.2.15 (NAT)"
                    return True
            return False

        try:
            env = dict(os.environ)
            if "DISPLAY" not in env or not env["DISPLAY"]:
                env["DISPLAY"] = ":0"
            if self.backend == "upstream":
                self._ensure_upstream_qemu_links(force=True)
                # A VM roda sempre em tela cheia. VMs criadas antes desta regra
                # têm borderless=false no vm.toml; garante aqui para que o start
                # já abra sem bordas, sem exigir recriar a VM.
                self._force_fullscreen(name)
            launch_binary, launch_env, _version_id = vgpu_versions.vm_launch_context(
                name, base_binary=self.binary_path, base_env=env
            )
            env = launch_env
            if _version_id:
                logger.info("VM %s using pinned reims-vgpu version %s", name, _version_id)
            # VM mode: free CPU/RAM for the guest before the VM window opens
            # (idempotent no-op when REIMS_VM_MODE=off or nothing to suspend).
            suspend_desktop_for_vm()
            if self.backend == "upstream":
                # Upstream `reims-ctl start` daemonizes QEMU and exits right away,
                # so wrapping it with `wrap` would resume the desktop immediately.
                # Instead, start QEMU and spawn `watch-pid` to restore the desktop
                # when QEMU actually exits.
                vm_dir_path = Path.home() / ".local" / "share" / "reims-ctl" / "vms" / name
                log_path = vm_dir_path / "start.log" if vm_dir_path.is_dir() else None
                log_fh = open(log_path, "w", encoding="utf-8") if log_path else None
                try:
                    proc = subprocess.Popen(
                        [launch_binary, "start", name],
                        stdout=log_fh if log_fh else subprocess.DEVNULL,
                        stderr=subprocess.STDOUT if log_fh else subprocess.DEVNULL,
                        env=env,
                        start_new_session=True,
                    )
                finally:
                    if log_fh:
                        log_fh.close()
                try:
                    code = proc.wait(timeout=10)
                    started = code == 0
                    if not started:
                        err_detail = ""
                        if log_path and log_path.is_file():
                            err_detail = log_path.read_text(encoding="utf-8", errors="replace").strip()[-500:]
                        self.last_start_error = err_detail
                        logger.error("reims-ctl start %s failed (rc=%s): %s", name, code, err_detail)
                except subprocess.TimeoutExpired:
                    # Still attached: the VM window is running, so this is success.
                    started = True

                if started:
                    suspend_bin = find_suspend_binary()
                    if suspend_bin:
                        vm_dir, vm_pid = self._upstream_vm_runtime(name, launch_binary)
                        pidfile = (
                            Path(vm_dir) / "qemu.pid"
                            if vm_dir
                            else Path.home() / ".local" / "share" / "reims-ctl" / "vms" / name / "qemu.pid"
                        )
                        watch_cmd = [
                            suspend_bin,
                            "watch-pid",
                            str(pidfile),
                            "--vm",
                            name,
                            "--ctl",
                            launch_binary,
                        ]
                        if vm_pid:
                            watch_cmd += ["--pid", str(vm_pid)]
                        subprocess.Popen(
                            watch_cmd,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            env=env,
                            start_new_session=True,
                        )
                else:
                    resume_desktop_after_vm()
                return started
            res = subprocess.run(
                [launch_binary, "start", name],
                check=True,
                timeout=15,
                env=env,
                capture_output=True,
                text=True,
            )
            logger.info("start_vm output: %s", res.stdout)
            return True
        except Exception as e:
            detail = (
                getattr(e, "stderr", "")
                or getattr(e, "stdout", "")
                or str(e)
                or ""
            )
            if isinstance(detail, bytes):
                detail = detail.decode("utf-8", errors="replace")
            self.last_start_error = str(detail).strip() or type(e).__name__
            logger.error(f"Failed to start VM {name}: {e}")
            # VM mode: the VM did not start, so give the desktop back.
            resume_desktop_after_vm()
            return False

    def stop_vm(self, name: str, force: bool = False, timeout: Optional[int] = None) -> bool:
        if self.mock:
            for vm in self._mock_vms:
                if vm.name == name:
                    vm.status = VmStatus.STOPPED
                    vm.pid = None
                    vm.ip_address = None
                    return True
            return False

        env = dict(os.environ)
        try:
            stop_binary, env, _version_id = vgpu_versions.vm_launch_context(
                name, base_binary=self.binary_path, base_env=env
            )
        except Exception:
            stop_binary = self.binary_path
        cmd = [stop_binary, "stop", name]
        if force:
            cmd.append("--force")
        if timeout is not None and self.backend == "upstream":
            cmd.extend(["--timeout", str(max(0, int(timeout)))])
        try:
            wait_timeout = 10 if self.backend == "desktop" else max(120, (int(timeout) + 30) if timeout else 120)
            subprocess.run(cmd, check=True, timeout=wait_timeout, env=env)
            self._show_cache.pop(name, None)
            # VM mode: bring the desktop back once the guest is gone.
            resume_desktop_after_vm()
            return True
        except Exception as e:
            logger.error(f"Failed to stop VM {name}: {e}")
            return False

    def _find_golden_gate_binary(self) -> Optional[str]:
        override = os.environ.get("REIMS_GOLDEN_GATE_BIN")
        candidates = [override] if override else []
        candidates += [
            shutil.which("reims-golden-gate"),
            "/usr/bin/reims-golden-gate",
        ]
        for candidate in candidates:
            if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
        return None

    def _stream_create_command(
        self,
        cmd: List[str],
        req: NewVmRequest,
        progress_callback: Optional[Callable[[int, str, str], None]],
        timeout_sec: int = 600,
        env: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, str]:
        """Run a `create` command, streaming its output. Returns (rc, last line).

        Split out of `create_vm` so the same streaming/progress code can be
        reused for the retry with the upstream flags.
        """
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
        )
        pct = 10
        last_output = ""
        output_lines: List[str] = []
        try:
            if proc.stdout:
                for line in iter(proc.stdout.readline, ""):
                    line_str = line.strip()
                    if not line_str:
                        continue
                    last_output = line_str
                    output_lines.append(line_str)
                    step_msg = None
                    m = re.search(r"(\d{1,3})%", line_str)
                    if is_golden_gate_release(req.macos_release):
                        low = line_str.lower()
                        if m:
                            pct = min(max(int(m.group(1)), pct), 99)
                        elif "verifying ipsw" in low:
                            pct = max(pct, 15)
                        elif "download" in low or "using cached" in low:
                            pct = max(pct, 25)
                        elif "git clone" in low or "cloning" in low or "fetch" in low:
                            pct = max(pct, 30)
                        elif "building golden gate" in low:
                            pct = max(pct, 45)
                        elif "preparing opencore" in low or "prepare_opencore" in low:
                            pct = max(pct, 85)
                        elif "registered in reims-ctl" in low or "created " in low:
                            pct = max(pct, 99)
                    elif self.backend == "upstream":
                        # Upstream streams free-form progress; bucket it by content.
                        low = line_str.lower()
                        if m:
                            pct = min(max(int(m.group(1)), pct), 99)
                        elif "download" in low or "fetch" in low:
                            pct = max(pct, 20)
                        elif "disk" in low:
                            pct = max(pct, 50)
                        elif "opencore" in low:
                            pct = max(pct, 70)
                        elif "created" in low or "created vm" in low or low.startswith("created"):
                            pct = 100
                    elif "[1/4]" in line_str or "[1/5]" in line_str:
                        pct = 25
                        step_msg = t("wizard.creation.step_init")
                    elif "[2/4]" in line_str or "[2/5]" in line_str:
                        pct = 50
                        step_msg = t("wizard.creation.step_disk", size=format_disk_size(req.disk_size_gb))
                    elif "[3/4]" in line_str or "[3/5]" in line_str:
                        pct = 75
                        step_msg = t("wizard.creation.step_config")
                    elif "[4/4]" in line_str or "[5/5]" in line_str or "sucesso" in line_str.lower():
                        pct = 100
                        step_msg = t("wizard.creation.step_done")

                    if step_msg is None:
                        step_msg = line_str

                    if progress_callback:
                        progress_callback(pct, step_msg, line_str)

            proc.wait(timeout=timeout_sec or None)
        finally:
            if proc.poll() is None:
                proc.kill()
        self._last_create_output = "\n".join(output_lines)
        return proc.returncode if proc.returncode is not None else -1, last_output

    def create_vm(
        self,
        req: NewVmRequest,
        progress_callback: Optional[Callable[[int, str, str], None]] = None,
    ) -> bool:
        golden_gate = is_golden_gate_release(req.macos_release)
        if self.mock:
            if progress_callback:
                step_init = t("wizard.creation.step_init")
                step_disk = t("wizard.creation.step_disk", size=format_disk_size(req.disk_size_gb))
                step_config = t("wizard.creation.step_config")
                step_done = t("wizard.creation.step_done")
                progress_callback(25, step_init, f"==> [1/4] {step_init} ({req.name})")
                progress_callback(50, step_disk, f"==> [2/4] {step_disk}")
                progress_callback(75, step_config, f"==> [3/4] {step_config}")
                progress_callback(100, step_done, f"==> [4/4] {step_done} ({req.name})")

            new_vm = VmInfo(
                name=req.name,
                status=VmStatus.STOPPED,
                cpus=req.cpus,
                memory_mib=req.memory_mib,
                disk_path=f"/home/user/.local/share/reims-ctl/vms/{req.name}/disk.qcow2",
                disk_size_gb=float(req.disk_size_gb),
                graphics=GraphicsType.REIMS_VGPU,
                gpu_name=req.gpu.name if req.gpu else "Auto",
                macos_version="macOS 27 Golden Gate" if golden_gate else f"macOS {req.macos_release.capitalize()}",
            )
            self._mock_vms.append(new_vm)
            return True

        timeout_sec = 600
        create_env = dict(os.environ)
        create_binary = self.binary_path
        selected_version = (req.vgpu_version or "").strip() or None
        if golden_gate and not selected_version:
            selected_version = vgpu_versions.get_golden_gate_default()
        if selected_version:
            try:
                version = vgpu_versions.get_version(selected_version)
                if version is None:
                    raise RuntimeError(f"Unknown reims-vgpu version: {selected_version}")
                if version.get("reims_ctl") and Path(str(version["reims_ctl"])).is_file():
                    create_binary = str(version["reims_ctl"])
                if version.get("qemu_system_x86_64") and Path(str(version["qemu_system_x86_64"])).is_file():
                    create_env["REIMS_QEMU_EXE"] = str(version["qemu_system_x86_64"])
                    create_env["REIMS_CTL_QEMU"] = str(version["qemu_system_x86_64"])
                if version.get("qemu_img") and Path(str(version["qemu_img"])).is_file():
                    create_env["REIMS_QEMU_IMG"] = str(version["qemu_img"])
                if version.get("golden_gate_kit") and Path(str(version["golden_gate_kit"])).is_file():
                    create_env["REIMS_GOLDEN_GATE_KIT"] = str(version["golden_gate_kit"])
                create_env["REIMS_CTL_BIN"] = create_binary
            except Exception as e:
                err = str(e)
                self._last_create_output = err
                if progress_callback:
                    progress_callback(0, err, err)
                return False
        create_caps = None
        if not golden_gate:
            create_caps = version_caps.probe_capabilities(
                create_binary,
                selected_version or "system",
                env=create_env,
            )
        if golden_gate:
            if not req.ipsw:
                err = t("wizard.creation.err_ipsw_required")
                self._last_create_output = err
                if progress_callback:
                    progress_callback(0, err, err)
                return False
            gg_bin = self._find_golden_gate_binary()
            if not gg_bin:
                err = t("wizard.creation.err_golden_gate_missing")
                self._last_create_output = err
                if progress_callback:
                    progress_callback(0, err, err)
                return False
            cmd = build_golden_gate_create_cmd(gg_bin, req)
            timeout_sec = 21600
        elif self.backend == "upstream":
            # `create` chama qemu-img (disco) e o OpenCore; sem os links o
            # upstream aborta com "qemu-img is missing". Refaz antes de criar,
            # em vez de deixar o erro chegar ao usuário.
            self._ensure_upstream_qemu_links(force=True)
            cmd = build_upstream_create_cmd(create_binary, req, capabilities=create_caps)
        else:
            cmd = [
                create_binary,
                "create",
                req.name,
                f"--cpus={req.cpus}",
                f"--memory-mib={req.memory_mib}",
                f"--disk-gb={format_disk_size(req.disk_size_gb)}",
            ]
            if req.gpu:
                cmd.append(f"--gpu={req.gpu.name}")
            if req.custom_installer_path:
                cmd.append(f"--installer={req.custom_installer_path}")
            else:
                cmd.append(f"--macos={req.macos_release}")

        try:
            self._last_create_output = ""
            stream_kwargs: Dict[str, Any] = {"timeout_sec": timeout_sec}
            if create_env != dict(os.environ):
                stream_kwargs["env"] = create_env
            rc, last_output = self._stream_create_command(
                cmd, req, progress_callback, **stream_kwargs
            )
            # Safety net for any reims-ctl build whose help did not identify the
            # backend: the Rust binary rejects the bash flags ("unexpected
            # argument '--memory-mib'") before creating anything, so retrying
            # with the right flags cannot leave a half-built VM behind.
            # Use the whole output, not just the last line: the real error is
            # followed by a tip, the usage and "For more information...", so
            # matching only `last_output` never saw the rejection.
            combined_output = "\n".join(
                part for part in (getattr(self, "_last_create_output", ""), last_output) if part
            )
            if rc != 0 and not golden_gate and self.backend != "upstream" and UPSTREAM_REJECTS_DESKTOP_FLAGS.search(combined_output):
                logger.info(
                    "reims-ctl rejected the fallback flags; switching to the upstream backend and retrying"
                )
                self.backend = "upstream"
                self._ensure_upstream_qemu_links(force=True)
                retry_kwargs: Dict[str, Any] = {}
                if create_env != dict(os.environ):
                    retry_kwargs["env"] = create_env
                rc, last_output = self._stream_create_command(
                    build_upstream_create_cmd(create_binary, req, capabilities=create_caps),
                    req,
                    progress_callback,
                    **retry_kwargs,
                )
            if rc == 0:
                if selected_version:
                    try:
                        vgpu_versions.pin_vm(req.name, selected_version)
                    except Exception as pin_exc:
                        logger.warning("Could not pin %s to %s: %s", req.name, selected_version, pin_exc)
                return True
            # Erros comuns do upstream merecem mensagem amigável.
            if "is not empty" in last_output:
                err = t("wizard.creation.err_dir_not_empty", name=req.name)
                if progress_callback:
                    progress_callback(0, err, last_output.strip())
                return False
            return False
        except Exception as e:
            logger.error(f"Failed to create VM {req.name}: {e}")
            if progress_callback:
                progress_callback(0, t("wizard.creation.step_error", err=str(e)), str(e))
            return False

    def delete_vm(self, name: str, keep_files: bool = False) -> bool:
        if self.mock:
            self._mock_vms = [v for v in self._mock_vms if v.name != name]
            self._mock_settings.pop(name, None)
            return True

        try:
            env = dict(os.environ)
            try:
                delete_binary, env, _ = vgpu_versions.vm_launch_context(
                    name, base_binary=self.binary_path, base_env=env
                )
            except Exception:
                delete_binary = self.binary_path
            cmd = [delete_binary, "delete", name, "--yes"]
            if keep_files and self.backend == "upstream":
                cmd.append("--keep-files")
            subprocess.run(cmd, check=True, timeout=10, env=env)
            self._show_cache.pop(name, None)
            return True
        except Exception as e:
            logger.error(f"Failed to delete VM {name}: {e}")
            return False

    def _vm_toml_path(self, name: str) -> Path:
        return Path.home() / ".local" / "share" / "reims-ctl" / "vms" / name / "vm.toml"

    def get_vm_settings(self, name: str) -> VmSettings:
        if self.mock:
            if name in self._mock_settings:
                return self._mock_settings[name]
            vm = next((v for v in self._mock_vms if v.name == name), None)
            if vm is None:
                raise FileNotFoundError(f"VM '{name}' not found")
            s = VmSettings(
                cpus=vm.cpus,
                memory_mib=vm.memory_mib,
                graphics=vm.graphics.value,
                gpu_name=vm.gpu_name,
                ssh_port=vm.ssh_port or 0,
            )
            self._mock_settings[name] = s
            return s

        toml_path = self._vm_toml_path(name)
        if not toml_path.is_file() or tomllib is None:
            vm = next((v for v in self.list_vms() if v.name == name), None)
            if vm is None:
                raise FileNotFoundError(f"vm.toml not found for {name}")
            return VmSettings(
                cpus=vm.cpus,
                memory_mib=vm.memory_mib,
                graphics=vm.graphics.value,
                gpu_name=vm.gpu_name,
                ssh_port=vm.ssh_port or 0,
            )
        data = tomllib.loads(toml_path.read_text(encoding="utf-8", errors="ignore"))
        vm = next((v for v in self.list_vms() if v.name == name), None)
        return parse_vm_toml_data(data, vm=vm)

    def update_vm_settings(self, name: str, settings: VmSettings) -> VmSettings:
        if self.mock:
            self._mock_settings[name] = settings
            for vm in self._mock_vms:
                if vm.name == name:
                    vm.cpus = settings.cpus
                    vm.memory_mib = settings.memory_mib
                    vm.graphics = (
                        GraphicsType.VMWARE_SVGA
                        if settings.graphics == "vmware-svga"
                        else GraphicsType.REIMS_VGPU
                    )
                    vm.gpu_name = settings.gpu_name
                    vm.ssh_port = settings.ssh_port or None
            return settings

        env = dict(os.environ)
        try:
            set_binary, env, _ = vgpu_versions.vm_launch_context(
                name, base_binary=self.binary_path, base_env=env
            )
        except Exception:
            set_binary = self.binary_path
        caps = version_caps.probe_capabilities(set_binary, "system", env=env)
        cmd = build_upstream_set_cmd(set_binary, name, settings, capabilities=caps)
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "reims-ctl set failed").strip()
            raise RuntimeError(err)
        self._show_cache.pop(name, None)
        return self.get_vm_settings(name)

    def insert_installer(self, name: str, path: str) -> str:
        if self.mock:
            return f"{name}: {path} attached for the next start"
        res = subprocess.run(
            [self.binary_path, "insert", name, path],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl insert failed").strip())
        return (res.stdout or "").strip()

    def eject_installer(self, name: str) -> str:
        if self.mock:
            return f"{name}: installer removed"
        res = subprocess.run(
            [self.binary_path, "eject", name],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl eject failed").strip())
        return (res.stdout or "").strip()

    def update_opencore(self, name: str, boot_selection: Optional[bool] = None) -> str:
        if self.mock:
            return f"{name}: OpenCore updated"
        cmd = [self.binary_path, "update-opencore", name]
        if boot_selection is not None:
            cmd.extend(["--boot-selection", "true" if boot_selection else "false"])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl update-opencore failed").strip())
        return (res.stdout or "").strip()

    def list_usb_devices(self, vm_name: Optional[str] = None) -> List[Dict[str, Any]]:
        if self.mock:
            return list(self._mock_usb)
        cmd = [self.binary_path, "usb"] + ([vm_name] if vm_name else [])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            return []
        return parse_usb_devices(res.stdout)

    def change_usb_devices(
        self,
        vm_name: str,
        add: Optional[List[str]] = None,
        remove: Optional[List[str]] = None,
    ) -> str:
        if self.mock:
            add_set = set(add or [])
            rem_set = set(remove or [])
            for d in self._mock_usb:
                if d["id"] in add_set:
                    d["attached"] = True
                if d["id"] in rem_set:
                    d["attached"] = False
            return f"{vm_name}: USB devices updated"
        cmd = [self.binary_path, "usb", vm_name]
        for dev in add or []:
            cmd.extend(["--add", dev])
        for dev in remove or []:
            cmd.extend(["--remove", dev])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl usb failed").strip())
        return (res.stdout or "").strip()

    def list_host_disks(self, vm_name: Optional[str] = None) -> List[Dict[str, Any]]:
        if self.mock:
            return list(self._mock_disks)
        cmd = [self.binary_path, "disks"] + ([vm_name] if vm_name else [])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            return []
        return parse_host_disks(res.stdout)

    def change_host_disks(
        self,
        vm_name: str,
        add: Optional[List[str]] = None,
        remove: Optional[List[str]] = None,
    ) -> str:
        if self.mock:
            add_set = set(add or [])
            rem_set = set(remove or [])
            for d in self._mock_disks:
                if d["path"] in add_set:
                    d["attached"] = True
                if d["path"] in rem_set:
                    d["attached"] = False
            return f"{vm_name}: host disks updated"
        cmd = [self.binary_path, "disks", vm_name]
        for disk in add or []:
            cmd.extend(["--add", disk])
        for disk in remove or []:
            cmd.extend(["--remove", disk])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl disks failed").strip())
        return (res.stdout or "").strip()

    def list_snapshots(self, vm_name: str) -> List[Dict[str, str]]:
        if self.mock:
            return list(self._mock_snapshots.get(vm_name, []))
        if self.backend != "upstream":
            return []
        res = subprocess.run(
            [self.binary_path, "snapshot", "list", vm_name],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl snapshot list failed").strip())
        snapshots: List[Dict[str, str]] = []
        for raw in res.stdout.splitlines():
            line = raw.strip()
            if (
                not line
                or line.startswith("name ")
                or line.startswith("not in snapshots")
                or "has no snapshots" in line
            ):
                continue
            parts = re.split(r"\s{2,}", line)
            if len(parts) >= 2:
                snapshots.append({
                    "name": parts[0].strip(),
                    "taken": parts[1].strip(),
                    "space": parts[2].strip() if len(parts) > 2 else "",
                })
        return snapshots

    def create_snapshot(self, vm_name: str, snapshot_name: Optional[str] = None) -> str:
        snapshot = (snapshot_name or "").strip()
        if self.mock:
            entry = {
                "name": snapshot or "snapshot",
                "taken": "2026-01-10 12:00:00",
                "space": "512 MB",
            }
            self._mock_snapshots.setdefault(vm_name, []).insert(0, entry)
            return f"{vm_name}: took the snapshot {entry['name']!r}"
        cmd = [self.binary_path, "snapshot", "take", vm_name]
        if snapshot:
            cmd.append(snapshot)
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl snapshot take failed").strip())
        return (res.stdout or "").strip()

    def restore_snapshot(self, vm_name: str, snapshot_name: str) -> str:
        if self.mock:
            return f"{vm_name}: restored {snapshot_name!r}"
        res = subprocess.run(
            [self.binary_path, "snapshot", "restore", vm_name, snapshot_name, "--yes"],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl snapshot restore failed").strip())
        self._show_cache.pop(vm_name, None)
        return (res.stdout or "").strip()

    def delete_snapshot(self, vm_name: str, snapshot_name: str) -> str:
        if self.mock:
            snaps = self._mock_snapshots.get(vm_name, [])
            self._mock_snapshots[vm_name] = [s for s in snaps if s["name"] != snapshot_name]
            return f"{vm_name}: deleted {snapshot_name!r}"
        res = subprocess.run(
            [self.binary_path, "snapshot", "delete", vm_name, snapshot_name, "--yes"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl snapshot delete failed").strip())
        return (res.stdout or "").strip()

    def rename_snapshot(self, vm_name: str, snapshot_name: str, new_name: str) -> str:
        if self.mock:
            for snap in self._mock_snapshots.get(vm_name, []):
                if snap["name"] == snapshot_name:
                    snap["name"] = new_name
            return f"{vm_name}: renamed {snapshot_name!r} to {new_name!r}"
        res = subprocess.run(
            [self.binary_path, "snapshot", "rename", vm_name, snapshot_name, new_name],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl snapshot rename failed").strip())
        return (res.stdout or "").strip()

    # --------------------------------------------------------- VM backups
    def _vm_for_backup(self, name: str):
        vm = next((v for v in self.list_vms() if v.name == name), None)
        if vm is None:
            raise FileNotFoundError(f"VM '{name}' not found")
        return vm

    def list_backups(self, vm_name: Optional[str] = None) -> List[Dict[str, Any]]:
        return self._backup_manager.list_backups(vm_name=vm_name)

    def create_backup(self, vm_name: str, label: str = "") -> Dict[str, Any]:
        return self._backup_manager.create_backup(vm_name, label, self._vm_for_backup(vm_name))

    def restore_backup(self, vm_name: str, backup_id: str) -> Dict[str, Any]:
        return self._backup_manager.restore_backup(
            vm_name, backup_id, self._vm_for_backup(vm_name)
        )

    def delete_backup(self, vm_name: str, backup_id: str) -> None:
        self._backup_manager.delete_backup(vm_name, backup_id)

    def list_downloads(self) -> List[Dict[str, str]]:
        if self.mock:
            return list(self._mock_downloads)
        res = subprocess.run([self.binary_path, "downloads"], capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            return []
        items: List[Dict[str, str]] = []
        for raw in res.stdout.splitlines():
            line = raw.strip()
            if not line or line.startswith("NAME") or line.startswith("Nothing") or "reims-ctl downloads" in line:
                continue
            parts = re.split(r"\s{2,}", line, maxsplit=2)
            if len(parts) >= 2:
                items.append({
                    "name": parts[0],
                    "size": parts[1],
                    "what": parts[2] if len(parts) > 2 else "",
                })
        return items

    def delete_download(self, name: str) -> str:
        if self.mock:
            self._mock_downloads = [d for d in self._mock_downloads if d["name"] != name]
            return f"Deleted {name}"
        res = subprocess.run(
            [self.binary_path, "downloads", "delete", name, "--yes"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl downloads delete failed").strip())
        return (res.stdout or "").strip()

    def generate_report(self, name: str) -> str:
        if self.mock:
            return f"/home/user/Downloads/reims-report-{name}.zip"
        res = subprocess.run(
            [self.binary_path, "report", name],
            capture_output=True,
            text=True,
            timeout=45,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "reims-ctl report failed").strip())
        out = (res.stdout or "").strip()
        for line in out.splitlines():
            if line.startswith("wrote "):
                return line[len("wrote "):].strip()
        return out

    # ---------------------------------------------------- reims-vgpu versions
    def get_version_capabilities(
        self,
        version_id: Optional[str] = None,
        vm_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.mock:
            return version_caps.all_capabilities(version_id or "system", self.binary_path)
        if vm_name:
            binary, env, resolved = vgpu_versions.vm_launch_context(
                vm_name, base_binary=self.binary_path
            )
            return version_caps.probe_capabilities(binary, resolved or "system", env=env)
        if version_id and version_id != vgpu_versions.SYSTEM_VERSION_ID:
            version = vgpu_versions.get_version(version_id)
            if version is None:
                raise ValueError(f"Unknown reims-vgpu version: {version_id}")
            binary = str(version.get("reims_ctl") or self.binary_path)
            return version_caps.probe_capabilities(binary, version_id)
        return version_caps.probe_capabilities(self.binary_path, "system")

    def get_vm_capabilities(self, name: str) -> Dict[str, Any]:
        return self.get_version_capabilities(vm_name=name)

    def list_vgpu_versions(self) -> List[Dict[str, Any]]:
        if self.mock:
            return [
                {
                    "id": "system",
                    "label": "System installed",
                    "source": "system",
                    "created_at": "",
                    "qemu_system_x86_64": "/usr/lib/reims/qemu-system-x86_64",
                    "reims_ctl": "/usr/bin/reims-ctl",
                    "has_qemu_system_x86_64": True,
                    "has_reims_ctl": True,
                    "capabilities": version_caps.all_capabilities("system", "/usr/bin/reims-ctl"),
                },
                {
                    "id": "gg-000f4824-335289fb",
                    "label": "Golden Gate pinned",
                    "source": "archive",
                    "created_at": "2026-12-05T00:00:00Z",
                    "qemu_system_x86_64": "/home/user/.local/share/reims-desktop/vgpu-versions/gg-000f4824-335289fb/qemu/bin/qemu-system-x86_64",
                    "reims_ctl": "/home/user/.local/share/reims-desktop/vgpu-versions/gg-000f4824-335289fb/bin/reims-ctl",
                    "has_qemu_system_x86_64": True,
                    "has_reims_ctl": True,
                    "capabilities": version_caps.all_capabilities(
                        "gg-000f4824-335289fb",
                        "/home/user/.local/share/reims-desktop/vgpu-versions/gg-000f4824-335289fb/bin/reims-ctl",
                    ),
                },
            ]
        versions = vgpu_versions.list_versions()
        for entry in versions:
            vid = str(entry.get("id") or "system")
            binary = str(entry.get("reims_ctl") or self.binary_path)
            entry["capabilities"] = version_caps.probe_capabilities(binary, vid)
        return versions

    def get_vm_vgpu_version(self, name: str) -> Optional[str]:
        if self.mock:
            return self._mock_vgpu_versions.get(name)
        return vgpu_versions.read_vm_version(name)

    def set_vm_vgpu_version(self, name: str, version_id: Optional[str]) -> Optional[str]:
        if self.mock:
            if version_id and version_id != vgpu_versions.SYSTEM_VERSION_ID:
                self._mock_vgpu_versions[name] = version_id
            else:
                self._mock_vgpu_versions.pop(name, None)
            return self._mock_vgpu_versions.get(name)
        return vgpu_versions.pin_vm(name, version_id)

    def get_golden_gate_default_version(self) -> Optional[str]:
        if self.mock:
            return self._mock_gg_default
        return vgpu_versions.get_golden_gate_default()

    def set_golden_gate_default_version(self, version_id: Optional[str]) -> Optional[str]:
        if self.mock:
            self._mock_gg_default = (
                None
                if not version_id or version_id == vgpu_versions.SYSTEM_VERSION_ID
                else str(version_id)
            )
            return self._mock_gg_default
        return vgpu_versions.set_golden_gate_default(version_id)

    def test_golden_gate_versions(
        self,
        name: str,
        version_ids: List[str],
        *,
        boot_wait: float = 25.0,
        headless: bool = True,
        pin_best: bool = False,
    ) -> Dict[str, Any]:
        if self.mock:
            results = [
                {
                    "version": vid,
                    "label": vid,
                    "ok": vid == version_ids[0],
                    "detail": "mock result",
                    "started": True,
                    "running": True,
                    "start_rc": 0,
                    "duration_sec": 0.0,
                    "stdout": "",
                    "stderr": "",
                    "log_tail": [],
                    "binary": self.binary_path,
                    "qemu": None,
                }
                for vid in version_ids
            ]
            winner = version_ids[0] if version_ids else None
            if pin_best and winner:
                self.set_vm_vgpu_version(name, winner)
            return {
                "vm": name,
                "started_at": "",
                "boot_wait_sec": boot_wait,
                "headless": headless,
                "results": results,
                "winner": winner,
                "pinned": winner if pin_best else None,
                "report_path": "",
            }
        return vgpu_versions.test_golden_gate(
            name,
            version_ids,
            boot_wait=boot_wait,
            headless=headless,
            pin_best=pin_best,
            default_binary=self.binary_path,
        )

    def resize_vm_disk(
        self,
        name: str,
        add_gb: Optional[int] = None,
        new_size_gb: Optional[int] = None,
    ) -> float:
        """Expand a stopped VM's virtual QCOW2 disk via `qemu-img resize`.

        Exactly one of `add_gb` (incremental GB to add) or `new_size_gb`
        (target total size in GB) must be provided and positive. Shrinking
        is rejected to avoid filesystem/APFS corruption.
        """
        if (add_gb is None) == (new_size_gb is None):
            raise ValueError("Provide exactly one of add_gb or new_size_gb")

        if add_gb is not None:
            if int(add_gb) <= 0:
                raise ValueError("add_gb must be greater than 0")
            add_gb = int(add_gb)

        if new_size_gb is not None:
            if int(new_size_gb) <= 0:
                raise ValueError("new_size_gb must be greater than 0")
            new_size_gb = int(new_size_gb)

        vms = self.list_vms()
        vm = next((v for v in vms if v.name == name), None)
        if vm is None:
            raise FileNotFoundError(f"VM '{name}' not found")
        if vm.status == VmStatus.RUNNING:
            raise RuntimeError(
                f"Cannot resize disk while VM '{name}' is running. Stop the VM first."
            )

        if self.mock:
            current_gb = float(vm.disk_size_gb or 64.0)
            if add_gb is not None:
                target_gb = round(current_gb + float(add_gb), 1)
            else:
                assert new_size_gb is not None
                if float(new_size_gb) <= current_gb:
                    raise ValueError(
                        f"New disk size ({new_size_gb} GB) must be greater than current size ({current_gb:.0f} GB)"
                    )
                target_gb = float(new_size_gb)
            vm.disk_size_gb = target_gb
            return target_gb

        disk_path = vm.disk_path
        if not disk_path or not os.path.isfile(disk_path):
            fallback = os.path.expanduser(f"~/.local/share/reims-ctl/vms/{name}/disk.qcow2")
            if os.path.isfile(fallback):
                disk_path = fallback
            else:
                raise FileNotFoundError(f"Virtual disk not found for VM '{name}'")

        qemu_img = shutil.which("qemu-img")
        if not qemu_img and os.path.isfile("/usr/bin/qemu-img"):
            qemu_img = "/usr/bin/qemu-img"
        if not qemu_img:
            raise RuntimeError("qemu-img binary not found")

        info_res = subprocess.run(
            [qemu_img, "info", "--output=json", disk_path],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if info_res.returncode != 0:
            err = (info_res.stderr or info_res.stdout or "qemu-img info failed").strip()
            raise RuntimeError(err)

        try:
            info_data = json.loads(info_res.stdout or "{}")
            virtual_bytes = int(info_data["virtual-size"])
        except Exception as e:
            raise RuntimeError(f"Failed to parse qemu-img info output: {e}") from e

        current_gb = virtual_bytes / float(1024 ** 3)
        if add_gb is not None:
            size_arg = f"+{add_gb}G"
            target_gb = round(current_gb + float(add_gb), 1)
        else:
            assert new_size_gb is not None
            if float(new_size_gb) <= current_gb:
                raise ValueError(
                    f"New disk size ({new_size_gb} GB) must be greater than current size ({current_gb:.1f} GB)"
                )
            size_arg = f"{new_size_gb}G"
            target_gb = float(new_size_gb)

        resize_res = subprocess.run(
            [qemu_img, "resize", disk_path, size_arg],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if resize_res.returncode != 0:
            err = (resize_res.stderr or resize_res.stdout or "qemu-img resize failed").strip()
            raise RuntimeError(err)

        config_path = os.path.join(os.path.dirname(disk_path), "config.json")
        if os.path.isfile(config_path):
            try:
                cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
                if isinstance(cfg, dict) and "disk_size_gb" in cfg:
                    cfg["disk_size_gb"] = target_gb
                    Path(config_path).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            except Exception as e:
                logger.warning(f"Could not update config.json disk_size_gb for {name}: {e}")

        self._show_cache.pop(name, None)
        return target_gb

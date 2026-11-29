from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
from pathlib import Path
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}$")
_ARP_LINE_RE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3}){3})\s+\S+\s+(0x[0-9a-fA-F]+)\s+([0-9a-fA-F:]{17})\b"
)
_NEIGH_RE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3}){3})\b.*\blladdr\s+([0-9a-fA-F:]{17})\b"
)
_BSD_ARP_RE = re.compile(
    r"\((\d{1,3}(?:\.\d{1,3}){3})\)\s+at\s+([0-9a-fA-F:]{11,17})\b"
)
_SLIRP_RESERVED_IPS = {"10.0.2.0", "10.0.2.2", "10.0.2.3", "10.0.2.255"}


def normalize_mac(mac: Optional[str]) -> Optional[str]:
    """Normalize a MAC address to lowercase colon-separated `aa:bb:cc:dd:ee:ff`."""
    if not mac:
        return None
    cleaned = mac.strip().lower().replace("-", ":")
    parts = cleaned.split(":")
    if len(parts) == 6 and all(1 <= len(p) <= 2 for p in parts):
        padded = ":".join(p.zfill(2) for p in parts)
        if _MAC_RE.match(padded):
            return padded
    return None


def _is_usable_ipv4(ip: str) -> bool:
    """Return True if *ip* is a valid non-loopback, non-link-local IPv4 address."""
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return False
    if any(n < 0 or n > 255 for n in nums):
        return False
    if nums[0] in (0, 127):
        return False
    if nums[0] == 169 and nums[1] == 254:
        return False
    return True


def _query_unix_socket_json(
    sock_path: str,
    commands: Iterable[dict],
    timeout: float = 0.4,
    expect_greeting: bool = False,
) -> list[dict]:
    """Send newline-delimited JSON commands to a Unix socket and return parsed responses."""
    if not sock_path or not os.path.exists(sock_path):
        return []
    responses: list[dict] = []
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(sock_path)
            reader = sock.makefile("r", encoding="utf-8", errors="replace")
            if expect_greeting:
                greeting = reader.readline()
                if greeting:
                    try:
                        parsed = json.loads(greeting)
                        if isinstance(parsed, dict) and "QMP" not in parsed:
                            responses.append(parsed)
                    except json.JSONDecodeError:
                        pass

            for cmd in commands:
                sock.sendall((json.dumps(cmd) + "\n").encode("utf-8"))
                line = reader.readline()
                if not line:
                    break
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict):
                        responses.append(parsed)
                except json.JSONDecodeError:
                    continue
    except Exception as exc:
        logger.debug("Unix socket query failed for %s: %s", sock_path, exc)
    return responses


def get_ip_from_guest_agent(vm_dir: Optional[str]) -> Optional[str]:
    """Query QEMU Guest Agent socket (`qga.sock` / `guest-agent.sock`) if present."""
    if not vm_dir:
        return None
    for name in ("qga.sock", "guest-agent.sock"):
        sock_path = os.path.join(vm_dir, name)
        if not os.path.exists(sock_path):
            continue
        resps = _query_unix_socket_json(
            sock_path,
            [{"execute": "guest-network-get-interfaces"}],
        )
        for resp in resps:
            interfaces = resp.get("return")
            if not isinstance(interfaces, list):
                continue
            for iface in interfaces:
                if not isinstance(iface, dict):
                    continue
                for addr in iface.get("ip-addresses") or []:
                    if not isinstance(addr, dict):
                        continue
                    if addr.get("ip-address-type") != "ipv4":
                        continue
                    ip = str(addr.get("ip-address", "")).strip()
                    if _is_usable_ipv4(ip):
                        return ip
    return None


def parse_proc_net_arp(content: str, target_mac: str) -> Optional[str]:
    """Parse `/proc/net/arp` text and return the IPv4 matching *target_mac*."""
    norm_target = normalize_mac(target_mac)
    if not norm_target:
        return None
    for line in content.splitlines():
        m = _ARP_LINE_RE.match(line)
        if not m:
            continue
        ip, flags, mac = m.group(1), m.group(2), normalize_mac(m.group(3))
        if mac == norm_target and flags != "0x0" and _is_usable_ipv4(ip):
            return ip
    return None


def parse_dnsmasq_leases(content: str, target_mac: str) -> Optional[str]:
    """Parse dnsmasq lease file text and return the IPv4 matching *target_mac*."""
    norm_target = normalize_mac(target_mac)
    if not norm_target:
        return None
    for line in content.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mac = normalize_mac(parts[1])
        ip = parts[2].strip()
        if mac == norm_target and _is_usable_ipv4(ip):
            return ip
    return None


def get_ip_from_arp_or_leases(mac_address: Optional[str]) -> Optional[str]:
    """Look up an IPv4 address for *mac_address* in `/proc/net/arp`, leases, or `ip neigh`/`arp`."""
    norm_mac = normalize_mac(mac_address)
    if not norm_mac:
        return None

    proc_arp = Path("/proc/net/arp")
    if proc_arp.is_file():
        try:
            ip = parse_proc_net_arp(proc_arp.read_text(encoding="utf-8", errors="replace"), norm_mac)
            if ip:
                return ip
        except OSError as exc:
            logger.debug("Could not read /proc/net/arp: %s", exc)

    lease_files: list[Path] = [Path("/var/lib/misc/dnsmasq.leases")]
    libvirt_leases_dir = Path("/var/lib/libvirt/dnsmasq")
    if libvirt_leases_dir.is_dir():
        lease_files.extend(libvirt_leases_dir.glob("*.leases"))
    for lease_file in lease_files:
        if lease_file.is_file():
            try:
                ip = parse_dnsmasq_leases(lease_file.read_text(encoding="utf-8", errors="replace"), norm_mac)
                if ip:
                    return ip
            except OSError:
                continue

    for cmd, pattern in (
        (["ip", "neigh", "show"], _NEIGH_RE),
        (["arp", "-an"], _BSD_ARP_RE),
    ):
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5)
            if res.returncode != 0:
                continue
            for line in res.stdout.splitlines():
                m = pattern.search(line)
                if not m:
                    continue
                ip = m.group(1)
                mac = normalize_mac(m.group(2))
                if mac == norm_mac and _is_usable_ipv4(ip):
                    return ip
        except Exception:
            continue
    return None


def parse_qmp_usernet_ip(output: str) -> Optional[str]:
    """Extract the guest IPv4 from QEMU's `info usernet` HMP output."""
    for ip in _IPV4_RE.findall(output):
        if ip.startswith("10.0.2.") and ip not in _SLIRP_RESERVED_IPS and _is_usable_ipv4(ip):
            return ip
    return None


def get_ip_from_qmp_usernet(vm_dir: Optional[str]) -> Optional[str]:
    """Query `qmp.sock` with `info usernet` to detect active SLIRP guest IP."""
    if not vm_dir:
        return None
    sock_path = os.path.join(vm_dir, "qmp.sock")
    if not os.path.exists(sock_path):
        return None
    resps = _query_unix_socket_json(
        sock_path,
        [
            {"execute": "qmp_capabilities"},
            {"execute": "human-monitor-command", "arguments": {"command-line": "info usernet"}},
        ],
        expect_greeting=True,
    )
    for resp in resps:
        ret = resp.get("return")
        if isinstance(ret, str):
            ip = parse_qmp_usernet_ip(ret)
            if ip:
                return f"{ip} (NAT)"
    return None


def _read_proc_cmdline(pid: Optional[int]) -> str:
    """Return the space-joined `/proc/<pid>/cmdline` when running on Linux."""
    if not pid or pid <= 0:
        return ""
    cmdline_path = Path(f"/proc/{pid}/cmdline")
    if not cmdline_path.is_file():
        return ""
    try:
        raw = cmdline_path.read_bytes()
        return " ".join(part.decode("utf-8", errors="replace") for part in raw.split(b"\x00") if part)
    except OSError:
        return ""


def resolve_vm_ip(
    *,
    is_running: bool,
    vm_dir: Optional[str] = None,
    mac_address: Optional[str] = None,
    network_enabled: bool = True,
    ssh_port: Optional[int] = None,
    pid: Optional[int] = None,
) -> Optional[str]:
    """Best-effort resolution of a running VM's IP address.

    Order of precedence:
    1. QEMU Guest Agent (`qga.sock` / `guest-agent.sock`) if available.
    2. Host ARP / neighbor table or dnsmasq leases matching *mac_address*
       (extracted from config or `/proc/<pid>/cmdline` when available).
    3. QMP `info usernet` for QEMU SLIRP user-mode networking.
    4. SLIRP NAT default (`10.0.2.15 (NAT)`) when user-mode networking is active.
    """
    if not is_running or not network_enabled:
        return None

    guest_ip = get_ip_from_guest_agent(vm_dir)
    if guest_ip:
        return guest_ip

    cmdline = _read_proc_cmdline(pid)
    effective_mac = normalize_mac(mac_address)
    if not effective_mac and cmdline:
        m = re.search(r"mac=([0-9a-fA-F:]{17})", cmdline)
        if m:
            effective_mac = normalize_mac(m.group(1))

    arp_ip = get_ip_from_arp_or_leases(effective_mac)
    if arp_ip:
        return arp_ip

    usernet_ip = get_ip_from_qmp_usernet(vm_dir)
    if usernet_ip:
        return usernet_ip

    is_slirp = (
        (ssh_port is not None and ssh_port > 0)
        or ("-netdev user" in cmdline)
        or ("-netdev" not in cmdline and network_enabled)
    )
    if is_slirp:
        return "10.0.2.15 (NAT)"

    return None

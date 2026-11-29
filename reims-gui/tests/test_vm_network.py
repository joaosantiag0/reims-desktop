from __future__ import annotations

import json
import os
import shutil
import socket
import tempfile
import threading

from reims_gui.core.ctl_client import ReimsCtlClient, vm_info_from_upstream
from reims_gui.core.models import VmStatus
from reims_gui.core.vm_network import (
    get_ip_from_guest_agent,
    get_ip_from_qmp_usernet,
    normalize_mac,
    parse_dnsmasq_leases,
    parse_proc_net_arp,
    parse_qmp_usernet_ip,
    resolve_vm_ip,
)


def test_normalize_mac():
    assert normalize_mac("52:54:00:12:34:56") == "52:54:00:12:34:56"
    assert normalize_mac("52-54-00-AB-CD-EF") == "52:54:00:ab:cd:ef"
    assert normalize_mac("52:54:0:12:3:56") == "52:54:00:12:03:56"
    assert normalize_mac("invalid") is None
    assert normalize_mac(None) is None


def test_parse_proc_net_arp():
    arp_table = (
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.122.1    0x1         0x2         52:54:00:aa:bb:cc     *        virbr0\n"
        "192.168.122.50   0x1         0x0         52:54:00:12:34:56     *        virbr0\n"
        "192.168.122.88   0x1         0x2         52:54:00:12:34:56     *        virbr0\n"
    )
    assert parse_proc_net_arp(arp_table, "52:54:00:12:34:56") == "192.168.122.88"
    assert parse_proc_net_arp(arp_table, "52:54:00:ff:ff:ff") is None


def test_parse_dnsmasq_leases():
    leases = (
        "1732800000 52:54:00:12:34:56 192.168.122.42 macos-tahoe *\n"
        "1732800100 52:54:00:de:ad:be 192.168.122.99 other *\n"
    )
    assert parse_dnsmasq_leases(leases, "52:54:00:12:34:56") == "192.168.122.42"
    assert parse_dnsmasq_leases(leases, "00:11:22:33:44:55") is None


def test_parse_qmp_usernet_ip():
    usernet_out = (
        "VLAN 0 (net0):\n"
        "  Protocol[State]    FD  Source Address  Port   Dest. Address  Port RecvQ SendQ\n"
        "  TCP[ESTABLISHED]   14  10.0.2.15       49152  17.253.144.10  443   0     0\n"
        "  UDP[120 sec]       15  10.0.2.2        53     10.0.2.15      51234 0     0\n"
    )
    assert parse_qmp_usernet_ip(usernet_out) == "10.0.2.15"
    assert parse_qmp_usernet_ip("TCP[LISTEN] 10.0.2.2 22") is None


def test_get_ip_from_guest_agent_socket():
    sock_dir = tempfile.mkdtemp(prefix="reims-qga-", dir="/tmp")
    sock_path = os.path.join(sock_dir, "qga.sock")

    def _server():
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
            srv.bind(sock_path)
            srv.listen(1)
            conn, _ = srv.accept()
            with conn:
                conn.recv(4096)
                payload = {
                    "return": [
                        {
                            "name": "lo0",
                            "ip-addresses": [{"ip-address-type": "ipv4", "ip-address": "127.0.0.1"}],
                        },
                        {
                            "name": "en0",
                            "ip-addresses": [{"ip-address-type": "ipv4", "ip-address": "192.168.1.77"}],
                        },
                    ]
                }
                conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))

    t = threading.Thread(target=_server, daemon=True)
    t.start()
    try:
        # Wait briefly for socket bind before querying
        for _ in range(20):
            if os.path.exists(sock_path):
                break
            t.join(timeout=0.02)
        assert get_ip_from_guest_agent(sock_dir) == "192.168.1.77"
    finally:
        t.join(timeout=1)
        shutil.rmtree(sock_dir, ignore_errors=True)


def test_get_ip_from_qmp_usernet_socket():
    sock_dir = tempfile.mkdtemp(prefix="reims-qmp-", dir="/tmp")
    sock_path = os.path.join(sock_dir, "qmp.sock")

    def _server():
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
            srv.bind(sock_path)
            srv.listen(1)
            conn, _ = srv.accept()
            with conn:
                conn.sendall((json.dumps({"QMP": {"version": {"qemu": {"major": 9}}}}) + "\n").encode("utf-8"))
                reader = conn.makefile("r", encoding="utf-8")
                reader.readline()  # qmp_capabilities
                conn.sendall(b'{"return": {}}\n')
                reader.readline()  # human-monitor-command
                conn.sendall(
                    (json.dumps({"return": "TCP[ESTABLISHED] 10.0.2.15 50000 1.1.1.1 443 0 0\n"}) + "\n").encode("utf-8")
                )

    t = threading.Thread(target=_server, daemon=True)
    t.start()
    try:
        for _ in range(20):
            if os.path.exists(sock_path):
                break
            t.join(timeout=0.02)
        assert get_ip_from_qmp_usernet(sock_dir) == "10.0.2.15 (NAT)"
    finally:
        t.join(timeout=1)
        shutil.rmtree(sock_dir, ignore_errors=True)


def test_resolve_vm_ip_stopped_and_disabled():
    assert resolve_vm_ip(is_running=False, network_enabled=True, ssh_port=2222) is None
    assert resolve_vm_ip(is_running=True, network_enabled=False, ssh_port=2222) is None


def test_resolve_vm_ip_slirp_fallback():
    assert resolve_vm_ip(is_running=True, network_enabled=True, ssh_port=2222) == "10.0.2.15 (NAT)"


def test_vm_info_from_upstream_reads_toml_and_resolves_ip(tmp_path):
    vm_dir = tmp_path / "Tahoe"
    vm_dir.mkdir()
    (vm_dir / "vm.toml").write_text(
        "[network]\nenabled = true\nssh_port = 2222\nmac = \"52:54:00:12:34:56\"\n",
        encoding="utf-8",
    )
    vm_running = vm_info_from_upstream(
        {"name": "Tahoe", "state": "running", "dir": str(vm_dir), "pid": os.getpid()},
        {"cpus": "4", "memory": "8 GiB"},
    )
    assert vm_running.status == VmStatus.RUNNING
    assert vm_running.ssh_port == 2222
    assert vm_running.ip_address is not None

    vm_stopped = vm_info_from_upstream(
        {"name": "Tahoe", "state": "stopped", "dir": str(vm_dir)},
        {"cpus": "4", "memory": "8 GiB"},
    )
    assert vm_stopped.ip_address is None


def test_mock_client_exposes_and_updates_ip():
    client = ReimsCtlClient(mock=True)
    vms = {vm.name: vm for vm in client.list_vms()}
    assert vms["macOS-Tahoe-Dev"].ip_address == "10.0.2.15 (NAT)"
    assert vms["macOS-Sequoia-Test"].ip_address is None

    assert client.start_vm("macOS-Sequoia-Test") is True
    vms_after_start = {vm.name: vm for vm in client.list_vms()}
    assert vms_after_start["macOS-Sequoia-Test"].ip_address == "10.0.2.15 (NAT)"

    assert client.stop_vm("macOS-Sequoia-Test") is True
    vms_after_stop = {vm.name: vm for vm in client.list_vms()}
    assert vms_after_stop["macOS-Sequoia-Test"].ip_address is None

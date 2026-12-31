"""Per-version CLI capability detection for reims-ctl.

Different reims-vgpu builds expose different commands and flags. The GUI and
Web Console ask this module what a VM's pinned version supports so commands
never send unsupported flags and controls can be hidden/disabled accordingly.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

_FLAG_RE = re.compile(r"(?<!\S)--([a-z0-9][a-z0-9-]*)\b")
_COMMAND_RE = re.compile(r"(?m)^[ \t]{2}([a-z][a-z0-9-]+)(?:[ \t]+\S|[ \t]*$)")
_CACHE: Dict[Tuple[str, float], Dict[str, Any]] = {}

_UPSTREAM_MARKERS = ("reims-vgpu", "reims-ctl")
_DESKTOP_CREATE_FLAGS = ("--memory-mib", "--disk-gb")


def parse_flags(help_text: str) -> List[str]:
    return sorted(set(_FLAG_RE.findall(help_text or "")))


def parse_commands(help_text: str) -> List[str]:
    return sorted(set(_COMMAND_RE.findall(help_text or "")))


def _desktop_capabilities(version_id: str, binary: str) -> Dict[str, Any]:
    commands = ["create", "delete", "doctor", "gpus", "list", "start", "stop"]
    create_flags = [
        "cpus",
        "disk-gb",
        "gpu",
        "installer",
        "macos",
        "memory-mib",
        "start",
    ]
    set_flags: List[str] = []
    start_flags = ["headless"]
    return _build_capabilities(
        version_id,
        binary,
        backend="desktop",
        commands=commands,
        create_flags=create_flags,
        set_flags=set_flags,
        start_flags=start_flags,
        stop_flags=[],
        update_opencore_flags=[],
        probed=False,
    )


def capabilities_from_help(
    version_id: str,
    binary: str,
    *,
    top_help: str,
    create_help: str,
    set_help: str = "",
    start_help: str = "",
    stop_help: str = "",
    update_opencore_help: str = "",
    snapshot_help: str = "",
    probed: bool = True,
) -> Dict[str, Any]:
    combined = "\n".join([top_help or "", create_help or ""])
    create_flags = parse_flags(create_help)
    if any(flag.lstrip("-") in create_flags for flag in _DESKTOP_CREATE_FLAGS) or (
        "reims-desktop-ctl" in (top_help or "") and not any(flag.lstrip("-") in create_flags for flag in ("macos", "ipsw", "disk-size"))
    ):
        return _desktop_capabilities(version_id, binary)
    backend = "upstream" if any(m in combined for m in _UPSTREAM_MARKERS) else "upstream"
    commands = parse_commands(top_help)
    if not commands:
        commands = sorted(
            c for c in ("create", "delete", "doctor", "gpus", "list", "set", "show", "start", "stop")
            if re.search(rf"(?m)^\s+{c}\b", top_help or "")
        )
    return _build_capabilities(
        version_id,
        binary,
        backend=backend,
        commands=commands,
        create_flags=create_flags,
        set_flags=parse_flags(set_help),
        start_flags=parse_flags(start_help),
        stop_flags=parse_flags(stop_help),
        update_opencore_flags=parse_flags(update_opencore_help),
        snapshot_commands=parse_commands(snapshot_help),
        probed=probed,
    )


def _build_capabilities(
    version_id: str,
    binary: str,
    *,
    backend: str,
    commands: Sequence[str],
    create_flags: Sequence[str],
    set_flags: Sequence[str],
    start_flags: Sequence[str],
    stop_flags: Sequence[str],
    update_opencore_flags: Sequence[str],
    snapshot_commands: Sequence[str] = (),
    probed: bool,
) -> Dict[str, Any]:
    cmd_set: Set[str] = set(commands)
    c = set(create_flags)
    s = set(set_flags)
    st = set(start_flags)
    sp = set(stop_flags)
    uo = set(update_opencore_flags)
    snapshot = "snapshot" in cmd_set
    snap_cmds: Set[str] = set(snapshot_commands)
    supports: Dict[str, Any] = {
        "create_dir": "dir" in c,
        "create_cpus": "cpus" in c,
        "create_memory": "memory" in c,
        "create_disk_size": "disk-size" in c or "disk-gb" in c,
        "create_disk": "disk" in c,
        "create_disk_mode": "disk-mode" in c,
        "create_macos": "macos" in c,
        "create_offline": "offline" in c,
        "create_prev_lang": "prev-lang" in c,
        "create_installer": "installer" in c,
        "create_ipsw": "ipsw" in c,
        "create_opencore": "opencore" in c,
        "create_graphics": "graphics" in c,
        "create_displays": "displays" in c,
        "create_resolution": "resolution" in c,
        "create_refresh_rate": "refresh-rate" in c,
        "create_borderless": "borderless" in c,
        "create_audio": "audio" in c,
        "create_network": "network" in c,
        "create_ssh_port": "ssh-port" in c,
        "create_mac": "mac" in c,
        "create_forward": "forward" in c,
        "create_logs": "logs" in c,
        "create_gpu": "gpu" in c,
        "create_wireless": "wireless" in c,
        "create_headless": "headless" in c,
        "set_cpus": "cpus" in s,
        "set_memory": "memory" in s,
        "set_graphics": "graphics" in s,
        "set_displays": "displays" in s,
        "set_disk_controller": "disk-controller" in s,
        "set_resolution": "resolution" in s,
        "set_borderless": "borderless" in s,
        "set_refresh_rate": "refresh-rate" in s,
        "set_gpu": "gpu" in s,
        "set_logs": "logs" in s,
        "set_log_level": "log-level" in s,
        "set_audio": "audio" in s,
        "set_audio_backend": "audio-backend" in s,
        "set_network": "network" in s,
        "set_ssh_port": "ssh-port" in s,
        "set_mac": "mac" in s,
        "set_forward": "forward" in s,
        "set_capture": "capture" in s,
        "set_stop_timeout": "stop-timeout" in s,
        "set_extra_args": "extra-args" in s,
        "set_env": "env" in s,
        "set_serial": "serial" in s,
        "set_webcam": "webcam" in s,
        "set_audio_input": "audio-input" in s,
        "set_audio_output": "audio-output" in s,
        "start_headless": "headless" in st,
        "start_extra_args": "extra-args" in st,
        "start_env": "env" in st,
        "start_discard_suspended": "discard-suspended" in st,
        "stop_force": "force" in sp,
        "stop_timeout": "timeout" in sp,
        "update_opencore_boot_selection": "boot-selection" in uo,
        "update_opencore_sip": "sip" in uo,
        "suspend": "suspend" in cmd_set,
        "displays": "displays" in cmd_set,
        "screenshots": "screenshot" in cmd_set,
        "mcp_server": "mcp-server" in cmd_set,
        "webcams": "webcams" in cmd_set,
        "audio_devices": "audio-devices" in cmd_set,
        "usb": "usb" in cmd_set,
        "bluetooth_sharing": "bluetooth-sharing" in cmd_set,
        "bridge": "bridge" in cmd_set,
        "disks": "disks" in cmd_set,
        "snapshot": snapshot,
        "snapshot_rename": snapshot and (not snap_cmds or "rename" in snap_cmds),
        "snapshot_go_back": snapshot and "go-back" in snap_cmds,
        "report": "report" in cmd_set,
        "update_opencore": "update-opencore" in cmd_set,
        "insert": "insert" in cmd_set,
        "eject": "eject" in cmd_set,
        "rename": "rename" in cmd_set,
        "resize": "resize" in cmd_set,
        "logs": "logs" in cmd_set,
        "downloads": "downloads" in cmd_set,
        "gpus": "gpus" in cmd_set,
        "doctor": "doctor" in cmd_set,
        "update": "update" in cmd_set,
    }
    return {
        "version_id": version_id,
        "binary": binary,
        "backend": backend,
        "commands": sorted(cmd_set),
        "flags": {
            "create": sorted(c),
            "set": sorted(s),
            "start": sorted(st),
            "stop": sorted(sp),
            "update_opencore": sorted(uo),
        },
        "supports": supports,
        "probed": probed,
    }


def _run_help(binary: str, env: Optional[Dict[str, str]], *args: str) -> str:
    try:
        res = subprocess.run(
            [binary, *args, "--help"],
            capture_output=True,
            text=True,
            timeout=5,
            env=env,
            check=False,
        )
        return (res.stdout or "") + (res.stderr or "")
    except Exception:
        return ""


def all_capabilities(version_id: str = "system", binary: str = "") -> Dict[str, Any]:
    """Capabilities with every known command/flag (mock and fallback UI)."""
    return _build_capabilities(
        version_id,
        binary,
        backend="upstream",
        commands=[
            "audio-devices", "bluetooth-sharing", "bridge", "create", "delete",
            "disks", "displays", "doctor", "downloads", "eject", "gpus", "insert",
            "list", "logs", "mcp-server", "rename", "report", "resize", "resume",
            "screenshot", "set", "show", "snapshot", "start", "stop", "suspend",
            "update", "update-opencore", "usb", "webcams",
        ],
        create_flags=[
            "audio", "borderless", "cpus", "dir", "disk", "disk-mode",
            "disk-size", "displays", "forward", "gpu", "graphics", "headless",
            "installer", "ipsw", "logs", "mac", "macos", "memory", "network",
            "offline", "opencore", "prev-lang", "refresh-rate", "resolution",
            "ssh-port", "start", "wireless",
        ],
        set_flags=[
            "audio", "audio-backend", "audio-input", "audio-output", "borderless",
            "capture", "cpus", "disk-controller", "displays", "env", "extra-args",
            "forward", "gpu", "graphics", "log-level", "logs", "mac", "memory",
            "network", "refresh-rate", "resolution", "serial", "ssh-port",
            "stop-timeout", "webcam",
        ],
        start_flags=["discard-suspended", "env", "extra-args", "headless", "yes"],
        stop_flags=["force", "timeout"],
        update_opencore_flags=["boot-selection", "sip"],
        snapshot_commands=["delete", "go-back", "list", "rename", "restore", "take"],
        probed=True,
    )


def probe_capabilities(
    binary: str,
    version_id: str = "system",
    *,
    env: Optional[Dict[str, str]] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """Probe a reims-ctl binary's help output and cache by path + mtime."""
    binary = str(binary)
    try:
        mtime = os.path.getmtime(binary)
    except OSError:
        mtime = 0.0
    key = (binary, mtime)
    if use_cache and key in _CACHE:
        cached = dict(_CACHE[key])
        cached["version_id"] = version_id
        return cached
    if not binary or not Path(binary).is_file():
        caps = all_capabilities(version_id, binary)
        caps["probed"] = False
        if use_cache:
            _CACHE[key] = dict(caps)
        return caps
    top_help = _run_help(binary, env)
    create_help = _run_help(binary, env, "create")
    if not top_help and not create_help:
        caps = _desktop_capabilities(version_id, binary)
        caps["probed"] = False
        if use_cache:
            _CACHE[key] = dict(caps)
        return caps
    caps = capabilities_from_help(
        version_id,
        binary,
        top_help=top_help,
        create_help=create_help,
        set_help=_run_help(binary, env, "set"),
        start_help=_run_help(binary, env, "start"),
        stop_help=_run_help(binary, env, "stop"),
        update_opencore_help=_run_help(binary, env, "update-opencore"),
        snapshot_help=_run_help(binary, env, "snapshot"),
        probed=True,
    )
    if use_cache:
        _CACHE[key] = dict(caps)
    return caps


def clear_cache() -> None:
    _CACHE.clear()

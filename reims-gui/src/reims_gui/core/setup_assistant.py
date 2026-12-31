#!/usr/bin/env python3
"""First-run assistant: Wi-Fi, upstream download and progress.

Why this exists
---------------
The ISO ships a fallback control CLI (the upstream ``reims-ctl`` stack is
~1.5 GB and is not embedded), and ``reims-firstboot-setup`` fetches it. Until
now that only happened through a systemd unit at boot: a machine with no Wi-Fi
configured waited 60 s, gave up, and the user was left with the fallback —
``reims-ctl`` answered with our bash script and no macOS recovery image was
ever downloaded.

This module is the logic behind the window that fixes that: list the Wi-Fi
networks, connect, and download/install the upstream stack with progress. It
imports no Qt, so the whole thing is testable without a display.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

logger = logging.getLogger(__name__)

UPSTREAM_CTL = "/usr/bin/reims-ctl"
FIRSTBOOT_SETUP = "/usr/bin/reims-firstboot-setup"
NMCLI = "nmcli"

# The upstream binary's help names the project; the bash fallback prints
# "Uso: reims-desktop-ctl ..." and does not. Same test the first-boot script
# uses to decide whether the stack is really installed.
_UPSTREAM_MARKER = "reims-vgpu"


@dataclass
class WifiNetwork:
    """One Wi-Fi network as ``nmcli device wifi list`` reports it."""

    ssid: str
    signal: int = 0
    security: str = ""
    in_use: bool = False

    @property
    def secured(self) -> bool:
        return bool(self.security) and self.security != "--"


@dataclass
class SetupResult:
    ok: bool
    log: str = ""
    error: Optional[str] = None  # None | "no_privilege" | "failed" | "no_script"


def _run(cmd: List[str], timeout: float = 15.0) -> Tuple[int, str]:
    """Run a command and return (rc, combined output). Never raises."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except Exception as e:  # noqa: BLE001 - reported to the caller
        logger.debug("command failed: %s (%s)", cmd, e)
        return 1, str(e)
    return res.returncode, "\n".join(p for p in (res.stdout, res.stderr) if p).strip()


def upstream_installed(ctl_path: str = UPSTREAM_CTL) -> bool:
    """True when ``ctl_path`` is the Rust reims-ctl, not our bash fallback."""
    if not (os.path.isfile(ctl_path) and os.access(ctl_path, os.X_OK)):
        return False
    # The real upstream package ships this exact layout:
    #   /usr/bin/reims-ctl -> reims-desktop-ctl   (ELF Rust binary)
    # so a symlink named ``reims-desktop-*`` is NOT evidence of the fallback.
    # The bash fallback has the same target name; it is rejected below because
    # it is a script (not ELF) and its --help does not name reims-vgpu.
    try:
        with open(ctl_path, "rb") as fh:
            is_elf = fh.read(4) == b"\x7fELF"
    except OSError:
        return False
    if not is_elf:
        return False
    rc, out = _run([ctl_path, "--help"], timeout=8)
    return rc == 0 and _UPSTREAM_MARKER in out


def setup_needed(ctl_path: str = UPSTREAM_CTL) -> bool:
    """True when the upstream stack still has to be fetched and installed."""
    return not upstream_installed(ctl_path)


# --------------------------------------------------------------------------- #
# Wi-Fi (NetworkManager)
# --------------------------------------------------------------------------- #
def _split_escaped(line: str) -> List[str]:
    """Split an ``nmcli -t`` line on unescaped colons.

    nmcli escapes separators inside field values with a backslash, so an SSID
    containing ``:`` must not be split apart.
    """
    fields: List[str] = []
    current: List[str] = []
    escaped = False
    for ch in line:
        if escaped:
            current.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
    if escaped:
        current.append("\\")
    fields.append("".join(current))
    return fields


def parse_nmcli_wifi(text: str) -> List[WifiNetwork]:
    """Parse ``nmcli -t -f IN-USE,SSID,SIGNAL,SECURITY device wifi list``.

    Duplicate SSIDs (one per BSSID) collapse into the strongest entry, and a
    connected network always wins so the list can mark it.
    """
    best: dict = {}
    for raw in text.splitlines():
        line = raw.strip("\n")
        if not line:
            continue
        fields = _split_escaped(line)
        if len(fields) < 4:
            continue
        in_use, ssid, signal, security = fields[0], fields[1].strip(), fields[2], fields[3]
        if not ssid:
            continue
        try:
            strength = int(signal)
        except ValueError:
            strength = 0
        net = WifiNetwork(
            ssid=ssid,
            signal=strength,
            security=security.strip(),
            in_use=in_use.strip() == "*",
        )
        prev = best.get(ssid)
        if prev is None or net.in_use or (not prev.in_use and net.signal > prev.signal):
            best[ssid] = net
    return sorted(
        best.values(),
        key=lambda n: (not n.in_use, -n.signal, n.ssid.lower()),
    )


def list_wifi_networks(rescan: bool = True, mock: bool = False) -> List[WifiNetwork]:
    """Return the visible Wi-Fi networks, strongest first."""
    if mock:
        return [
            WifiNetwork(ssid="Casa-Fibra", signal=87, security="WPA2", in_use=True),
            WifiNetwork(ssid="Vizinho-5G", signal=54, security="WPA2"),
            WifiNetwork(ssid="Cafe-Livre", signal=31, security=""),
        ]
    cmd = [NMCLI, "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list"]
    if rescan:
        cmd += ["--rescan", "yes"]
    rc, out = _run(cmd, timeout=25)
    if rc != 0:
        logger.debug("nmcli wifi list failed: %s", out)
        return []
    return parse_nmcli_wifi(out)


def connection_state(mock: bool = False) -> str:
    """NetworkManager's state: "connected", "disconnected", ... or ""."""
    if mock:
        return "connected"
    rc, out = _run([NMCLI, "-t", "-f", "STATE", "general"], timeout=8)
    return out.strip().lower() if rc == 0 else ""


def is_online(mock: bool = False) -> bool:
    return connection_state(mock=mock).startswith("connected")


def connect_wifi(ssid: str, password: Optional[str] = None, mock: bool = False) -> Tuple[bool, str]:
    """Join a Wi-Fi network. Returns (ok, message)."""
    if not ssid:
        return False, "ssid vazio"
    if mock:
        return True, f"[mock] conectado em {ssid}"
    cmd = [NMCLI, "--wait", "60", "device", "wifi", "connect", ssid]
    if password:
        cmd += ["password", password]
    rc, out = _run(cmd, timeout=90)
    if rc == 0:
        return True, out or f"conectado em {ssid}"
    return False, out


# --------------------------------------------------------------------------- #
# Download / install with progress
# --------------------------------------------------------------------------- #
# The first-boot script's log lines, in order, mapped to the percentage the
# window shows. Values are the point the bar reaches when that phase starts.
SETUP_PHASES: Tuple[Tuple[str, int], ...] = (
    ("Verificando requisito de kernel", 10),
    ("Verificando driver NVIDIA", 20),
    ("Baixando reims-vgpu", 35),
    ("Instalando reims-vgpu", 65),
    ("Sincronizando o apt", 85),
    ("Stack upstream instalado", 100),
)


def progress_for_line(line: str) -> Optional[int]:
    """Map one line of the setup output to a progress percentage."""
    for needle, pct in SETUP_PHASES:
        if needle.lower() in line.lower():
            return pct
    return None


# Lines printed only when the setup actually installed something that needs a
# full reboot (a new kernel, or the proprietary NVIDIA driver). The final
# "stack installed" line is not enough: a re-run with everything already in
# place must not ask for a reboot.
_REBOOT_REQUIRED_MARKERS = (
    "reinicie o sistema para carregar os modulos nvidia",
    "reinicie para ativá-lo",
)


def line_requires_reboot(line: str) -> bool:
    """True when a setup log line says a reboot is required to apply changes."""
    low = line.lower()
    return any(marker in low for marker in _REBOOT_REQUIRED_MARKERS)


def reboot_system(mock: bool = False) -> bool:
    """Ask the running system to reboot now. Returns False if it could not."""
    if mock:
        return True
    for cmd in (["systemctl", "reboot"], ["loginctl", "reboot"], ["pkexec", "systemctl", "reboot"]):
        if shutil.which(cmd[0]) is None:
            continue
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                return True
        except Exception as e:  # noqa: BLE001 - try the next fallback
            logger.debug("reboot via %s failed: %s", cmd, e)
    return False


def _privilege_prefix() -> Optional[List[str]]:
    """Command prefix that runs a script as root (pkexec, else sudo -n)."""
    if os.geteuid() == 0:
        return []
    pkexec = shutil.which("pkexec")
    if pkexec:
        return [pkexec, "sh", "-c"]
    sudo = shutil.which("sudo")
    if sudo:
        return [sudo, "-n", "sh", "-c"]
    return None


def run_setup(
    on_progress: Optional[Callable[[int], None]] = None,
    on_log: Optional[Callable[[str], None]] = None,
    mock: bool = False,
) -> SetupResult:
    """Download and install the upstream stack, streaming progress.

    Reuses ``reims-firstboot-setup`` so there is one implementation of the
    download/install (and of the "verify before marking done" rule); this only
    adds live output. ``REIMS_FORCE=1`` skips its once-per-boot guard.
    """
    def emit(line: str) -> None:
        if on_log is not None:
            on_log(line)
        pct = progress_for_line(line)
        if pct is not None and on_progress is not None:
            on_progress(pct)

    if mock or os.environ.get("REIMS_MOCK_SETUP") == "1":
        for line in (
            "== Reims Desktop: setup do host ==",
            "Verificando requisito de kernel (>= 7.2) para o reims-vgpu ...",
            "Verificando driver NVIDIA ...",
            "Baixando reims-vgpu (upstream) ...",
            "Instalando reims-vgpu ...",
            "Sincronizando o apt ...",
            "Stack upstream instalado com sucesso.",
        ):
            emit(line)
        return SetupResult(ok=True, log="[mock] setup simulado")

    if not (os.path.isfile(FIRSTBOOT_SETUP) and os.access(FIRSTBOOT_SETUP, os.X_OK)):
        return SetupResult(
            ok=False,
            log=f"{FIRSTBOOT_SETUP} ausente; instale o pacote reims-core",
            error="no_script",
        )

    prefix = _privilege_prefix()
    if prefix is None:
        return SetupResult(ok=False, log="pkexec/sudo indisponíveis", error="no_privilege")

    # With pkexec/sudo the prefix runs `sh -c` and the env assignment is part of
    # the shell line; as root there is no shell, so `env` sets it. Passing the
    # whole "VAR=value /path" string to Popen without a shell tried to exec a
    # file with that literal name.
    if prefix:
        cmd = prefix + [f"REIMS_FORCE=1 {FIRSTBOOT_SETUP}"]
    else:
        cmd = ["env", "REIMS_FORCE=1", FIRSTBOOT_SETUP]

    lines: List[str] = []
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        if proc.stdout is not None:
            for raw in iter(proc.stdout.readline, ""):
                line = raw.rstrip("\n")
                # curl --progress-bar redraws with \r; keep the final state only.
                for piece in line.split("\r"):
                    if piece.strip():
                        lines.append(piece)
                        emit(piece)
        proc.wait(timeout=1800)
    except Exception as e:  # noqa: BLE001 - surfaced to the dialog
        logger.error("setup run failed: %s", e)
        return SetupResult(ok=False, log="\n".join(lines + [str(e)]), error="failed")

    log = "\n".join(lines).strip()
    if proc.returncode != 0:
        error = "no_privilege" if proc.returncode in (126, 127) else "failed"
        return SetupResult(ok=False, log=log, error=error)

    if not upstream_installed():
        # The script verifies this too; keep the guarantee here as well so the
        # dialog never reports success over a fallback that stayed behind.
        return SetupResult(ok=False, log=log, error="failed")
    return SetupResult(ok=True, log=log)

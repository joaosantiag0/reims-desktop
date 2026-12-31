#!/usr/bin/env python3
"""Host repair logic for the Reims Desktop doctor dialog.

The GUI used to *tell* the user to run a shell command (for example
``sudo /usr/bin/reims-firstboot-setup``) and leave them to it. This module
builds and runs that repair automatically, with the same elevation the rest of
the app uses (pkexec for a polkit prompt, falling back to ``sudo -n``).

Nothing here imports Qt: the dialog drives it, which keeps the logic testable
without a display.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from reims_gui.core.models import DoctorHealth

logger = logging.getLogger(__name__)

FIRSTBOOT_SETUP = "/usr/bin/reims-firstboot-setup"
KERNEL_INSTALLER = "/usr/bin/reims-install-kernel"

# Human uids start here (system accounts are below 1000).
_HUMAN_UID_MIN = 1000
_HUMAN_UID_MAX = 65534


@dataclass
class RepairResult:
    """Outcome of a repair attempt.

    ``error`` is a stable machine code so the dialog can pick a localized
    message: ``None`` on success, or ``"no_privilege"`` / ``"failed"``.
    """

    ok: bool
    log: str = ""
    error: Optional[str] = None
    unfixable: List[str] = field(default_factory=list)


def failing_items(health: DoctorHealth) -> List[str]:
    """Return the doctor keys that are currently failing."""
    checks = (
        ("kvm", health.kvm_ok),
        ("udmabuf", health.udmabuf_ok),
        ("vulkan", health.vulkan_ok),
        ("qemu", health.qemu_ok),
        ("kernel", health.kernel_ok),
    )
    return [key for key, ok in checks if not ok]


def unfixable_items(health: DoctorHealth) -> List[str]:
    """Items a script cannot repair by itself (need a driver install)."""
    return ["vulkan"] if not health.vulkan_ok else []


def build_repair_script(health: DoctorHealth) -> str:
    """Build the POSIX shell script that fixes the failing checks.

    Each block is gated on the corresponding failure so a healthy host is never
    touched. ``reims-firstboot-setup`` is reused for QEMU/vgpu instead of
    duplicating its download/install logic; ``REIMS_FORCE=1`` skips its
    once-per-boot guard so a repair can run again after the first boot.
    """
    lines: List[str] = [
        "set -e",
        'echo "== Reims Desktop: reparo do host =="',
    ]

    if not health.kvm_ok:
        lines += [
            'echo "-> kvm: carregando modulo e ajustando grupos"',
            "modprobe kvm 2>/dev/null || true",
            "for u in $(awk -F: '$3>=%d && $3<%d {print $1}' /etc/passwd); do "
            'usermod -aG kvm "$u" || true; done' % (_HUMAN_UID_MIN, _HUMAN_UID_MAX),
        ]

    if not health.udmabuf_ok:
        lines += [
            'echo "-> udmabuf: carregando modulo, udev e permissoes"',
            "modprobe udmabuf 2>/dev/null || true",
            "if command -v udevadm >/dev/null 2>&1; then "
            "udevadm control --reload-rules || true; "
            "udevadm trigger --subsystem-match=misc "
            "--sysname-match=kvm --sysname-match=udmabuf || true; fi",
            "chgrp kvm /dev/udmabuf 2>/dev/null || true",
            "chmod 660 /dev/udmabuf 2>/dev/null || true",
        ]

    if not health.qemu_ok:
        lines += [
            'echo "-> qemu: executando setup do stack reims-vgpu"',
            "if [ -x %s ]; then REIMS_FORCE=1 %s; "
            'else echo "reims-firstboot-setup ausente; instale o pacote reims-core"; fi'
            % (FIRSTBOOT_SETUP, FIRSTBOOT_SETUP),
        ]

    if not health.kernel_ok:
        lines += [
            'echo "-> kernel: instalando kernel >= 7.2 (requisito do reims-vgpu)"',
            "if [ -x %s ]; then %s; "
            'else echo "reims-install-kernel ausente; atualize o pacote reims-core"; fi'
            % (KERNEL_INSTALLER, KERNEL_INSTALLER),
            'echo "   reinicie depois do reparo para o kernel novo entrar em uso"',
        ]

    if not health.vulkan_ok:
        lines += [
            'echo "-> vulkan: instalando driver NVIDIA proprietario, se houver GPU NVIDIA"',
            "if [ -x /usr/bin/reims-install-nvidia ]; then /usr/bin/reims-install-nvidia || "
            'echo "AVISO: driver NVIDIA nao instalado (Vulkan NVIDIA/Mesa pode exigir instalacao manual)"; '
            'else echo "reims-install-nvidia ausente; atualize o pacote reims-core"; fi',
            'echo "   reinicie depois do reparo para carregar o driver NVIDIA"',
        ]

    lines.append('echo "== reparo concluido =="')
    return "\n".join(lines)


def _privilege_prefix() -> Optional[List[str]]:
    """Return the command prefix to run a shell script as root.

    Mirrors the rest of the app: a polkit prompt via ``pkexec`` when present,
    otherwise a non-interactive ``sudo -n``. Returns ``None`` when neither is
    available and we are not root.
    """
    if os.geteuid() == 0:
        return []
    pkexec = shutil.which("pkexec")
    if pkexec:
        return [pkexec, "sh", "-c"]
    sudo = shutil.which("sudo")
    if sudo:
        return [sudo, "-n", "sh", "-c"]
    return None


def run_doctor_repair(
    health: DoctorHealth,
    mock: bool = False,
    log_callback: Optional[Callable[[str], None]] = None,
) -> RepairResult:
    """Run the repair script for the failing checks.

    ``mock`` (or ``REIMS_MOCK_DOCTOR_REPAIR=1``) short-circuits execution so the
    UI can be exercised without root or hardware.
    """
    def emit(line: str) -> None:
        if log_callback is not None:
            log_callback(line)

    items = failing_items(health)
    vulkan = unfixable_items(health)
    if not items:
        return RepairResult(ok=True, log="", unfixable=vulkan)

    script = build_repair_script(health)

    if mock or os.environ.get("REIMS_MOCK_DOCTOR_REPAIR") == "1":
        emit("[mock] " + script.replace("\n", "\n[mock] "))
        return RepairResult(ok=True, log="[mock] reparo simulado", unfixable=vulkan)

    prefix = _privilege_prefix()
    if prefix is None:
        return RepairResult(
            ok=False,
            log="pkexec/sudo não disponíveis para reparar o host",
            error="no_privilege",
            unfixable=vulkan,
        )

    emit(script)
    try:
        res = subprocess.run(
            prefix + [script],
            capture_output=True,
            text=True,
            timeout=1800,
        )
    except Exception as e:  # noqa: BLE001 - surfaced to the user
        logger.error("Falha ao executar reparo do host: %s", e)
        return RepairResult(ok=False, log=str(e), error="failed", unfixable=vulkan)

    log = "\n".join(part for part in (res.stdout, res.stderr) if part).strip()
    if res.returncode != 0:
        logger.error("Reparo do host falhou (rc=%s): %s", res.returncode, log[-800:])
        # pkexec: 126 = autenticação cancelada/negada, 127 = não autorizado.
        error = "no_privilege" if res.returncode in (126, 127) else "failed"
        return RepairResult(ok=False, log=log, error=error, unfixable=vulkan)

    logger.info("Reparo do host concluído")
    return RepairResult(ok=True, log=log, unfixable=vulkan)

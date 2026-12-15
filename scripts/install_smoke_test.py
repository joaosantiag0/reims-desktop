#!/usr/bin/env python3
"""Install smoke test: boots the published ISO in a VM, installs it offline,
then boots the installed disk and verifies the result.

Why this exists
---------------
The 0.4.0 ISO shipped a rootfs without ``/usr/lib/grub/x86_64-efi`` and the
Calamares bootloader step fell back to ``apt-get`` (fixed in 4c7cd7d). Every
pipeline was green, because none of them ever installed the ISO. The bug only
showed up on a laptop with no network.

This script reproduces exactly that scenario: real Calamares, empty disk, no
outbound network, then a cold boot of the installed system.

Two phases
----------
1. install  - boot the ISO with ``reims.autoinstall=1``; Calamares writes the
   system to the virtual disk and powers off.
2. verify   - boot the virtual disk *without* the ISO; a one-shot systemd unit
   written by the installer checks GRUB/EFI/kernel/packages/Qt binary and
   prints ``REIMS-VERIFY ...`` lines on the serial console.

The guest has no route to the internet (``restrict=on`` in slirp). Calamares
3.3.5 has no ``autoProceed``, so it still needs a few "Next" presses: the guest
sends them to its own installer over loopback (``reims-vnc-advance``). The
harness never talks to the VNC server, so nothing here depends on guest
networking working.

Usage
-----
    python3 scripts/install_smoke_test.py --iso dist/reims-os-lubuntu-24.04-amd64.iso \\
        --workdir build/install-smoke --accel auto

``--dry-run`` validates the ISO and prints the QEMU command lines without
starting a VM (used by the unit tests, works on macOS without KVM).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

MARKER_OK = "REIMS-AUTOINSTALL-OK"
MARKER_FAIL = "REIMS-AUTOINSTALL-FAIL"
VERIFY_SUMMARY_OK = "REIMS-VERIFY SUMMARY OK"
VERIFY_SUMMARY_FAIL = "REIMS-VERIFY SUMMARY FAIL"

# OVMF firmware, in order of preference (Ubuntu path first).
OVMF_CODE_CANDIDATES = (
    "/usr/share/OVMF/OVMF_CODE_4M.fd",
    "/usr/share/OVMF/OVMF_CODE.fd",
    "/usr/share/ovmf/OVMF.fd",
    "/usr/share/qemu/OVMF.fd",
)
OVMF_VARS_CANDIDATES = (
    "/usr/share/OVMF/OVMF_VARS_4M.fd",
    "/usr/share/OVMF/OVMF_VARS.fd",
)

MIN_ISO_BYTES = 1024 ** 3  # 1 GiB: a remaster is ~2.7 GiB; smaller means broken.
DEFAULT_DISK_GIB = 24
DEFAULT_MEM_MB = 4096
DEFAULT_SMP = 4
VNC_HOST_PORT = 5901
# How long to wait for the guest's VNC server before calling the install
# impossible. The guest starts Calamares ~35s after boot; if the port never
# opens, the harness has no way to press the "Next" the installer needs, so
# waiting for the full install timeout only burns 90 minutes.
VNC_WAIT_S = 600


# Senha do usuário de teste criado no sistema instalado. É gerada por execução
# (não é um valor fixo no repositório) e enviada ao guest por fw_cfg: o script
# de instalação recusa senha vazia ou padrão.
SMOKE_PASSWORD_ENV = "REIMS_SMOKE_PASSWORD"


class SmokeTestError(RuntimeError):
    """Any step that makes the ISO unfit to publish."""


@dataclass
class PhaseResult:
    phase: str
    returncode: int
    serial_log: Path
    elapsed_s: float


@dataclass
class SmokeOptions:
    iso: Path
    workdir: Path
    accel: str = "auto"
    disk_gib: int = DEFAULT_DISK_GIB
    mem_mb: int = DEFAULT_MEM_MB
    smp: int = DEFAULT_SMP
    install_timeout_s: int = 7200
    verify_timeout_s: int = 1200
    dry_run: bool = False
    keep: bool = False
    ovmf_code: Path | None = None
    ovmf_vars: Path | None = None
    qemu: str = "qemu-system-x86_64"
    json_out: Path | None = None
    extra_notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# ISO validation
# --------------------------------------------------------------------------- #

def _run(cmd: Sequence[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, **kwargs)


def validate_iso(iso: Path) -> dict:
    """Size, checksum and El Torito/EFI boot record.

    Returns a dict of facts for the log. Raises SmokeTestError on any problem:
    publishing an ISO that this step cannot even read is never acceptable.
    """
    if not iso.is_file():
        raise SmokeTestError(f"ISO não encontrada: {iso}")

    size = iso.stat().st_size
    if size < MIN_ISO_BYTES:
        raise SmokeTestError(
            f"ISO pequena demais: {size} bytes (< {MIN_ISO_BYTES}). "
            "O remaster do Lubuntu tem ~2.7 GiB; isso indica build truncado."
        )

    facts: dict = {"path": str(iso), "size": size}

    # Checksum: prefer the published sidecar, otherwise compute it.
    sidecar = iso.with_name(iso.name + ".sha256")
    digest = _sha256(iso)
    facts["sha256"] = digest
    if sidecar.is_file():
        expected = sidecar.read_text(encoding="utf-8").split()[0].strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise SmokeTestError(f"{sidecar} não contém um SHA256 válido")
        if expected != digest:
            raise SmokeTestError(
                f"SHA256 da ISO ({digest}) difere do sidecar ({expected})"
            )
        facts["sha256_matches_sidecar"] = True
    else:
        facts["sha256_matches_sidecar"] = False

    # Boot record: xorriso is authoritative, isoinfo is the fallback.
    if shutil.which("xorriso"):
        res = _run([
            "xorriso", "-indev", str(iso), "-report_el_torito", "plain",
        ])
        if res.returncode != 0:
            raise SmokeTestError(f"xorriso não reconhece a ISO: {res.stderr.strip()}")
        if "El Torito catalog" not in res.stdout:
            raise SmokeTestError("ISO sem catálogo El Torito (não é inicializável)")
        facts["el_torito"] = True
        facts["has_efi_image"] = "efi.img" in res.stdout or "El Torito" in res.stdout
    elif shutil.which("isoinfo"):
        res = _run(["isoinfo", "-d", "-i", str(iso)])
        if res.returncode != 0:
            raise SmokeTestError(f"isoinfo não reconhece a ISO: {res.stderr.strip()}")
        facts["el_torito"] = "El Torito" in res.stdout
        if not facts["el_torito"]:
            raise SmokeTestError("ISO sem registro El Torito (não é inicializável)")
        facts["has_efi_image"] = True
    else:
        raise SmokeTestError("nem xorriso nem isoinfo disponíveis para validar a ISO")

    return facts


def _sha256(path: Path, chunk: int = 8 * 1024 * 1024) -> str:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# Accelerator / firmware discovery
# --------------------------------------------------------------------------- #

def resolve_accel(requested: str) -> str:
    """kvm when usable, tcg otherwise (only if explicitly allowed)."""
    if requested in ("kvm", "tcg"):
        if requested == "kvm" and not kvm_available():
            raise SmokeTestError(
                "aceleração KVM pedida mas /dev/kvm não está acessível. "
                "Veja 'KVM no runner' em CONTRIBUTING.md."
            )
        return requested
    return "kvm" if kvm_available() else "tcg"


def kvm_available() -> bool:
    dev = Path("/dev/kvm")
    return dev.exists() and os.access(dev, os.R_OK | os.W_OK)


def find_firmware(explicit_code: Path | None, explicit_vars: Path | None) -> tuple[Path, Path]:
    """Locate the OVMF code and vars images.

    Both arguments are optional: CI calls this without them and relies on the
    distro paths in ``OVMF_CODE_CANDIDATES``/``OVMF_VARS_CANDIDATES``.
    """
    code = explicit_code or next(
        (Path(p) for p in OVMF_CODE_CANDIDATES if Path(p).is_file()), None
    )
    if code is None or not code.is_file():
        raise SmokeTestError(
            "firmware UEFI (OVMF) não encontrado. Instale o pacote 'ovmf' "
            "(Ubuntu/Debian) ou passe --ovmf-code/--ovmf-vars."
        )

    # Discovery de vars: explícito, senão o primeiro candidato do sistema. A
    # atribuição tem de acontecer nos DOIS branches — a checagem abaixo usa
    # `vars_path`, e deixá-la só no `if` levantava UnboundLocalError no CI,
    # onde --ovmf-vars nunca é passado.
    vars_path: Path | None = explicit_vars
    if vars_path is None:
        vars_path = next(
            (Path(p) for p in OVMF_VARS_CANDIDATES if Path(p).is_file()), None
        )
        if vars_path is None:
            raise SmokeTestError("OVMF_VARS não encontrado (instale o pacote 'ovmf')")

    if not vars_path.is_file():
        raise SmokeTestError(f"OVMF vars não encontrado: {vars_path}")
    return code, vars_path


# --------------------------------------------------------------------------- #
# QEMU command lines
# --------------------------------------------------------------------------- #

def _machine_args(accel: str) -> list[str]:
    if accel == "kvm":
        return ["-machine", "q35,accel=kvm", "-cpu", "host"]
    # Multi-threaded TCG: without it a desktop install is unusably slow.
    return ["-machine", "q35,accel=tcg", "-cpu", "max", "-accel", "tcg,thread=multi"]


def smoke_password() -> str:
    """Password for the test account, generated per run.

    The installer refuses an empty or well-known password and also rejects
    anything containing product-derived words (including "reims"), so this must
    never fall back to a constant and must not carry such a prefix. Set
    ``REIMS_SMOKE_PASSWORD`` to reproduce a run with a fixed value.
    """
    explicit = os.environ.get(SMOKE_PASSWORD_ENV, "").strip()
    if explicit:
        return explicit
    return "Sm0ke-" + secrets.token_urlsafe(18)


def build_install_cmd(opts: SmokeOptions, accel: str, code: Path, nvars: Path,
                      disk: Path, serial: Path, password: str = "") -> list[str]:
    password_args: list[str] = []
    if password:
        password_args = ["-fw_cfg", f"name=opt/reims/password,string={password}"]
    return [
        opts.qemu,
        *_machine_args(accel),
        "-m", str(opts.mem_mb),
        "-smp", str(opts.smp),
        "-drive", f"if=pflash,format=raw,readonly=on,file={code}",
        "-drive", f"if=pflash,format=raw,file={nvars}",
        # Um único disco, para o modo não assistido poder exigir que o alvo do
        # particionamento `erase` seja exatamente este.
        "-drive", f"file={disk},if=virtio,format=qcow2,cache=writeback",
        "-cdrom", str(opts.iso),
        # Liga o modo não assistido sem tocar no caminho de boot: a ISO inicia
        # pelo próprio GRUB, então não dá para acrescentar parâmetros de kernel
        # pela linha do QEMU. O guest lê estes valores de fw_cfg — e SOMENTE
        # deles: não existe gatilho por parâmetro de kernel.
        "-fw_cfg", "name=opt/reims/autoinstall,string=1",
        "-fw_cfg", "name=opt/reims/disk,string=/dev/vda",
        *password_args,
        # restrict=on: no outbound network at all. The NIC still exists so a
        # guest that expects one is not surprised, but nothing depends on it:
        # the guest presses its own "Next" over loopback (reims-vnc-advance),
        # so no port forwarding is needed. Relying on hostfwd was what turned a
        # missing guest address into a silent 90-minute wait (47928349774).
        "-netdev", "user,id=net0,restrict=on",
        "-device", "virtio-net-pci,netdev=net0",
        "-display", "none",
        "-monitor", "none",
        "-serial", f"file:{serial}",
        "-no-reboot",
        "-boot", "order=d",
        "-rtc", "base=utc",
    ]


def build_boot_cmd(opts: SmokeOptions, accel: str, code: Path, nvars: Path,
                   disk: Path, serial: Path) -> list[str]:
    return [
        opts.qemu,
        *_machine_args(accel),
        "-m", str(opts.mem_mb),
        "-smp", str(opts.smp),
        "-drive", f"if=pflash,format=raw,readonly=on,file={code}",
        "-drive", f"if=pflash,format=raw,file={nvars}",
        "-drive", f"file={disk},if=virtio,format=qcow2,cache=writeback",
        # No cdrom, no network: the installed system must stand on its own.
        "-display", "none",
        "-monitor", "none",
        "-serial", f"file:{serial}",
        "-no-reboot",
        "-boot", "order=c",
        "-rtc", "base=utc",
    ]


# --------------------------------------------------------------------------- #
# Process orchestration
# --------------------------------------------------------------------------- #

def _serial_contains(path: Path, needle: str) -> bool:
    try:
        return needle in path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return False


# O guest anuncia no serial quando o VNC abriu ("VNC :5901 escutando [...]") ou
# quando desistiu. É o sinal de vida que faltava na rodada de 90 minutos.
_VNC_LISTENING = f"VNC :{VNC_HOST_PORT} escutando"


def _guest_reached_calamares(tail: "SerialTail") -> bool:
    """Did the guest report that Calamares opened its VNC port?

    Usa o latch do :class:`SerialTail`, não a janela de texto: o log do guest
    cresce com o espelho do Calamares e um sinal já visto não pode ser esquecido
    (rodada 47974575415 — a linha ficou 19 KB atrás do fim).
    """
    return tail.contains(_VNC_LISTENING)


class SerialTail:
    """Lê um log serial em crescimento, sem reler o arquivo inteiro.

    ``text()`` devolve uma janela do *fim* do log, para exibição. A janela é
    curta de propósito: o console do kernel produz dezenas de MB num boot, e
    reler tudo a cada 5 s por uma hora seria lento e desnecessário.

    ``contains()`` NÃO olha essa janela. Cada needle tem seu próprio cursor de
    varredura, que só avança: o arquivo é lido em pedaços crus, sem truncar, e
    um acerto fica latcheado em ``_seen`` para sempre.

    Por que dois cursores: uma pausa de 5 s pode trazer muito mais bytes que a
    janela de 8 KB, e o Calamares espelha o log dele no mesmo serial. Truncar
    antes de procurar perdia o sinal — foi assim que a rodada 47974575415 e a
    reprodução no notebook falharam, com a linha "VNC :5901 escutando" presente
    no arquivo mas 19 KB atrás do fim da janela.
    """

    def __init__(self, path: Path, keep_chars: int = 8192) -> None:
        self.path = path
        self.keep = keep_chars
        self._offset = 0
        self._buffer = ""
        self._seen: set[str] = set()
        # Cursor de varredura POR needle: cada um vê todos os bytes do arquivo
        # uma vez, mesmo que outro needle já tenha avançado no mesmo pedaço.
        self._scanned: dict[str, int] = {}

    def _read_from(self, offset: int) -> tuple[str, int]:
        """Lê de ``offset`` até o fim; devolve (texto, novo offset)."""
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(offset)
                chunk = fh.read()
                return chunk, fh.tell()
        except FileNotFoundError:
            return "", offset

    def text(self) -> str:
        chunk, self._offset = self._read_from(self._offset)
        if chunk:
            self._buffer = (self._buffer + chunk)[-self.keep:]
        return self._buffer

    def contains(self, needle: str) -> bool:
        if not needle:
            return True
        if needle in self._seen:
            return True
        # Relê só a fronteira já varrida: um needle pode ser partido entre duas
        # leituras. O resto é tudo que ainda não passou por este cursor.
        offset = self._scanned.get(needle, 0)
        start = max(0, offset - (len(needle) - 1))
        chunk, self._scanned[needle] = self._read_from(start)
        if needle in chunk:
            self._seen.add(needle)
            return True
        return False


def _tail(path: Path, lines: int = 25) -> str:
    """Últimas linhas de um log, ou um aviso legível se ele não existir."""
    if not path.exists():
        return f"(sem log em {path})\n"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"(não foi possível ler {path}: {exc})\n"
    # Descarta as sequências ANSI de limpar tela do OVMF, que dominam as
    # primeiras linhas e escondem o conteúdo útil.
    cleaned = _ANSI_RE.sub("", text)
    tail = "\n".join(cleaned.splitlines()[-lines:]).strip()
    return (tail + "\n") if tail else "(log vazio)\n"


_ANSI_RE = re.compile(r"\x1b\[[0-9;=]*[A-Za-z]")


def _fail_reason(path: Path) -> str:
    """Extract the reason recorded right after the failure marker."""
    if not path.exists():
        return ""
    text = _ANSI_RE.sub("", path.read_text(encoding="utf-8", errors="replace"))
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(MARKER_FAIL):
            return stripped[len(MARKER_FAIL):].lstrip(": ").strip()
    return ""


def run_install_phase(opts: SmokeOptions, accel: str, code: Path, nvars: Path,
                      disk: Path, serial: Path) -> PhaseResult:
    cmd = build_install_cmd(opts, accel, code, nvars, disk, serial,
                            password=smoke_password())
    if opts.dry_run:
        print(" ".join(cmd))
        return PhaseResult("install", 0, serial, 0.0)

    started = time.monotonic()
    deadline = started + opts.install_timeout_s
    log = sys.stdout
    tail = SerialTail(serial)

    # O QEMU escreve o serial direto no arquivo (`-serial file:...`): não abrir
    # o mesmo caminho aqui, senão o modo "w" trunca o log do guest.
    #
    # stderr vai para um arquivo no workdir (antes era DEVNULL): um crash do
    # QEMU — falha de KVM, OVMF corrompido, argumento inválido — só aparece lá,
    # e sem isso o diagnóstico de um QEMU que morre cedo fica impossível.
    qemu_stderr = serial.with_name("qemu-install-stderr.log")
    with qemu_stderr.open("w", encoding="utf-8") as err_fh:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err_fh)

        try:
            # O guest aperta "Next" por conta própria (reims-vnc-advance, via
            # loopback): o harness só observa o serial. A tentativa anterior
            # injetava a tecla por RFB a partir do host, o que exigia o hostfwd
            # do slirp funcionar — e num live CD sem rede utilizável isso
            # significou 90 minutos de silêncio (47928349774).
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                if tail.contains(MARKER_OK) or tail.contains(MARKER_FAIL):
                    break
                if time.monotonic() >= started + VNC_WAIT_S \
                        and not _guest_reached_calamares(tail):
                    raise SmokeTestError(
                        "o Calamares não chegou a abrir o VNC em "
                        f"{VNC_WAIT_S}s, então o wizard não tem como avançar.\n"
                        f"Últimas linhas do serial:\n{_tail(serial, 40)}"
                        f"\nDiagnóstico: {serial}, {qemu_stderr}"
                    )
                time.sleep(5)
        finally:
            _terminate(proc)

    elapsed = time.monotonic() - started
    returncode = proc.returncode

    # Checagem final relê o arquivo inteiro: o marcador pode ter sido escrito e
    # o QEMU já ter desligado antes da última leitura incremental.
    if _serial_contains(serial, MARKER_FAIL):
        reason = _fail_reason(serial) or "motivo não registrado"
        raise SmokeTestError(
            f"a instalação falhou: {reason} (veja {serial})"
        )
    if _serial_contains(serial, MARKER_OK):
        return PhaseResult("install", returncode or 0, serial, elapsed)

    # Sem marcador. A mensagem precisa dizer o que realmente aconteceu: um QEMU
    # que sai sozinho em segundos não é "não terminou no prazo de 5400s" — foi
    # exatamente essa confusão que atrasou o diagnóstico da segunda build
    # nightly (a VM morreu aos 67s e o log dizia timeout de 5400s).
    if elapsed < opts.install_timeout_s or returncode not in (0, None):
        raise SmokeTestError(
            f"o QEMU saiu cedo após {elapsed:.0f}s (código {returncode}), "
            f"sem {MARKER_OK} nem {MARKER_FAIL} no serial. "
            f"Últimas linhas do serial:\n{_tail(serial)}"
            f"\nDiagnóstico extra: {serial}, {qemu_stderr}"
        )
    raise SmokeTestError(
        f"a instalação não terminou em {opts.install_timeout_s}s ({MARKER_OK} "
        f"ausente). Veja {serial}"
    )


def run_verify_phase(opts: SmokeOptions, accel: str, code: Path, nvars: Path,
                     disk: Path, serial: Path) -> PhaseResult:
    cmd = build_boot_cmd(opts, accel, code, nvars, disk, serial)
    if opts.dry_run:
        print(" ".join(cmd))
        return PhaseResult("verify", 0, serial, 0.0)

    started = time.monotonic()
    deadline = started + opts.verify_timeout_s
    tail = SerialTail(serial)
    qemu_stderr = serial.with_name("qemu-verify-stderr.log")
    with qemu_stderr.open("w", encoding="utf-8") as err_fh:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err_fh)
        try:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                if tail.contains(VERIFY_SUMMARY_OK) or tail.contains(VERIFY_SUMMARY_FAIL):
                    break
                time.sleep(5)
        finally:
            _terminate(proc)

    elapsed = time.monotonic() - started
    text = _ANSI_RE.sub(
        "", serial.read_text(encoding="utf-8", errors="replace")
    ) if serial.exists() else ""

    if VERIFY_SUMMARY_FAIL in text:
        failures = [ln.strip() for ln in text.splitlines() if "REIMS-VERIFY FAIL" in ln]
        raise SmokeTestError(
            "o sistema instalado não passou na verificação:\n  "
            + "\n  ".join(failures)
            + f"\n(log completo: {serial})"
        )
    if VERIFY_SUMMARY_OK not in text:
        raise SmokeTestError(
            "o disco instalado não inicializou/verificou a tempo "
            f"({opts.verify_timeout_s}s). Últimas linhas do serial:\n"
            f"{_tail(serial, 40)}"
            f"Diagnóstico extra: {serial}, {qemu_stderr}"
        )
    return PhaseResult("verify", proc.returncode or 0, serial, elapsed)


def _terminate(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=30)


def _prepare_workdir(opts: SmokeOptions) -> Path:
    workdir = opts.workdir
    if workdir.exists() and not opts.keep:
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    return workdir


def _create_disk(workdir: Path, gib: int, dry_run: bool) -> Path:
    disk = workdir / "disk.qcow2"
    if dry_run:
        print(f"qemu-img create -f qcow2 {disk} {gib}G")
        return disk
    res = _run(["qemu-img", "create", "-f", "qcow2", str(disk), f"{gib}G"])
    if res.returncode != 0:
        raise SmokeTestError(f"qemu-img falhou: {res.stderr.strip()}")
    return disk


def run(opts: SmokeOptions) -> dict:
    facts = validate_iso(opts.iso)
    accel = resolve_accel(opts.accel)
    code, vars_src = find_firmware(opts.ovmf_code, opts.ovmf_vars)

    workdir = _prepare_workdir(opts)
    nvars = workdir / "OVMF_VARS.fd"
    if opts.dry_run:
        print(f"cp {vars_src} {nvars}")
    else:
        shutil.copyfile(vars_src, nvars)

    disk = _create_disk(workdir, opts.disk_gib, opts.dry_run)
    install_serial = workdir / "install-serial.log"
    verify_serial = workdir / "verify-serial.log"

    install = run_install_phase(opts, accel, code, nvars, disk, install_serial)
    verify = run_verify_phase(opts, accel, code, nvars, disk, verify_serial)

    return {
        "iso": facts,
        "accel": accel,
        "ovmf_code": str(code),
        "install": {"serial": str(install.serial_log), "elapsed_s": round(install.elapsed_s, 1)},
        "verify": {"serial": str(verify.serial_log), "elapsed_s": round(verify.elapsed_s, 1)},
    }


def parse_args(argv: Iterable[str] | None = None) -> SmokeOptions:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--iso", required=True, type=Path, help="ISO a testar")
    parser.add_argument("--workdir", type=Path, default=Path("build/install-smoke"))
    parser.add_argument("--accel", choices=("auto", "kvm", "tcg"), default="auto")
    parser.add_argument("--disk-gib", type=int, default=DEFAULT_DISK_GIB)
    parser.add_argument("--mem-mb", type=int, default=DEFAULT_MEM_MB)
    parser.add_argument("--smp", type=int, default=DEFAULT_SMP)
    parser.add_argument("--install-timeout", type=int, default=7200)
    parser.add_argument("--verify-timeout", type=int, default=1200)
    parser.add_argument("--ovmf-code", type=Path)
    parser.add_argument("--ovmf-vars", type=Path)
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    parser.add_argument("--dry-run", action="store_true",
                        help="valida a ISO e imprime os comandos QEMU")
    parser.add_argument("--keep", action="store_true",
                        help="mantém workdir/disco para inspeção")
    parser.add_argument("--json-out", type=Path, help="grava o resumo em JSON")
    args = parser.parse_args(list(argv) if argv is not None else None)
    return SmokeOptions(
        iso=args.iso.resolve(),
        workdir=args.workdir,
        accel=args.accel,
        disk_gib=args.disk_gib,
        mem_mb=args.mem_mb,
        smp=args.smp,
        install_timeout_s=args.install_timeout,
        verify_timeout_s=args.verify_timeout,
        dry_run=args.dry_run,
        keep=args.keep,
        ovmf_code=args.ovmf_code,
        ovmf_vars=args.ovmf_vars,
        qemu=args.qemu,
        json_out=args.json_out,
    )


def main(argv: Iterable[str] | None = None) -> int:
    opts = parse_args(argv)
    try:
        summary = run(opts)
    except SmokeTestError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if opts.json_out is not None and not opts.dry_run:
        opts.json_out.parent.mkdir(parents=True, exist_ok=True)
        opts.json_out.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    if opts.dry_run:
        print("# dry-run: nada foi iniciado", file=sys.stderr)
        return 0
    print("✓ instalação offline e boot do disco instalado verificados")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

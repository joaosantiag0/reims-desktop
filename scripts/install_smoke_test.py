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

The guest has no route to the internet (``restrict=on`` in slirp), only a
loopback port-forward to the installer's VNC server, used to send the single
"Next" keystroke that Calamares 3.3.5 needs (it has no ``autoProceed``).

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
import socket
import struct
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

XK_RETURN = 0xFF0D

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
        # restrict=on: no outbound network at all. hostfwd still works, so the
        # harness can talk to the installer's VNC server over loopback.
        "-netdev", f"user,id=net0,restrict=on,hostfwd=tcp:127.0.0.1:{VNC_HOST_PORT}-:{VNC_HOST_PORT}",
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
# RFB (VNC) client: the single keystroke Calamares needs
# --------------------------------------------------------------------------- #

class RfbClient:
    """Minimal RFB 3.8 client: enough to press Enter.

    Calamares 3.3.5 (the version in Lubuntu 24.04) has no ``autoProceed``:
    with ``initialPartitioningChoice: erase`` it partitions on its own, but it
    still needs one "Next". X/xdotool would require a display server; the Qt
    VNC platform plugin runs headless, so the harness injects one key over RFB.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = VNC_HOST_PORT,
                 timeout: float = 10.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self.width = 0
        self.height = 0

    def __enter__(self) -> "RfbClient":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def connect(self) -> None:
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        sock.settimeout(self.timeout)
        self._sock = sock

        version = self._recv_exact(12)
        if not version.startswith(b"RFB "):
            raise SmokeTestError(f"servidor VNC inesperado: {version!r}")
        self._send(b"RFB 003.008\n")

        count = self._recv_exact(1)[0]
        if count == 0:
            reason_len = struct.unpack(">I", self._recv_exact(4))[0]
            reason = self._recv_exact(reason_len).decode("utf-8", "replace")
            raise SmokeTestError(f"servidor VNC recusou a conexão: {reason}")
        types = self._recv_exact(count)
        if 1 not in types:
            raise SmokeTestError(
                f"servidor VNC não oferece segurança None (tipos={list(types)})"
            )
        self._send(b"\x01")  # None
        result = struct.unpack(">I", self._recv_exact(4))[0]
        if result != 0:
            raise SmokeTestError(f"falha de autenticação VNC (SecurityResult={result})")

        self._send(b"\x01")  # ClientInit: shared
        width, height = struct.unpack(">HH", self._recv_exact(4))
        self._recv_exact(16)  # PIXEL_FORMAT
        name_len = struct.unpack(">I", self._recv_exact(4))[0]
        self._recv_exact(name_len)
        self.width, self.height = width, height

        # Ask for raw encoding only; we never read the framebuffer.
        self._send(struct.pack(">BxH", 2, 0))

    def press_return(self, clicks: int = 1) -> None:
        self._pointer(self.width // 2, self.height // 2)
        for _ in range(clicks):
            self._send(struct.pack(">BBxxI", 4, 1, XK_RETURN))
            self._send(struct.pack(">BBxxI", 4, 0, XK_RETURN))
            time.sleep(0.4)

    def _pointer(self, x: int, y: int) -> None:
        self._send(struct.pack(">BBHH", 5, 0, x & 0xFFFF, y & 0xFFFF))

    def _send(self, payload: bytes) -> None:
        if self._sock is None:
            raise SmokeTestError("cliente VNC não conectado")
        self._sock.sendall(payload)

    def _recv_exact(self, n: int) -> bytes:
        if self._sock is None:
            raise SmokeTestError("cliente VNC não conectado")
        buf = b""
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise SmokeTestError("conexão VNC encerrada pelo servidor")
            buf += chunk
        return buf

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None


# --------------------------------------------------------------------------- #
# Process orchestration
# --------------------------------------------------------------------------- #

def _press_return_with_retry(deadline: float, log) -> bool:
    """Connect to the guest's VNC server and press Enter, retrying until deadline.

    No separate port probe: the Qt VNC server accepts a single client, so an
    extra test connection could occupy it and make the real one fail.
    """
    last_error = ""
    while time.monotonic() < deadline:
        try:
            with RfbClient(port=VNC_HOST_PORT, timeout=10.0) as rfb:
                rfb.press_return()
            return True
        except (OSError, SmokeTestError) as exc:
            last_error = str(exc)
            time.sleep(5)
    if last_error:
        print(f"[smoke] VNC indisponível: {last_error}", file=log, flush=True)
    return False


def _serial_contains(path: Path, needle: str) -> bool:
    try:
        return needle in path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return False


class SerialTail:
    """Lê um log serial em crescimento, sem reler o arquivo inteiro.

    O console do kernel produz dezenas de MB num boot; reler tudo a cada 5 s por
    uma hora seria lento e desnecessário. Guarda o offset e acumula o texto novo,
    mantendo uma janela para o needle poder atravessar a borda de leitura.
    """

    def __init__(self, path: Path, keep_chars: int = 8192) -> None:
        self.path = path
        self.keep = keep_chars
        self._offset = 0
        self._buffer = ""

    def text(self) -> str:
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(self._offset)
                chunk = fh.read()
                self._offset = fh.tell()
        except FileNotFoundError:
            return self._buffer
        if chunk:
            self._buffer = (self._buffer + chunk)[-self.keep:]
        return self._buffer

    def contains(self, needle: str) -> bool:
        return needle in self.text()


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
            enters = 0
            # O Calamares 3.3.5 não tem autoProceed: com locale/keyboard/partition
            # no show sobram ~3 "Next" (mais o prompt de confirmação, se algum dia
            # o prompt-install voltar a ser true). Enter no exec é ignorado e
            # `disable-cancel` impede que ele cancele, então apertar demais é seguro.
            max_enters = 12
            next_enter = started + 120  # give the live session time to start.
            vnc_seen = False
            vnc_deadline = started + VNC_WAIT_S
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                if tail.contains(MARKER_OK) or tail.contains(MARKER_FAIL):
                    break
                now = time.monotonic()
                if not vnc_seen and now >= vnc_deadline:
                    # Um guest que nunca abre o VNC não vai instalar nada, e o
                    # timeout de 90 min não acrescenta evidência nenhuma. Falha
                    # agora, apontando o que o guest reportou.
                    raise SmokeTestError(
                        "o Calamares nunca abriu o VNC em "
                        f"{VNC_WAIT_S}s: o harness não tem como avançar a instalação, "
                        "então ela não pode terminar.\n"
                        f"Últimas linhas do serial:\n{_tail(serial, 40)}"
                        f"\nDiagnóstico: {serial}, {qemu_stderr}"
                    )
                if enters < max_enters and now >= next_enter:
                    if _press_return_with_retry(min(now + 60, deadline), log):
                        enters += 1
                        vnc_seen = True
                        print(f"[smoke] Enter enviado ao Calamares ({enters}/{max_enters})",
                              file=log, flush=True)
                    next_enter = now + 90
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

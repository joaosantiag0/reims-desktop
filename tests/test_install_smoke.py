"""Tests for scripts/install_smoke_test.py (install verification harness).

These tests never start a VM: they cover the parts that decide whether an ISO
is publishable (size/checksum/boot record), accelerator and firmware
discovery, the exact QEMU command lines, and the serial markers the harness
waits for. The parts that need KVM/QEMU are exercised by CI itself.

Keeping them hardware-free is deliberate: the repository must stay testable on
a developer's macOS laptop (no /dev/kvm) and on headless CI.
"""
from __future__ import annotations

import io
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import install_smoke_test as smoke  # noqa: E402


class TestIsoValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _fake_iso(self, size: int = smoke.MIN_ISO_BYTES + 1024) -> Path:
        iso = self.dir / "reims.iso"
        with iso.open("wb") as fh:
            # Sparse: os testes não podem escrever 1 GiB de verdade.
            fh.truncate(size)
        return iso

    @staticmethod
    def _xorriso(stdout: str = "El Torito catalog"):
        return mock.Mock(returncode=0, stdout=stdout, stderr="")

    def _fake_digest(self, iso: Path) -> str:
        """Hash barato: os testes não precisam ler 1 GiB por caso."""
        return "a" * 64

    def test_missing_iso_is_an_error(self):
        with self.assertRaises(smoke.SmokeTestError):
            smoke.validate_iso(self.dir / "nope.iso")

    def test_truncated_iso_is_rejected(self):
        """A build that dies mid-remaster must never reach the site."""
        iso = self._fake_iso(size=64 * 1024 * 1024)
        with mock.patch("shutil.which", return_value="/usr/bin/xorriso"), \
             mock.patch.object(smoke, "_run", return_value=self._xorriso()), \
             mock.patch.object(smoke, "_sha256", return_value=self._fake_digest(iso)):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.validate_iso(iso)
        self.assertIn("pequena demais", str(ctx.exception))

    def test_checksum_mismatch_is_rejected(self):
        iso = self._fake_iso()
        iso.with_name(iso.name + ".sha256").write_text("0" * 64 + "  reims.iso\n")
        with mock.patch("shutil.which", return_value="/usr/bin/xorriso"), \
             mock.patch.object(smoke, "_run", return_value=self._xorriso()), \
             mock.patch.object(smoke, "_sha256", return_value=self._fake_digest(iso)):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.validate_iso(iso)
        self.assertIn("SHA256", str(ctx.exception))

    def test_valid_iso_with_sidecar_and_efi_record(self):
        iso = self._fake_iso()
        digest = self._fake_digest(iso)
        iso.with_name(iso.name + ".sha256").write_text(f"{digest}  reims.iso\n")
        report = "El Torito catalog\n El Torito boot img: 1 (efi.img)"
        with mock.patch("shutil.which", return_value="/usr/bin/xorriso"), \
             mock.patch.object(smoke, "_run", return_value=self._xorriso(report)), \
             mock.patch.object(smoke, "_sha256", return_value=digest):
            facts = smoke.validate_iso(iso)
        self.assertTrue(facts["sha256_matches_sidecar"])
        self.assertTrue(facts["el_torito"])
        self.assertTrue(facts["has_efi_image"])

    def test_iso_without_boot_record_is_rejected(self):
        iso = self._fake_iso()
        with mock.patch("shutil.which", return_value="/usr/bin/xorriso"), \
             mock.patch.object(smoke, "_run",
                               return_value=self._xorriso("Volume id: REIMS_OS")), \
             mock.patch.object(smoke, "_sha256", return_value=self._fake_digest(iso)):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.validate_iso(iso)
        self.assertIn("El Torito", str(ctx.exception))

    def test_no_iso_tool_available_is_an_error(self):
        iso = self._fake_iso()
        with mock.patch("shutil.which", return_value=None), \
             mock.patch.object(smoke, "_sha256", return_value=self._fake_digest(iso)):
            with self.assertRaises(smoke.SmokeTestError):
                smoke.validate_iso(iso)

    def test_bad_sidecar_contents_is_rejected(self):
        iso = self._fake_iso()
        iso.with_name(iso.name + ".sha256").write_text("nao-e-um-hash\n")
        with mock.patch("shutil.which", return_value="/usr/bin/xorriso"), \
             mock.patch.object(smoke, "_run", return_value=self._xorriso()), \
             mock.patch.object(smoke, "_sha256", return_value=self._fake_digest(iso)):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.validate_iso(iso)
        self.assertIn("SHA256 válido", str(ctx.exception))


class TestAccelerator(unittest.TestCase):
    def test_kvm_requested_without_kvm_fails_loudly(self):
        """Silently falling back to TCG would make the job time out."""
        with mock.patch.object(smoke, "kvm_available", return_value=False):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.resolve_accel("kvm")
        self.assertIn("/dev/kvm", str(ctx.exception))

    def test_auto_picks_kvm_when_present(self):
        with mock.patch.object(smoke, "kvm_available", return_value=True):
            self.assertEqual(smoke.resolve_accel("auto"), "kvm")

    def test_auto_falls_back_to_tcg(self):
        with mock.patch.object(smoke, "kvm_available", return_value=False):
            self.assertEqual(smoke.resolve_accel("auto"), "tcg")


class TestFirmwareDiscovery(unittest.TestCase):
    """Discovery do OVMF, incluindo o caminho que só usa os candidatos do sistema.

    O CI chama ``find_firmware(None, None)``: sem ``--ovmf-code`` e sem
    ``--ovmf-vars``. A primeira nightly falhou em 2 s justamente aí com
    UnboundLocalError, porque o caminho das vars era encontrado mas guardado
    numa variável que nunca chegava à checagem final.
    """

    def test_missing_ovmf_is_reported_with_a_fix(self):
        with mock.patch("pathlib.Path.is_file", return_value=False):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.find_firmware(None, None)
        self.assertIn("ovmf", str(ctx.exception).lower())

    def test_explicit_firmware_wins(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        code = Path(tmp.name) / "CODE.fd"
        vars_ = Path(tmp.name) / "VARS.fd"
        for p in (code, vars_):
            p.write_bytes(b"x")
        self.assertEqual(smoke.find_firmware(code, vars_), (code, vars_))

    def test_discovered_vars_are_returned_when_none_is_passed(self):
        """Regressão: explicit_vars=None + candidato válido deve funcionar.

        Antes: UnboundLocalError em `vnas` (o nome só era atribuído no branch
        do explicit_vars), então a build nightly morria sem sequer iniciar a VM.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        code = root / "OVMF_CODE.fd"
        vars_ = root / "OVMF_VARS.fd"
        code.write_bytes(b"code")
        vars_.write_bytes(b"vars")

        with mock.patch.object(smoke, "OVMF_CODE_CANDIDATES", (str(code),)), \
             mock.patch.object(smoke, "OVMF_VARS_CANDIDATES", (str(vars_),)):
            found_code, found_vars = smoke.find_firmware(None, None)

        self.assertEqual(found_code, code)
        self.assertEqual(found_vars, vars_)

    def test_discovered_vars_use_the_first_existing_candidate(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        code = root / "OVMF_CODE.fd"
        missing = root / "absent.fd"
        vars_ = root / "present.fd"
        code.write_bytes(b"code")
        vars_.write_bytes(b"vars")

        with mock.patch.object(smoke, "OVMF_CODE_CANDIDATES", (str(code),)), \
             mock.patch.object(smoke, "OVMF_VARS_CANDIDATES", (str(missing), str(vars_))):
            _, found_vars = smoke.find_firmware(None, None)

        self.assertEqual(found_vars, vars_)

    def test_no_vars_candidate_raises_smoke_test_error(self):
        """Sem nenhum VARS o erro continua sendo SmokeTestError, não UnboundLocal."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        code = root / "OVMF_CODE.fd"
        code.write_bytes(b"code")

        with mock.patch.object(smoke, "OVMF_CODE_CANDIDATES", (str(code),)), \
             mock.patch.object(smoke, "OVMF_VARS_CANDIDATES", (str(root / "nope.fd"),)):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.find_firmware(None, None)

        self.assertIn("OVMF_VARS", str(ctx.exception))

    def test_explicit_code_with_discovered_vars(self):
        """--ovmf-code sem --ovmf-vars: o code é explícito, as vars são achadas."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        code = root / "CODE.fd"
        vars_ = root / "VARS.fd"
        code.write_bytes(b"code")
        vars_.write_bytes(b"vars")

        with mock.patch.object(smoke, "OVMF_VARS_CANDIDATES", (str(vars_),)):
            self.assertEqual(smoke.find_firmware(code, None), (code, vars_))


class _Opts:
    def __init__(self, **kw):
        self.iso = Path("/tmp/reims.iso")
        self.workdir = Path("/tmp/w")
        self.accel = "kvm"
        self.disk_gib = 24
        self.mem_mb = 4096
        self.smp = 4
        self.install_timeout_s = 60
        self.verify_timeout_s = 60
        self.dry_run = True
        self.keep = False
        self.ovmf_code = None
        self.ovmf_vars = None
        self.qemu = "qemu-system-x86_64"
        self.extra_notes = []
        for k, v in kw.items():
            setattr(self, k, v)


class TestQemuCommandLines(unittest.TestCase):
    code = Path("/usr/share/OVMF/OVMF_CODE_4M.fd")
    nvars = Path("/tmp/VARS.fd")

    def _install(self) -> list[str]:
        opts = smoke.SmokeOptions(iso=Path("/iso.iso"), workdir=Path("/w"))
        return smoke.build_install_cmd(opts, "kvm", self.code, self.nvars,
                                       Path("/w/disk.qcow2"), Path("/w/s.log"))

    def _boot(self) -> list[str]:
        opts = smoke.SmokeOptions(iso=Path("/iso.iso"), workdir=Path("/w"))
        return smoke.build_boot_cmd(opts, "kvm", self.code, self.nvars,
                                    Path("/w/disk.qcow2"), Path("/w/s.log"))

    def test_install_sends_the_generated_password_by_fw_cfg(self):
        """Sem senha o guest recusa instalar (não há default)."""
        opts = smoke.SmokeOptions(iso=Path("/iso.iso"), workdir=Path("/w"))
        cmd = smoke.build_install_cmd(opts, "kvm", self.code, self.nvars,
                                      Path("/w/disk.qcow2"), Path("/w/s.log"),
                                      password="Sm0ke-abcdefghijk")
        cfg = " ".join(cmd)
        self.assertIn("name=opt/reims/password,string=Sm0ke-abcdefghijk", cfg)

    def test_no_password_flag_when_none_is_given(self):
        cmd = self._install()
        self.assertNotIn("opt/reims/password", " ".join(cmd))

    def test_generated_password_is_unique_and_not_product_prefixed(self):
        import os as _os
        a = smoke.smoke_password()
        b = smoke.smoke_password()
        self.assertNotEqual(a, b)
        self.assertGreaterEqual(len(a), 8)
        # O guarda do guest recusa qualquer senha contendo "reims".
        self.assertNotIn("reims", a.lower())

    def test_password_can_be_pinned_for_reproduction(self):
        import os as _os
        from unittest import mock as _mock
        with _mock.patch.dict(_os.environ, {smoke.SMOKE_PASSWORD_ENV: "pinned-Secret-1"}):
            self.assertEqual(smoke.smoke_password(), "pinned-Secret-1")

    def test_install_turns_on_the_unattended_mode_via_fw_cfg(self):
        """A ISO inicia pelo GRUB: não há como passar parâmetro de kernel."""
        cmd = self._install()
        cfg = " ".join(cmd)
        self.assertIn("name=opt/reims/autoinstall,string=1", cfg)
        self.assertIn("name=opt/reims/disk,string=/dev/vda", cfg)

    def test_boot_phase_does_not_enable_the_unattended_mode(self):
        # O disco instalado não pode reinstalar; só o live CD recebe o fw_cfg.
        self.assertNotIn("opt/reims/autoinstall", " ".join(self._boot()))

    def test_install_boots_the_iso_with_an_empty_disk(self):
        cmd = self._install()
        self.assertIn("-cdrom", cmd)
        self.assertEqual(cmd[cmd.index("-cdrom") + 1], "/iso.iso")
        disk = next(a for a in cmd if "disk.qcow2" in a)
        self.assertIn("if=virtio", disk)
        self.assertEqual(cmd[cmd.index("-boot") + 1], "order=d")

    def test_install_has_no_outbound_network(self):
        """The scenario that broke the installer was a machine with no network."""
        cmd = self._install()
        netdev = next(a for a in cmd if a.startswith("user,"))
        self.assertIn("restrict=on", netdev)
        self.assertNotIn("net=user,id=net0", " ".join(cmd))

    def test_install_does_not_depend_on_port_forwarding(self):
        """O guest aperta o próprio "Next"; nada precisa entrar por hostfwd."""
        cmd = self._install()
        netdev = next(a for a in cmd if a.startswith("user,"))
        self.assertNotIn("hostfwd", netdev)

    def test_boot_phase_does_not_contain_the_iso(self):
        """Booting the installed disk must not fall back to the live media."""
        cmd = self._boot()
        self.assertNotIn("-cdrom", cmd)
        self.assertNotIn("/iso.iso", cmd)
        self.assertEqual(cmd[cmd.index("-boot") + 1], "order=c")
        self.assertNotIn("-netdev", cmd)

    def test_both_phases_disable_display_and_reboot(self):
        for cmd in (self._install(), self._boot()):
            self.assertEqual(cmd[cmd.index("-display") + 1], "none")
            self.assertIn("-no-reboot", cmd)

    def test_uefi_firmware_is_wired_as_pflash(self):
        for cmd in (self._install(), self._boot()):
            pflash = [a for a in cmd if "if=pflash" in a]
            self.assertEqual(len(pflash), 2)
            self.assertTrue(any("readonly=on" in p for p in pflash))

    def test_tcg_uses_multithreaded_emulation(self):
        opts = smoke.SmokeOptions(iso=Path("/iso.iso"), workdir=Path("/w"))
        cmd = smoke.build_install_cmd(opts, "tcg", self.code, self.nvars,
                                      Path("/w/d.qcow2"), Path("/w/s.log"))
        self.assertIn("tcg,thread=multi", cmd)
        self.assertNotIn("accel=kvm", " ".join(cmd))

    def test_serial_output_is_captured_to_a_file(self):
        for cmd in (self._install(), self._boot()):
            self.assertTrue(any(a.startswith("file:") for a in cmd))


class TestSerialMarkers(unittest.TestCase):
    def test_detects_install_success_and_failure(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "serial.log"
        log.write_text("boot...\nREIMS-AUTOINSTALL-OK\n", encoding="utf-8")
        self.assertTrue(smoke._serial_contains(log, smoke.MARKER_OK))
        self.assertFalse(smoke._serial_contains(log, smoke.MARKER_FAIL))

        log.write_text("REIMS-AUTOINSTALL-FAIL: Calamares retornou 1\n", encoding="utf-8")
        self.assertTrue(smoke._serial_contains(log, smoke.MARKER_FAIL))

    def test_missing_log_is_not_success(self):
        self.assertFalse(smoke._serial_contains(Path("/nonexistent/serial.log"),
                                                smoke.MARKER_OK))


class TestFailureReasonExtraction(unittest.TestCase):
    """O motivo do die() precisa chegar à mensagem de erro.

    Antes, o harness só dizia "REIMS-AUTOINSTALL-FAIL"; o motivo (qual guard
    disparou) ficava no VGA e se perdia no poweroff.
    """

    def _write(self, content: str) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = Path(tmp.name) / "serial.log"
        p.write_text(content, encoding="utf-8")
        return p

    def test_extracts_the_reason_after_the_marker(self):
        log = self._write(
            "[reims-autoinstall] instalando...\n"
            "REIMS-AUTOINSTALL-FAIL: esperado exatamente 1 disco, encontrado(s) 2\n"
        )
        self.assertIn("exatamente 1 disco", smoke._fail_reason(log))

    def test_returns_empty_without_a_failure_marker(self):
        self.assertEqual(smoke._fail_reason(self._write("nada aqui\n")), "")

    def test_ignores_ansi_escape_sequences(self):
        log = self._write("\x1b[2J\x1b[01;01HREIMS-AUTOINSTALL-FAIL: senha recusada\n")
        self.assertEqual(smoke._fail_reason(log), "senha recusada")

    def test_missing_file_is_empty_not_an_exception(self):
        self.assertEqual(smoke._fail_reason(Path("/nonexistent/x.log")), "")


class TestSerialTailRendering(unittest.TestCase):
    def test_tail_strips_ansi_and_keeps_the_end(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "serial.log"
        log.write_text("\x1b[2J\x1b[01;01HBdsDxe: loading\n" + "linha\n" * 40,
                       encoding="utf-8")
        rendered = smoke._tail(log, lines=5)
        self.assertNotIn("\x1b", rendered)
        self.assertIn("linha", rendered)

    def test_missing_log_renders_a_readable_notice(self):
        self.assertIn("sem log", smoke._tail(Path("/nonexistent/s.log")))


class TestEarlyQemuExitMessage(unittest.TestCase):
    """Regressão da segunda build nightly.

    O QEMU saiu sozinho aos ~67s, mas o harness relatava "não terminou em
    5400s", o que apontou o diagnóstico para o lado errado. A mensagem agora
    precisa dizer que o QEMU saiu cedo, com o código e o serial.
    """

    def _run_with_fake_qemu(self, *, exit_code: int, serial_text: str,
                            timeout_s: int = 5400) -> str:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        serial = root / "install-serial.log"
        serial.write_text(serial_text, encoding="utf-8")

        class FakePopen:
            returncode = exit_code

            def __init__(self, *a, **kw):
                # Simula o QEMU morrendo imediatamente.
                pass

            def poll(self):
                return self.returncode

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return self.returncode

            def kill(self):
                pass

        opts = smoke.SmokeOptions(iso=root / "x.iso", workdir=root,
                                  install_timeout_s=timeout_s)
        with mock.patch.object(smoke.subprocess, "Popen", FakePopen), \
             mock.patch.object(smoke.time, "sleep", lambda *_: None):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.run_install_phase(opts, "kvm", root / "c", root / "v",
                                        root / "d.qcow2", serial)
        return str(ctx.exception)

    def test_early_exit_says_so_instead_of_reporting_the_timeout(self):
        msg = self._run_with_fake_qemu(
            exit_code=1,
            serial_text="BdsDxe: starting Boot0001\n",
        )
        self.assertIn("saiu cedo", msg)
        self.assertIn("código 1", msg)
        # O texto enganoso de timeout não pode aparecer.
        self.assertNotIn("não terminou em 5400s", msg)

    def test_early_exit_includes_the_serial_tail(self):
        msg = self._run_with_fake_qemu(
            exit_code=0,
            serial_text="BdsDxe: starting Boot0001\npanic - not syncing\n",
        )
        self.assertIn("panic - not syncing", msg)

    def test_early_exit_mentions_the_qemu_stderr_file(self):
        msg = self._run_with_fake_qemu(exit_code=1, serial_text="x\n")
        self.assertIn("qemu-install-stderr.log", msg)

    def test_failure_marker_wins_and_carries_the_reason(self):
        msg = self._run_with_fake_qemu(
            exit_code=0,
            serial_text="REIMS-AUTOINSTALL-FAIL: senha padrão recusada\n",
        )
        self.assertIn("senha padrão recusada", msg)


class TestQemuStderrIsCaptured(unittest.TestCase):
    """O stderr do QEMU ia para DEVNULL; um crash ficava indiagnosticável."""

    def test_run_install_phase_opens_a_stderr_file_in_the_workdir(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        serial = root / "install-serial.log"
        opened: list[str] = []

        class FakePopen:
            returncode = 1

            def __init__(self, cmd, stdout=None, stderr=None):
                # stderr precisa ser um arquivo aberto, não DEVNULL/STDOUT.
                opened.append(getattr(stderr, "name", str(stderr)))

            def poll(self):
                return 1

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return 1

            def kill(self):
                pass

        opts = smoke.SmokeOptions(iso=root / "x.iso", workdir=root, install_timeout_s=10)
        with mock.patch.object(smoke.subprocess, "Popen", FakePopen), \
             mock.patch.object(smoke.time, "sleep", lambda *_: None):
            with self.assertRaises(smoke.SmokeTestError):
                smoke.run_install_phase(opts, "kvm", root / "c", root / "v",
                                        root / "d.qcow2", serial)

        self.assertEqual(len(opened), 1)
        self.assertIn("qemu-install-stderr.log", str(opened[0]))
        self.assertNotIn("DEVNULL", str(opened[0]))


class TestGuestAdvancesTheInstaller(unittest.TestCase):
    """Quem aperta "Next" é o guest, por loopback.

    O harness injetava a tecla por RFB a partir do host, o que exigia o hostfwd
    do slirp entregar o pacote no endereço do guest. Num live CD cujo
    NetworkManager não sobe com IP utilizável isso vira espera silenciosa — 90
    minutos na build 47928349774, sem nenhuma pista no serial.
    """

    def test_install_phase_does_not_forward_ports(self):
        cmd = TestQemuCommandLines._install(TestQemuCommandLines)
        netdev = next(a for a in cmd if a.startswith("user,"))
        self.assertNotIn("hostfwd", netdev,
                         "a instalação não pode depender do encaminhamento de porta")

    def test_install_phase_does_not_drive_vnc_from_the_host(self):
        for name in ("RfbClient", "_press_return_with_retry", "XK_RETURN"):
            self.assertFalse(hasattr(smoke, name),
                             f"{name} sobrou: o host não deve falar RFB")

    def _tail_with(self, content: str) -> "smoke.SerialTail":
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "serial.log"
        log.write_text(content, encoding="utf-8")
        return smoke.SerialTail(log)

    def test_guest_announces_the_open_port_on_the_serial(self):
        tail = self._tail_with(
            "[reims-autoinstall] VNC :5901 escutando [LISTEN 0 1 0.0.0.0:5901]; "
            "processos calamares: 1\n"
        )
        self.assertTrue(smoke._guest_reached_calamares(tail))

    def test_silence_is_not_taken_as_success(self):
        self.assertFalse(smoke._guest_reached_calamares(self._tail_with(
            "[reims-autoinstall] VNC :5901 NÃO escutando; processos calamares: 0\n"
        )))
        self.assertFalse(smoke._guest_reached_calamares(self._tail_with("")))

    def test_the_signal_survives_the_log_growing_past_the_window(self):
        """Regressão da build 47974575415: o VNC abriu e o fail-fast disparou.

        O espelho do log do Calamares fez o serial crescer ~19 KB depois do
        anúncio, que saiu da janela de 8 KB do SerialTail. Um sinal que já
        apareceu não pode ser esquecido.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "serial.log"
        log.write_text("[reims-autoinstall] VNC :5901 escutando [LISTEN]; x\n",
                       encoding="utf-8")
        tail = smoke.SerialTail(log)
        self.assertTrue(smoke._guest_reached_calamares(tail))

        with log.open("a", encoding="utf-8") as fh:
            fh.write("[calamares] linha de log\n" * 2000)
        # A janela não contém mais a linha, mas o latch sim.
        self.assertNotIn("escutando", tail.text())
        self.assertTrue(smoke._guest_reached_calamares(tail))

    def test_the_signal_is_found_when_the_very_first_read_already_overflows(self):
        """Regressão da rodada 48132018457 (notebook, 2026-12-08).

        O #39 latcheava o sinal que *tinha sido visto* e depois saía da janela.
        Faltava o outro caso: o anúncio nasce 19 KB atrás do fim do arquivo, e
        a PRIMEIRA leitura do harness já traz tudo junto. ``text()`` truncava
        para 8 KB antes de ``contains()`` procurar, então o needle nunca era
        visto e nada ia para o latch — o processo morria com a linha no log.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "serial.log"
        log.write_text(
            "[reims-autoinstall] VNC :5901 escutando [LISTEN]; processos calamares: 1\n"
            + "[calamares] linha de log\n" * 1500,   # ~19 KB depois do anúncio
            encoding="utf-8",
        )
        self.assertGreater(log.stat().st_size, 16384)

        tail = smoke.SerialTail(log)
        # Uma única consulta, sem leituras incrementais antes.
        self.assertTrue(smoke._guest_reached_calamares(tail))
        # E a janela de exibição continua sem a linha: prova que o acerto veio
        # da varredura do arquivo, não de o texto ter sobrevivido ao truncamento.
        self.assertNotIn("escutando", tail.text())

    def test_a_needle_split_across_two_reads_is_still_found(self):
        """A varredura tem de reler a fronteira, senão perde o sinal partido."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = Path(tmp.name) / "serial.log"
        log.write_text("[reims-autoinstall] VNC :5901 esc", encoding="utf-8")

        tail = smoke.SerialTail(log)
        self.assertFalse(smoke._guest_reached_calamares(tail))

        with log.open("a", encoding="utf-8") as fh:
            fh.write("utando [LISTEN]\n")
        self.assertTrue(smoke._guest_reached_calamares(tail))

    def test_a_guest_that_never_opens_vnc_fails_before_the_install_timeout(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        serial = root / "install-serial.log"
        serial.write_text("[reims-autoinstall] iniciando Calamares\n", encoding="utf-8")

        class AlivePopen:
            returncode = None

            def __init__(self, *a, **kw):
                pass

            def poll(self):
                return None

            def terminate(self):
                pass

            def wait(self, timeout=None):
                return 0

            def kill(self):
                pass

        opts = smoke.SmokeOptions(iso=root / "x.iso", workdir=root,
                                  install_timeout_s=5400)
        with mock.patch.object(smoke.subprocess, "Popen", AlivePopen), \
             mock.patch.object(smoke, "VNC_WAIT_S", 30), \
             mock.patch.object(smoke.time, "monotonic",
                               side_effect=[0, 10, 40, 200]), \
             mock.patch.object(smoke.time, "sleep", lambda *_: None):
            with self.assertRaises(smoke.SmokeTestError) as ctx:
                smoke.run_install_phase(opts, "kvm", root / "c", root / "v",
                                        root / "d.qcow2", serial)

        msg = str(ctx.exception)
        self.assertIn("não chegou a abrir o VNC", msg)
        self.assertNotIn("não terminou em 5400s", msg)
        self.assertIn("iniciando Calamares", msg)

    def test_the_vnc_window_is_far_below_the_install_timeout(self):
        self.assertLess(
            smoke.VNC_WAIT_S,
            smoke.SmokeOptions(iso=Path("x"), workdir=Path(".")).install_timeout_s,
        )


    def test_json_out_is_written_on_success(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "nested" / "summary.json"
        iso = Path(tmp.name) / "reims.iso"
        iso.write_bytes(b"x")

        facts = {"path": str(iso), "size": 1, "sha256": "x" * 64,
                 "sha256_matches_sidecar": False, "el_torito": True, "has_efi_image": True}
        fake_summary = {"iso": facts, "accel": "kvm", "install": {}, "verify": {}}

        with mock.patch.object(smoke, "run", return_value=fake_summary), \
             redirect_stdout(io.StringIO()):
            rc = smoke.main(["--iso", str(iso), "--json-out", str(out)])

        self.assertEqual(rc, 0)
        self.assertTrue(out.is_file())
        self.assertIn("accel", out.read_text(encoding="utf-8"))

    def test_dry_run_mode_is_exposed_on_options(self):
        opts = smoke.parse_args(["--iso", "x.iso", "--dry-run", "--json-out", "s.json"])
        self.assertTrue(opts.dry_run)
        self.assertEqual(opts.json_out, Path("s.json"))


class TestDryRun(unittest.TestCase):
    def test_dry_run_prints_both_phases_and_starts_nothing(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        iso = root / "reims.iso"
        with iso.open("wb") as fh:
            fh.truncate(smoke.MIN_ISO_BYTES + 1024)

        facts = {"path": str(iso), "size": iso.stat().st_size, "sha256": "x" * 64,
                 "sha256_matches_sidecar": False, "el_torito": True, "has_efi_image": True}
        code = root / "CODE.fd"
        vars_ = root / "VARS.fd"
        code.write_bytes(b"c")
        vars_.write_bytes(b"v")

        out = io.StringIO()
        with mock.patch.object(smoke, "validate_iso", return_value=facts), \
             mock.patch.object(smoke, "find_firmware", return_value=(code, vars_)), \
             mock.patch.object(smoke, "kvm_available", return_value=True), \
             mock.patch.object(smoke.subprocess, "Popen") as popen, \
             redirect_stdout(out):
            rc = smoke.main(["--iso", str(iso), "--workdir", str(root / "w"), "--dry-run"])

        self.assertEqual(rc, 0)
        popen.assert_not_called()
        printed = out.getvalue()
        self.assertIn("-cdrom", printed)
        self.assertIn("order=d", printed)
        self.assertIn("order=c", printed)


if __name__ == "__main__":
    unittest.main()

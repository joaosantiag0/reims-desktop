"""Tests for the unattended install mode injected into the ISO.

The smoke test can only install without a human because of these files, and
they run inside a live ISO where debugging is expensive. Anything that is
purely structural (kernel parameter gating, the Calamares settings contract,
shell syntax) is verified here so a typo fails in CI instead of on a VM.
"""
from __future__ import annotations

import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
AI_DIR = REPO_ROOT / "iso-builder" / "live" / "autoinstall"
SCRIPT = AI_DIR / "reims-autoinstall.sh"


def _read(name: str) -> str:
    return (AI_DIR / name).read_text(encoding="utf-8")


class TestAutoinstallFiles(unittest.TestCase):
    def test_all_required_files_exist(self):
        for name in (
            "reims-autoinstall.sh",
            "reims-autoinstall.service",
            "reims-install-verify",
            "reims-install-verify.service",
            "settings-auto.conf",
            "partition-auto.conf",
        ):
            self.assertTrue((AI_DIR / name).is_file(), f"{name} ausente")

    def test_scripts_are_valid_bash(self):
        for name in ("reims-autoinstall.sh", "reims-install-verify"):
            res = subprocess.run(["bash", "-n", str(AI_DIR / name)],
                                 capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"{name}: {res.stderr}")

    def test_scripts_use_strict_mode(self):
        for name in ("reims-autoinstall.sh", "reims-install-verify"):
            text = _read(name)
            self.assertIn("pipefail", text)
            self.assertRegex(text, r"set -[euo]*o? ?pipefail")


def _run_with_sinks(tmp: Path, body: str, extra: str = "") -> subprocess.CompletedProcess:
    """Run a snippet of the real script with the sinks pointed at tmp files."""
    script = SCRIPT.read_text(encoding="utf-8")
    # Extrai o bloco de sinks e as funções, apontando os devices para tmp.
    block = script.split("mkdir -p \"${RUN_DIR}\"", 1)[1].split("fw_cfg_param() {", 1)[0]
    runner = textwrap.dedent(
        f"""
        set -uo pipefail
        RUN_DIR="{tmp}/run"; mkdir -p "$RUN_DIR"
        MARKER_OK="REIMS-AUTOINSTALL-OK"
        MARKER_FAIL="REIMS-AUTOINSTALL-FAIL"
        CONSOLE="{tmp}/console"
        : > "$CONSOLE"
        """
    ) + block.replace(
        'for candidate in /dev/ttyS0 /dev/ttyS1; do',
        f'for candidate in {tmp}/ttyS0; do',
    ) + "\n" + extra + "\n" + body
    return subprocess.run(["bash", "-c", runner], capture_output=True, text=True)


def _function(text: str, name: str) -> str:
    """Top-level shell function, from ``name() {`` to the closing ``}``."""
    captured: list[str] = []
    for line in text.splitlines():
        if not captured and not line.startswith(f"{name}()"):
            continue
        captured.append(line)
        if line == "}":
            break
    return "\n".join(captured)


class TestEmitWritesToSerialForReal(unittest.TestCase):
    """Executa o `emit` do script contra arquivos, não só checa o texto.

    Os testes acima verificam a forma do script; este prova o comportamento:
    com um "serial" gravável no lugar de /dev/ttyS0, cada linha aparece nos
    dois destinos, e o marcador de falha chega com o motivo.
    """

    def _run_script(self, tmp: Path, body: str, expect_rc: int = 0,
                    extra: str = "") -> None:
        res = _run_with_sinks(tmp, body, extra)
        self.assertEqual(res.returncode, expect_rc, res.stderr)

    def test_log_and_marker_reach_console_and_serial(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "ttyS0").write_text("", encoding="utf-8")
            self._run_script(tmp, 'log "uma linha"\nemit "${MARKER_OK}"')
            for name in ("console", "ttyS0", "run/autoinstall.log"):
                text = (tmp / name).read_text(encoding="utf-8")
                self.assertIn("uma linha", text, f"{name} sem o log")
                self.assertIn(smoke_marker := smoke_marker_ok(), text, f"{name} sem o marcador")

    def test_die_puts_the_failure_reason_on_the_serial(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "ttyS0").write_text("", encoding="utf-8")
            body = textwrap.dedent(
                """
                die() {
                    log "FALHA: $*"
                    emit "${MARKER_FAIL}: $*"
                    sync
                    return 1
                }
                die "esperado exatamente 1 disco"
                """
            )
            self._run_script(tmp, body, expect_rc=1)
            serial = (tmp / "ttyS0").read_text(encoding="utf-8")
            self.assertIn("REIMS-AUTOINSTALL-FAIL", serial)
            self.assertIn("exatamente 1 disco", serial)

    def test_console_still_receives_everything(self):
        """O serial é uma adição: nada pode sumir do console."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "ttyS0").write_text("", encoding="utf-8")
            self._run_script(tmp, 'log "visivel na tela"')
            self.assertIn("visivel na tela", (tmp / "console").read_text(encoding="utf-8"))


def smoke_marker_ok() -> str:
    return "REIMS-AUTOINSTALL-OK"


class TestAutoinstallSerialVisibility(unittest.TestCase):
    """Os marcadores e o motivo do die() precisam chegar ao serial.

    Na segunda build nightly, a VM saiu aos ~67 s e o log serial (lido pelo
    harness via QEMU `-serial file:...`) tinha só a saída do OVMF: o script
    escrevia em /dev/console, que na sessão live é o VGA. Sem saída serial,
    nenhum guard podia ser identificado.
    """

    @classmethod
    def setUpClass(cls):
        cls.script = _read("reims-autoinstall.sh")

    def test_detects_a_serial_device(self):
        self.assertIn("/dev/ttyS0", self.script)
        self.assertIn('SERIAL=""', self.script)

    def test_writes_to_serial_in_addition_to_console(self):
        # console não pode ser removido: a sessão live normal continua nele.
        self.assertIn("CONSOLE=\"/dev/console\"", self.script)
        self.assertIn('SINKS+=("${SERIAL}")', self.script)
        self.assertIn('SINKS+=("${CONSOLE}")', self.script)

    def test_no_longer_uses_tee_on_a_single_console(self):
        """`tee -a /dev/console` só atingia o VGA; agora há sinks múltiplos."""
        code = "\n".join(
            ln for ln in self.script.splitlines() if not ln.lstrip().startswith("#")
        )
        self.assertNotIn("tee -a", code)

    def test_die_writes_the_reason_before_poweroff(self):
        raw = self.script.split("die() {", 1)[1].split("\n}", 1)[0]
        # Só o código: o comentário acima cita `poweroff` antes do marcador.
        die = "\n".join(
            ln for ln in raw.splitlines() if not ln.lstrip().startswith("#")
        )
        self.assertIn("MARKER_FAIL", die)
        # O motivo é escrito ANTES do desligue; depois não há como ler nada.
        self.assertLess(die.index("MARKER_FAIL"), die.index("poweroff"))
        self.assertIn("sync", die)
        self.assertLess(die.index("sync"), die.index("poweroff"))

    def test_success_marker_goes_through_the_sinks(self):
        self.assertIn('emit "${MARKER_OK}"', self.script)

    def test_calamares_log_is_mirrored_to_serial(self):
        # Antes ia só para o console; o harness precisa ver no serial.
        block = self.script.split("collect_calamares_log()", 1)[1].split("\n}", 1)[0]
        self.assertIn("emit", block)


class TestCalamaresFailureIsDiagnosable(unittest.TestCase):
    """O motivo real da falha do Calamares precisa chegar ao serial.

    Na build de 2026-12-07 o serial mostrou só `Calamares terminou com código 1`
    seguido de `nenhum session.log do Calamares encontrado`. O processo morreu
    antes de gravar o session.log e o stderr dele (calamares-stdout.log) não era
    lido, então a causa — QML ausente no diretório passado em `-c` — se perdeu.
    """

    @classmethod
    def setUpClass(cls):
        cls.script = _read("reims-autoinstall.sh")
        cls.log_functions = "\n".join(
            _function(cls.script, name)
            for name in ("emit_tail", "collect_calamares_log")
        )

    def test_reads_the_stdout_log_before_the_session_log(self):
        block = _function(self.script, "collect_calamares_log")
        code = "\n".join(
            line for line in block.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertIn("calamares-stdout.log", code)
        # O stdout existe mesmo quando o session.log nunca é criado.
        self.assertLess(
            code.index("calamares-stdout.log"),
            code.index("session.log"),
        )

    def test_stdout_tail_reaches_the_serial_without_a_session_log(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "ttyS0").write_text("", encoding="utf-8")
            (tmp / "run").mkdir()
            (tmp / "run" / "calamares-stdout.log").write_text(
                "Cowardly refusing to continue startup without a QML directory.\n",
                encoding="utf-8",
            )
            body = f'export XDG_CACHE_HOME="{tmp}/cache"\ncollect_calamares_log'
            res = _run_with_sinks(tmp, body, self.log_functions)
            self.assertEqual(res.returncode, 0, res.stderr)
            serial = (tmp / "ttyS0").read_text(encoding="utf-8")
            self.assertIn("without a QML directory", serial)

    def test_session_log_is_mirrored_when_it_exists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "ttyS0").write_text("", encoding="utf-8")
            (tmp / "run").mkdir()
            (tmp / "cache" / "calamares").mkdir(parents=True)
            (tmp / "cache" / "calamares" / "session.log").write_text(
                "FATAL: branding.desc could not be parsed\n", encoding="utf-8"
            )
            body = f'export XDG_CACHE_HOME="{tmp}/cache"\ncollect_calamares_log'
            res = _run_with_sinks(tmp, body, self.log_functions)
            self.assertEqual(res.returncode, 0, res.stderr)
            serial = (tmp / "ttyS0").read_text(encoding="utf-8")
            self.assertIn("branding.desc could not be parsed", serial)

    def test_session_log_location_is_pinned_before_starting_calamares(self):
        # Sem HOME/XDG_CACHE_HOME o session.log do root ia para um caminho
        # imprevisível (unit de sistema não recebe env de sessão).
        text = self.script
        self.assertIn("export HOME=/root", text)
        self.assertIn("export XDG_CACHE_HOME=", text)
        self.assertLess(
            text.index("export XDG_CACHE_HOME="),
            text.index("calamares -d -c"),
        )


class TestCalamaresQmlDirectory(unittest.TestCase):
    """`-c DIR` também sobrepõe o diretório de QML do Calamares.

    Calamares::setAppDataDir() é chamado pelo `-c`; a partir daí o QML só é
    procurado em `DIR/qml`. `/etc/calamares` não tem qml/ (é conteúdo do
    pacote, em `/usr/share/calamares/qml`), então o Calamares 3.3.5 saía com
    EXIT_FAILURE antes de gravar qualquer log — o `código 1` em ~1s.
    """

    @classmethod
    def setUpClass(cls):
        cls.script = _read("reims-autoinstall.sh")
        start = cls.script.index('QML_DIR=""')
        end = cls.script.index('log "calamares: settings + branding + modules')
        cls.block = cls.script[start:cls.script.index("\n", end) + 1]

    def _run_block(self, tmp: Path, candidates: str, branding: bool = True):
        run = tmp / "run"
        (run / "calamares").mkdir(parents=True, exist_ok=True)
        if branding:
            brand = run / "calamares" / "branding" / "reims"
            brand.mkdir(parents=True, exist_ok=True)
            (brand / "branding.desc").write_text("---\n", encoding="utf-8")
        runner = textwrap.dedent(
            f"""
            set -euo pipefail
            RUN_DIR="{run}"
            REIMS_QML_CANDIDATES="{candidates}"
            log() {{ :; }}
            die() {{ echo "DIE: $*" >&2; exit 9; }}
            """
        ) + self.block
        return subprocess.run(["bash", "-c", runner], capture_output=True, text=True)

    def test_links_the_packaged_qml_dir_into_the_run_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            qml = tmp / "usr" / "share" / "calamares" / "qml"
            qml.mkdir(parents=True)
            res = self._run_block(tmp, str(qml))
            self.assertEqual(res.returncode, 0, res.stderr)
            link = tmp / "run" / "calamares" / "qml"
            self.assertTrue(link.is_symlink())
            self.assertEqual(link.resolve(), qml.resolve())

    def test_reapplying_is_safe(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            qml = tmp / "usr" / "share" / "calamares" / "qml"
            qml.mkdir(parents=True)
            self.assertEqual(self._run_block(tmp, str(qml)).returncode, 0)
            self.assertEqual(self._run_block(tmp, str(qml)).returncode, 0)

    def test_missing_qml_dir_fails_loudly_instead_of_starting_calamares(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            res = self._run_block(tmp, str(tmp / "nao-existe"))
            self.assertEqual(res.returncode, 9)
            self.assertIn("QML", res.stderr)

    def test_missing_branding_fails_loudly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            qml = tmp / "usr" / "share" / "calamares" / "qml"
            qml.mkdir(parents=True)
            res = self._run_block(tmp, str(qml), branding=False)
            self.assertEqual(res.returncode, 9)
            self.assertIn("branding", res.stderr)

    def test_qml_is_linked_before_calamares_starts(self):
        self.assertLess(
            self.script.index('ln -sfn "${QML_DIR}"'),
            self.script.index("calamares -d -c"),
        )


class TestGuestReportsVncState(unittest.TestCase):
    """O guest precisa provar, no serial, se o VNC abriu e em que endereço.

    Na build 47928349774 o Calamares rodou 90 minutos e o harness só viu "VNC
    indisponível: timed out". Nada no guest dizia se a porta nunca abriu ou se
    abriu em 127.0.0.1 (o slirp entrega o hostfwd em 10.0.2.15) — as duas
    hipóteses exigem correções opostas.
    """

    @classmethod
    def setUpClass(cls):
        cls.script = _read("reims-autoinstall.sh")

    def test_reports_the_listener_address_not_just_a_boolean(self):
        block = _function(self.script, "report_vnc_state")
        self.assertIn("vnc_listener_line", block)
        # A linha crua do `ss` traz o endereço: é o que separa as hipóteses.
        self.assertIn("${line}", block)

    def test_logs_the_process_count_too(self):
        block = _function(self.script, "report_vnc_state")
        self.assertIn("pgrep", block)

    def test_a_guest_without_vnc_dies_with_the_reason(self):
        # Sem VNC o harness não pode mandar o "Next": esperar 90 min é inútil.
        self.assertIn("VNC_GRACE_S=", self.script)
        self.assertIn("não abriu o VNC", self.script)
        block = self.script.split("if [[ \"${vnc_ready}\" -eq 0 ]]", 1)[1]
        self.assertIn("collect_calamares_log", block.split("\nfi", 1)[0])
        self.assertIn("die ", block.split("\nfi", 1)[0])

    def test_the_grace_period_is_short_compared_to_the_install(self):
        value = int(next(
            ln.split("=", 1)[1].strip()
            for ln in self.script.splitlines()
            if ln.startswith("VNC_GRACE_S=")
        ))
        self.assertLessEqual(value, 300)


class TestLiveGrubGetsSerialConsole(unittest.TestCase):
    """A ISO live precisa de console=ttyS0 para o harness ver o kernel.

    No sistema instalado o script já adicionava console=ttyS0, mas o GRUB do
    live não tinha: um panic do casper antes do userspace ficava invisível.
    """

    @classmethod
    def setUpClass(cls):
        cls.slim = (REPO_ROOT / "iso-builder" / "scripts" / "slim_iso.sh").read_text(
            encoding="utf-8"
        )

    def test_adds_serial_console_to_the_live_grub(self):
        self.assertIn("console=ttyS0,115200", self.slim)

    def test_graphical_console_comes_last_so_live_boot_is_unchanged(self):
        # O kernel dá /dev/console ao ÚLTIMO console=, então `tty0` precisa vir
        # por último: o gráfico continua sendo /dev/console e o serial só
        # recebe uma cópia. A ordem inversa mandava a sessão live para o serial.
        # (O comentário acima do código cita a ordem errada de propósito, então
        # a checagem olha só a linha de atribuição.)
        line = next(
            ln for ln in self.slim.splitlines() if ln.startswith("SERIAL_CONSOLE=")
        )
        self.assertIn("console=ttyS0,115200 console=tty0", line)
        self.assertNotIn("console=tty0 console=ttyS0", line)

    def test_last_console_token_is_always_the_graphical_one(self):
        """Invariante, não a string exata: o último console= tem de ser tty0.

        O kernel entrega /dev/console ao último `console=`; inverter a ordem
        (como já aconteceu nesta correção) move a sessão live para o serial
        sem quebrar nenhum outro teste. Esta é a checagem que impede isso.
        """
        import re

        line = next(
            ln for ln in self.slim.splitlines() if ln.startswith("SERIAL_CONSOLE=")
        )
        value = line.split("=", 1)[1].strip().strip('"')
        consoles = re.findall(r"console=([^,\s]+)", value)
        self.assertEqual(consoles[-1], "tty0", f"último console= não é tty0: {value}")
        self.assertIn("ttyS0", consoles, f"serial ausente: {value}")

    def test_is_idempotent(self):
        # Reaplicar não pode duplicar os tokens.
        self.assertIn('grep -q "console=ttyS0"', self.slim)
        self.assertIn('grep -q "boot=casper"', self.slim)


class TestCasperKernelSelection(unittest.TestCase):
    """O casper/vmlinuz deve ser o kernel que o chroot acabou de instalar.

    Com mais de um kernel no rootfs, o glob lexicográfico escolhia o
    "primeiro" (7.0.0-44) em vez do mais novo (7.3.7), deixando kernel e
    módulos incompatíveis no live.
    """

    @classmethod
    def setUpClass(cls):
        cls.remaster = (
            REPO_ROOT / "iso-builder" / "scripts" / "remaster_iso.sh"
        ).read_text(encoding="utf-8")

    def test_selects_the_newest_kernel_version(self):
        block = self.remaster.split("Sincronizando vmlinuz-", 1)[0]
        self.assertIn('sort -V | tail -n 1', block)
        self.assertIn("/lib/modules", block)

    def test_syncs_a_matching_initrd(self):
        self.assertIn('initrd.img-${KERNEL_VER}', self.remaster)


class TestOneDiskGuardIgnoresPseudoDisks(unittest.TestCase):
    """O guard de "exatamente 1 disco" não pode contar zram/ram/nbd.

    `lsblk` dá TYPE "disk" a qualquer bloco sem `device/type` (default do
    util-linux), então o zram que o live cria no boot aparecia como um segundo
    disco e o instalador recusava rodar:

        REIMS-AUTOINSTALL-FAIL: esperado exatamente 1 disco, encontrado(s) 2:
        /dev/zram0 /dev/vda

    Este teste executa o filtro real do script, não só procura a string.
    """

    def _disks(self, listing: str) -> list[str]:
        script = _read("reims-autoinstall.sh")
        lines = script.splitlines()
        start = next(i for i, ln in enumerate(lines) if ln.startswith("block_disks()"))
        end = next(i for i in range(start + 1, len(lines)) if lines[i] == "}")
        body = "\n".join(lines[start + 1:end])
        # Troca o `lsblk` pela listagem que o teste quer simular.
        body = body.replace("lsblk -dnpo NAME,TYPE 2>/dev/null", "cat")
        proc = subprocess.run(
            ["bash", "-c", f"set -uo pipefail\n{body}"],
            input=listing, capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [ln for ln in proc.stdout.splitlines() if ln.strip()]

    def test_zram_does_not_count_as_a_disk(self):
        # Layout real do live: o casper monta loop, zram-config cria zram0,
        # o CD-ROM é rom e o alvo é vda.
        listing = (
            "/dev/loop0 loop\n"
            "/dev/sr0 rom\n"
            "/dev/zram0 disk\n"
            "/dev/vda disk\n"
        )
        self.assertEqual(self._disks(listing), ["/dev/vda"])

    def test_real_disk_controllers_still_count(self):
        for name in ("/dev/sda", "/dev/vdb", "/dev/nvme0n1", "/dev/hda",
                     "/dev/xvda", "/dev/mmcblk0"):
            with self.subTest(name=name):
                self.assertEqual(
                    self._disks(f"{name} disk\n/dev/zram0 disk\n"), [name]
                )

    def test_two_real_disks_are_still_refused(self):
        listing = "/dev/vda disk\n/dev/vdb disk\n/dev/zram0 disk\n"
        self.assertEqual(self._disks(listing), ["/dev/vda", "/dev/vdb"])

    def test_ram_and_nbd_are_ignored(self):
        listing = "/dev/ram0 disk\n/dev/nbd0 disk\n/dev/vda disk\n"
        self.assertEqual(self._disks(listing), ["/dev/vda"])

    def test_the_guard_still_dies_on_two_disks(self):
        # A mensagem de recusa continua existindo: o filtro não afrouxou.
        script = _read("reims-autoinstall.sh")
        self.assertIn("esperado exatamente 1 disco", script)
        self.assertIn("Recusando apagar um disco arbitrário", script)


class TestAutoinstallOnlyRunsWhenAsked(unittest.TestCase):
    """Nunca pode instalar em cima do disco de um usuário real."""

    @classmethod
    def setUpClass(cls):
        cls.script = _read("reims-autoinstall.sh")
        cls.unit = _read("reims-autoinstall.service")

    def test_trigger_is_fw_cfg_only(self):
        """Sem gatilho por parâmetro de kernel.

        `reims.autoinstall=1` na linha de comando podia ser digitado por
        qualquer usuário no GRUB (tecla `e`), transformando uma ISO de produção
        num wipe automático com senha padrão. fw_cfg só existe em QEMU.
        """
        self.assertIn("fw_cfg_param autoinstall", self.script)
        self.assertNotIn("/proc/cmdline", self.script)
        self.assertNotIn("kernel_param", self.script)

    def test_script_exits_when_fw_cfg_is_absent(self):
        guard = self.script.split('if [[ "$(fw_cfg_param autoinstall)" != "1" ]]; then', 1)
        self.assertEqual(len(guard), 2, "guarda do gatilho ausente")
        early_exit = guard[1].split("exit 0", 1)[0]
        self.assertIn("saindo sem instalar", early_exit)

    def test_password_is_mandatory_and_never_defaulted(self):
        self.assertIn('USER_PASS="$(fw_cfg_param password)"', self.script)
        # Sem fallback para uma senha conhecida.
        self.assertNotIn("USER_PASS:-reims", self.script)
        self.assertIn("senha obrigatória", self.script)
        self.assertIn("menos de 8 caracteres", self.script)
        self.assertIn("senha padrão ou derivada do produto", self.script)

    def test_refuses_to_pick_an_arbitrary_disk(self):
        """`erase` apaga o disco selecionado e o Calamares não tem allowlist.

        A única garantia possível é exigir exatamente um disco, que seja o
        informado, e que esteja vazio.
        """
        self.assertIn('[[ "${#DISKS[@]}" -eq 1 ]]', self.script)
        self.assertIn('"${DISKS[0]}" == "${DISK}"', self.script)

    def test_refuses_a_disk_that_already_has_data(self):
        self.assertIn("tem partições montadas", self.script)
        self.assertIn("já contém sistemas de arquivos", self.script)

    def test_unit_is_enabled_but_self_gating(self):
        # O unit é habilitado, mas o gate real é o script (fw_cfg + guardas).
        self.assertIn("WantedBy=multi-user.target", self.unit)
        directives = [
            ln for ln in self.unit.splitlines()
            if ln.strip() and not ln.lstrip().startswith(("#", ";"))
        ]
        self.assertFalse(
            any(ln.startswith("ConditionKernelCommandLine") for ln in directives),
            "o gate precisa ser o script: o CI liga por fw_cfg, não pelo kernel",
        )

    def test_disk_defaults_to_the_virtio_device(self):
        self.assertIn('/dev/vda', self.script)


    def test_units_do_not_create_ordering_cycles(self):
        """`After=multi-user.target` + `WantedBy=multi-user.target` é um ciclo.

        O systemd resolve ciclos descartando um job — possivelmente o nosso — e o
        smoke test falharia por timeout em vez de por defeito real.
        """
        for name in ("reims-autoinstall.service", "reims-install-verify.service"):
            text = _read(name)
            directives = [
                ln.strip() for ln in text.splitlines()
                if ln.strip() and not ln.lstrip().startswith(("#", ";"))
            ]
            if any(ln.startswith("WantedBy=multi-user.target") for ln in directives):
                self.assertFalse(
                    any(ln == "After=multi-user.target" for ln in directives),
                    f"{name} ordena depois do target que o ativa (ciclo)",
                )

    def test_verifier_runs_before_the_target_and_is_gated(self):
        unit = _read("reims-install-verify.service")
        self.assertIn("Before=multi-user.target", unit)
        self.assertIn("ConditionKernelCommandLine=reims.verify=1", unit)


class TestCalamaresAutoSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings = yaml.safe_load(_read("settings-auto.conf"))
        cls.partition = yaml.safe_load(_read("partition-auto.conf"))

    def test_branding_matches_the_isos_branding_component(self):
        # O remaster injeta o branding existente; um nome errado mata o startup.
        self.assertEqual(self.settings["branding"], "reims")

    def test_quit_at_end_is_on_so_the_process_terminates(self):
        # É como o harness sabe que a instalação terminou, sem timeout.
        self.assertTrue(self.settings["quit-at-end"])

    def test_cancel_is_disabled_so_enter_cannot_abort(self):
        self.assertTrue(self.settings["disable-cancel"])
        self.assertTrue(self.settings["disable-cancel-during-exec"])

    def test_no_confirm_prompt_before_the_install_phase(self):
        self.assertFalse(self.settings["prompt-install"])

    def test_exec_runs_the_offline_bootloader_path(self):
        """O caminho que quebrou (apt no bootloader) tem de ser exercitado."""
        exec_phase = next(
            step["exec"] for step in self.settings["sequence"] if "exec" in step
        )
        for module in (
            "contextualprocess@before_bootloader",
            "bootloader",
            "grubcfg",
            "shellprocess@post_install_cleanup",
            "unpackfs",
        ):
            self.assertIn(module, exec_phase)

    def test_partition_choice_is_preselected(self):
        # O Calamares 3.3.5 não tem autoProceed: a escolha precisa vir do config.
        self.assertEqual(self.partition["initialPartitioningChoice"], "erase")

    def test_locale_and_keyboard_are_shown_so_their_finalize_runs(self):
        """`finalize()` só roda no onLeave da página: sem o show, os dados faltam.

        `localecfg` lê `localeConf` do Global Storage, publicado por
        LocaleViewStep::onLeave. O mesmo vale para o layout de teclado. Sem estas
        páginas no `show`, a instalação gravaria locale/teclado errados e o teste
        daria falso negativo.
        """
        show_phases = [
            step["show"] for step in self.settings["sequence"] if "show" in step
        ]
        flat = [module for phase in show_phases for module in phase]
        self.assertIn("locale", flat)
        self.assertIn("keyboard", flat)

    def test_users_page_is_not_in_the_automatic_sequence(self):
        # Senha não tem preset no 3.3.5; o usuário é criado pelo script.
        show_phases = [
            step["show"] for step in self.settings["sequence"] if "show" in step
        ]
        for phase in show_phases:
            self.assertNotIn("users", phase)

    def test_every_referenced_instance_is_defined(self):
        defined = {f"{i['module']}@{i['id']}" for i in self.settings["instances"]}
        for step in self.settings["sequence"]:
            for key in ("show", "exec"):
                for entry in step.get(key, []):
                    if "@" in entry:
                        self.assertIn(entry, defined, f"instância {entry} não definida")


class TestInstalledSystemVerifier(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = _read("reims-install-verify")
        cls.unit = _read("reims-install-verify.service")

    def test_reports_machine_readable_results(self):
        self.assertIn("REIMS-VERIFY OK", self.script)
        self.assertIn("REIMS-VERIFY FAIL", self.script)
        self.assertIn("REIMS-VERIFY SUMMARY OK", self.script)
        self.assertIn("REIMS-VERIFY SUMMARY FAIL", self.script)

    def test_checks_the_bootloader_the_kernel_and_the_packages(self):
        for needle in (
            "grub.cfg",
            "BOOTX64.EFI",
            "grubx64.efi",
            "shimx64.efi",
            "/boot/vmlinuz-",
            "/boot/initrd.img-",
            "reims-core",
            "reims-gui",
            "/usr/bin/reims-desktop",
        ):
            self.assertIn(needle, self.script)

    def test_shim_is_optional_because_the_iso_has_no_shim(self):
        # O produto assume Secure Boot desligado; tratar shim como obrigatório
        # faria o teste falhar por um requisito que o ISO não cumpre. A checagem
        # real (fora dos comentários) deve ser reportada como INFO.
        code = "\n".join(
            line for line in self.script.splitlines() if not line.lstrip().startswith("#")
        )
        block = code.split("shimx64.efi", 1)[1].split("fi", 1)[0]
        self.assertIn("info", block)
        self.assertNotIn("bad", block)

    def test_proves_it_is_the_installed_disk_not_the_live_media(self):
        self.assertIn("findmnt", self.script)
        self.assertIn("casper", self.script)

    def test_powers_off_so_the_harness_does_not_wait(self):
        self.assertIn("poweroff", self.script)


class TestRemasterShipsTheAutoinstallFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.remaster = (REPO_ROOT / "iso-builder" / "scripts" / "remaster_iso.sh").read_text(
            encoding="utf-8"
        )
        cls.slim = (REPO_ROOT / "iso-builder" / "scripts" / "slim_iso.sh").read_text(
            encoding="utf-8"
        )

    def test_remaster_installs_the_scripts_and_the_unit(self):
        for needle in (
            "iso-builder/live/autoinstall",
            "reims-autoinstall",
            "reims-install-verify",
            "reims-autoinstall.service",
            "settings-auto.conf",
            "partition-auto.conf",
        ):
            self.assertIn(needle, self.remaster)

    def test_slim_reasserts_the_autoinstall_files(self):
        # O slim remonta a ISO publicada: é a última chance de garantir o teste.
        self.assertIn("reims-autoinstall", self.slim)
        self.assertIn("reims-install-verify", self.slim)

    def test_autoinstall_is_enabled_in_the_live_iso_only(self):
        # O symlink habilita o unit no live; o sistema instalado não herda.
        self.assertIn("multi-user.target.wants/reims-autoinstall.service", self.remaster)


if __name__ == "__main__":
    unittest.main()

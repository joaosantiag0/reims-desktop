"""Tests for the unattended install mode injected into the ISO.

The smoke test can only install without a human because of these files, and
they run inside a live ISO where debugging is expensive. Anything that is
purely structural (kernel parameter gating, the Calamares settings contract,
shell syntax) is verified here so a typo fails in CI instead of on a VM.
"""
from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
AI_DIR = REPO_ROOT / "iso-builder" / "live" / "autoinstall"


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


class TestAutoinstallOnlyRunsWhenAsked(unittest.TestCase):
    """Nunca pode instalar em cima do disco de um usuário real."""

    @classmethod
    def setUpClass(cls):
        cls.script = _read("reims-autoinstall.sh")
        cls.unit = _read("reims-autoinstall.service")

    def test_script_requires_an_explicit_opt_in(self):
        # Dois canais: kernel (debug manual) e fw_cfg (CI). Sem nenhum, sai.
        self.assertIn('kernel_param "")', self.script)
        self.assertIn("fw_cfg_param autoinstall", self.script)
        self.assertIn('!= "1"', self.script)

    def test_script_exits_early_without_the_parameter(self):
        guard = self.script.split('if [[ "${requested}" != "1" ]]; then', 1)
        self.assertEqual(len(guard), 2, "guarda do parâmetro ausente")
        early_exit = guard[1].split("exit 0", 1)[0]
        self.assertIn("sem reims.autoinstall=1", early_exit)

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

    def test_autoinstall_unit_is_enabled_but_self_gating(self):
        # Não há ConditionKernelCommandLine porque o CI liga por fw_cfg; o gate
        # é o script (sai em <1s). O unit só é habilitado no live CD.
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

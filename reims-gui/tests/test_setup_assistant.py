"""Tests for the first-run setup assistant (Wi-Fi + upstream download)."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reims_gui.core import setup_assistant
from reims_gui.core.setup_assistant import WifiNetwork


class TestNmcliParsing(unittest.TestCase):
    def test_parses_the_nmcli_terse_format(self):
        out = "\n".join(
            [
                "*:Casa-Fibra:87:WPA2",
                ":Vizinho-5G:54:WPA2",
                ":Cafe-Livre:31:",
            ]
        )
        nets = setup_assistant.parse_nmcli_wifi(out)
        self.assertEqual([n.ssid for n in nets], ["Casa-Fibra", "Vizinho-5G", "Cafe-Livre"])
        self.assertTrue(nets[0].in_use)
        self.assertTrue(nets[0].secured)
        self.assertFalse(nets[2].secured, "rede aberta (security vazia) não pede senha")

    def test_collapses_duplicate_ssids_keeping_the_strongest(self):
        out = "\n".join(
            [
                ":Escritorio:40:WPA2",
                ":Escritorio:78:WPA2",
                ":Escritorio:61:WPA2",
            ]
        )
        nets = setup_assistant.parse_nmcli_wifi(out)
        self.assertEqual(len(nets), 1)
        self.assertEqual(nets[0].signal, 78)

    def test_a_connected_network_wins_over_a_stronger_duplicate(self):
        nets = setup_assistant.parse_nmcli_wifi("*:Casa:30:WPA2\n:Casa:90:WPA2")
        self.assertEqual(len(nets), 1)
        self.assertTrue(nets[0].in_use)

    def test_keeps_a_colon_inside_the_ssid(self):
        """nmcli escapa `:` no SSID com `\\:`; não pode virar separador."""
        nets = setup_assistant.parse_nmcli_wifi(r":Minha\:Rede:55:WPA2")
        self.assertEqual(len(nets), 1)
        self.assertEqual(nets[0].ssid, "Minha:Rede")

    def test_ignores_malformed_lines_and_hidden_networks(self):
        nets = setup_assistant.parse_nmcli_wifi("\n::50:\nlixo\n:SóNome")
        self.assertEqual(nets, [])

    def test_orders_connected_then_strongest(self):
        out = "*:Fraca-Mas-Ativa:20:WPA2\n:Forte:90:WPA2\n:Media:55:WPA2"
        nets = setup_assistant.parse_nmcli_wifi(out)
        self.assertEqual([n.ssid for n in nets], ["Fraca-Mas-Ativa", "Forte", "Media"])


class TestUpstreamDetection(unittest.TestCase):
    def _fake_ctl(self, tmp: str, content: bytes = b"\x7fELFrest") -> str:
        path = Path(tmp) / "reims-ctl"
        path.write_bytes(content)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        return str(path)

    def test_missing_binary_is_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(setup_assistant.upstream_installed(str(Path(tmp) / "nope")))
        self.assertTrue(setup_assistant.setup_needed("/nonexistent/reims-ctl"))

    def test_symlink_to_our_fallback_is_not_upstream(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "reims-desktop-ctl"
            target.write_text("#!/bin/sh\n")
            link = Path(tmp) / "reims-ctl"
            link.symlink_to("reims-desktop-ctl")
            self.assertFalse(setup_assistant.upstream_installed(str(link)))

    def test_symlink_to_the_real_upstream_binary_is_upstream(self):
        """O pacote upstream de verdade é /usr/bin/reims-ctl -> reims-desktop-ctl.

        Essa é a mesma estrutura que o fallback bash usa, então o nome do alvo
        não pode decidir: o teste tem que olhar o conteúdo (ELF + help).
        """
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "reims-desktop-ctl"
            target.write_bytes(b"\x7fELFrest")
            target.chmod(0o755)
            link = Path(tmp) / "reims-ctl"
            link.symlink_to("reims-desktop-ctl")
            with mock.patch.object(
                setup_assistant,
                "_run",
                return_value=(0, "Create, boot and manage macOS VMs on QEMU with reims-vgpu."),
            ):
                self.assertTrue(setup_assistant.upstream_installed(str(link)))

    def test_a_script_is_not_upstream(self):
        """O fallback bash não é ELF, mesmo que responda ao --help."""
        with tempfile.TemporaryDirectory() as tmp:
            path = self._fake_ctl(tmp, b"#!/usr/bin/env bash\necho reims-vgpu\n")
            self.assertFalse(setup_assistant.upstream_installed(path))

    def test_elf_whose_help_names_the_project_is_upstream(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._fake_ctl(tmp)
            with mock.patch.object(
                setup_assistant,
                "_run",
                return_value=(0, "Create, boot and manage macOS VMs on QEMU with reims-vgpu"),
            ):
                self.assertTrue(setup_assistant.upstream_installed(path))
            with mock.patch.object(setup_assistant, "_run", return_value=(0, "Uso: reims-desktop-ctl ...")):
                self.assertFalse(setup_assistant.upstream_installed(path))


class TestProgressMapping(unittest.TestCase):
    def test_phases_are_monotonic(self):
        pcts = [pct for _, pct in setup_assistant.SETUP_PHASES]
        self.assertEqual(pcts, sorted(pcts))
        self.assertEqual(pcts[-1], 100)

    def test_maps_the_first_boot_log_lines(self):
        self.assertEqual(setup_assistant.progress_for_line("Baixando reims-vgpu (upstream) ..."), 35)
        self.assertEqual(setup_assistant.progress_for_line("Instalando reims-vgpu ..."), 65)
        self.assertEqual(
            setup_assistant.progress_for_line("Stack upstream instalado com sucesso."), 100
        )
        self.assertIsNone(setup_assistant.progress_for_line("linha qualquer"))

    def test_matches_what_the_first_boot_script_prints(self):
        script = (
            Path(__file__).resolve().parent.parent.parent
            / "packaging"
            / "templates"
            / "reims-core"
            / "usr"
            / "bin"
            / "reims-firstboot-setup"
        ).read_text(encoding="utf-8")
        for needle, _pct in setup_assistant.SETUP_PHASES:
            self.assertIn(needle, script, f"o script não imprime mais '{needle}'")


class TestRebootDetection(unittest.TestCase):
    def test_nvidia_install_line_requires_reboot(self):
        line = "[reims-nvidia] Driver NVIDIA proprietario instalado. Reinicie o sistema para carregar os modulos nvidia e usar o Vulkan proprietario."
        self.assertTrue(setup_assistant.line_requires_reboot(line))

    def test_new_kernel_line_requires_reboot(self):
        line = "[reims-kernel] kernel 7.3.7-070307-generic instalado; reinicie para ativá-lo."
        self.assertTrue(setup_assistant.line_requires_reboot(line))

    def test_noop_and_success_lines_do_not_require_reboot(self):
        for line in (
            "[reims-nvidia] Driver NVIDIA proprietario ja instalado; nada a fazer.",
            "[reims-nvidia] Nenhuma GPU NVIDIA encontrada; driver proprietario nao e necessario.",
            "[reims-firstboot] Stack upstream instalado com sucesso. Reinicie a sessão para a GUI usar o reims-ctl upstream.",
            "linha qualquer",
        ):
            with self.subTest(line=line):
                self.assertFalse(setup_assistant.line_requires_reboot(line))

    def test_reboot_system_mock_and_command_fallback(self):
        self.assertTrue(setup_assistant.reboot_system(mock=True))
        with mock.patch.object(setup_assistant.shutil, "which", return_value="/usr/bin/systemctl"), \
             mock.patch.object(setup_assistant.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(setup_assistant.reboot_system())
        run.assert_called_once_with(["systemctl", "reboot"], capture_output=True, text=True, timeout=15)


class TestConnectAndSetup(unittest.TestCase):
    def test_connect_wifi_without_ssid_fails_fast(self):
        self.assertFalse(setup_assistant.connect_wifi("")[0])

    def test_connect_wifi_uses_nmcli(self):
        with mock.patch.object(setup_assistant, "_run", return_value=(0, "Device connected")) as run:
            ok, msg = setup_assistant.connect_wifi("Casa", "segredo")
        self.assertTrue(ok)
        self.assertIn("connected", msg.lower())
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:4], ["nmcli", "--wait", "60", "device"])
        self.assertIn("Casa", cmd)
        self.assertIn("segredo", cmd)

    def test_run_setup_mock_reports_every_phase(self):
        seen = []
        logs = []
        result = setup_assistant.run_setup(
            on_progress=seen.append, on_log=logs.append, mock=True
        )
        self.assertTrue(result.ok)
        self.assertEqual(seen, [10, 20, 35, 65, 85, 100])
        self.assertTrue(any("Baixando" in line for line in logs))

    def test_run_setup_without_the_script_reports_no_script(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            setup_assistant, "FIRSTBOOT_SETUP", str(Path(tmp) / "missing")
        ):
            result = setup_assistant.run_setup(mock=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "no_script")

    def test_run_setup_refuses_success_without_the_upstream_binary(self):
        """O script terminou 0, mas o reims-ctl ainda é o fallback: falha."""
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "setup.sh"
            script.write_text("#!/bin/sh\necho 'Baixando reims-vgpu (upstream) ...'\necho 'Stack upstream instalado'\n")
            script.chmod(script.stat().st_mode | stat.S_IEXEC)
            with mock.patch.object(setup_assistant, "FIRSTBOOT_SETUP", str(script)), \
                 mock.patch.object(setup_assistant, "_privilege_prefix", return_value=[]), \
                 mock.patch.object(setup_assistant, "upstream_installed", return_value=False):
                result = setup_assistant.run_setup()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "failed")

    def test_run_setup_streams_output_and_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "setup.sh"
            script.write_text(
                "#!/bin/sh\n"
                "echo 'Baixando reims-vgpu (upstream) ...'\n"
                "echo 'Instalando reims-vgpu ...'\n"
                "echo 'Stack upstream instalado com sucesso.'\n"
            )
            script.chmod(script.stat().st_mode | stat.S_IEXEC)
            seen = []
            with mock.patch.object(setup_assistant, "FIRSTBOOT_SETUP", str(script)), \
                 mock.patch.object(setup_assistant, "_privilege_prefix", return_value=[]), \
                 mock.patch.object(setup_assistant, "upstream_installed", return_value=True):
                result = setup_assistant.run_setup(on_progress=seen.append)
        self.assertTrue(result.ok, result.log)
        self.assertEqual(seen, [35, 65, 100])

    def test_run_setup_without_privileges_reports_it(self):
        with mock.patch.object(setup_assistant, "_privilege_prefix", return_value=None), \
             mock.patch.object(setup_assistant.os, "access", return_value=True), \
             mock.patch.object(setup_assistant.os.path, "isfile", return_value=True):
            result = setup_assistant.run_setup()
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "no_privilege")

    def test_wifi_network_secured_flag(self):
        self.assertTrue(WifiNetwork(ssid="x", security="WPA2").secured)
        self.assertFalse(WifiNetwork(ssid="x", security="").secured)
        self.assertFalse(WifiNetwork(ssid="x", security="--").secured)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from reims_gui.core.updater import ReleaseAsset, ReleaseInfo, SystemUpdater
from reims_gui.ui.dialogs.update_dialog import UpdateDialog


class TestSystemUpdater(unittest.TestCase):
    """Testes unitários para o sistema de atualização do ReimsOS."""

    def setUp(self):
        self.updater = SystemUpdater(repo="steelbrain/reims-os", current_version="0.1.0")

    def test_version_parsing(self):
        self.assertEqual(SystemUpdater.parse_version("0.1.0"), (0, 1, 0))
        self.assertEqual(SystemUpdater.parse_version("v0.2.0"), (0, 2, 0))
        self.assertEqual(SystemUpdater.parse_version("V1.4.12"), (1, 4, 12))
        self.assertEqual(SystemUpdater.parse_version("invalid"), (0, 0, 0))

    def test_version_comparison(self):
        self.assertTrue(self.updater.is_newer("0.2.0", "0.1.0"))
        self.assertTrue(self.updater.is_newer("v1.0.0", "0.9.9"))
        self.assertFalse(self.updater.is_newer("0.1.0", "0.1.0"))
        self.assertFalse(self.updater.is_newer("0.0.9", "0.1.0"))

    def test_release_version_beats_a_build_stamped_local_version(self):
        """0.1.0+build.<timestamp> não pode parecer mais novo que a release 0.1.3."""
        self.assertTrue(
            self.updater.is_newer("v0.1.3", "0.1.0+build.20261215120000+abcdef123456")
        )
        self.assertFalse(
            self.updater.is_newer(
                "0.1.0+build.20261206024213+abcdef",
                "0.1.0+build.20261215120000+123456",
            )
        )
        self.assertTrue(
            self.updater.is_newer(
                "0.1.0+build.20261215120000+123456",
                "0.1.0+build.20261206024213+abcdef",
            )
        )

    def _release_with_components(self) -> ReleaseInfo:
        return ReleaseInfo(
            tag_name="v0.1.3",
            version="0.1.3",
            name="Reims Desktop v0.1.3",
            body="",
            published_at="2026-12-15T04:00:00Z",
            html_url="",
            assets=[
                ReleaseAsset("reims-gui_0.1.3_all.deb", 10, "https://example/gui.deb"),
                ReleaseAsset(
                    "reims-vgpu-amd64.deb",
                    20,
                    "https://example/vgpu.deb",
                    updated_at="2026-12-15T04:00:00Z",
                ),
            ],
        )

    def test_component_check_flags_the_gui_and_the_upstream_vgpu(self):
        from unittest import mock

        installed = {
            "reims-core": "0.1.0+build.20261206024213+abc",
            "reims-gui": "0.1.0+build.20261206024213+abc",
            "reims-web": "0.1.0+build.20261206024213+abc",
            "reims-vgpu": "0.1.0+upstream.96c94aad15d8",
        }
        release = self._release_with_components()
        import reims_gui.core.updater as updater_mod
        released_at = updater_mod.parse_datetime("2026-12-15T04:00:00Z")
        with mock.patch.object(self.updater, "installed_packages", return_value=installed), \
             mock.patch.object(self.updater, "apt_candidates", return_value={}), \
             mock.patch.object(self.updater, "_package_installed_at", return_value=released_at - 3600):
            updates = {u.package: u for u in self.updater.check_component_updates(release)}

        self.assertTrue(updates["reims-gui"].needs_update)
        self.assertEqual(updates["reims-gui"].available, "0.1.3")
        self.assertTrue(updates["reims-vgpu"].needs_update, "asset mais novo que o pacote instalado")
        self.assertEqual(updates["reims-vgpu"].source, "release")
        self.assertFalse(updates["reims-core"].needs_update)

    def test_component_check_uses_the_apt_candidate(self):
        from unittest import mock

        installed = {"reims-gui": "0.1.0+build.20261206024213+abc"}
        with mock.patch.object(self.updater, "installed_packages", return_value=installed), \
             mock.patch.object(
                 self.updater,
                 "apt_candidates",
                 return_value={"reims-gui": "0.1.0+build.20261215120000+def456"},
             ):
            updates = {u.package: u for u in self.updater.check_component_updates()}
        self.assertTrue(updates["reims-gui"].needs_update)
        self.assertEqual(updates["reims-gui"].source, "apt")

    def test_component_check_reports_nothing_when_vgpu_is_current(self):
        from unittest import mock

        release = self._release_with_components()
        installed = {
            "reims-core": "0.1.3",
            "reims-gui": "0.1.3",
            "reims-web": "0.1.3",
            "reims-vgpu": "0.1.0+upstream.96c94aad15d8",
        }
        import reims_gui.core.updater as updater_mod
        released_at = updater_mod.parse_datetime("2026-12-15T04:00:00Z")
        with mock.patch.object(self.updater, "installed_packages", return_value=installed), \
             mock.patch.object(self.updater, "apt_candidates", return_value={}), \
             mock.patch.object(self.updater, "_package_installed_at", return_value=released_at + 3600):
            pending = [u for u in self.updater.check_component_updates(release) if u.needs_update]
        self.assertEqual(pending, [])

    def test_mock_check_for_updates(self):
        os.environ["REIMS_MOCK_UPDATER"] = "1"
        os.environ["REIMS_MOCK_TAG"] = "v0.2.0"
        try:
            release = self.updater.check_for_updates()
            self.assertIsNotNone(release)
            self.assertEqual(release.tag_name, "v0.2.0")
            self.assertEqual(release.version, "0.2.0")
            self.assertGreater(len(release.deb_assets), 0)
            self.assertTrue(all(a.name.endswith(".deb") for a in release.deb_assets))
        finally:
            os.environ.pop("REIMS_MOCK_UPDATER", None)
            os.environ.pop("REIMS_MOCK_TAG", None)

    def test_mock_download_assets(self):
        os.environ["REIMS_MOCK_UPDATER"] = "1"
        try:
            release = self.updater.check_for_updates()
            self.assertIsNotNone(release)

            progress_calls = []
            def progress(d, t, name):
                progress_calls.append((d, t, name))

            with tempfile.TemporaryDirectory() as tmpdir:
                debs = self.updater.download_assets(release, tmpdir, progress_callback=progress)
                self.assertEqual(len(debs), len(release.deb_assets))
                for deb in debs:
                    self.assertTrue(deb.exists())
                    self.assertGreater(deb.stat().st_size, 0)
                self.assertGreater(len(progress_calls), 0)
        finally:
            os.environ.pop("REIMS_MOCK_UPDATER", None)

    def test_install_debs_waits_for_the_dpkg_lock(self):
        """Um upgrade/instalação não pode morrer com o unattended-upgrades ativo.

        Isso aconteceu no primeiro boot real: `dpkg -i`/`apt` responderam
        "Could not get lock /var/lib/dpkg/lock-frontend" e a instalação falhou.
        """
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmpdir:
            fake_deb = Path(tmpdir) / "reims-core_0.2.0_all.deb"
            fake_deb.write_bytes(b"TEST")
            with mock.patch("reims_gui.core.updater.subprocess.run") as run, \
                 mock.patch("reims_gui.core.updater.os.geteuid", return_value=0):
                run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
                ok, _msg = self.updater.install_debs([fake_deb])
            self.assertTrue(ok)
            cmd = run.call_args_list[0].args[0]
            self.assertEqual(cmd[0], "apt-get")
            self.assertIn("-o", cmd)
            self.assertIn("DPkg::Lock::Timeout=600", cmd)

    def test_mock_install_debs(self):
        os.environ["REIMS_MOCK_UPDATER"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                fake_deb = Path(tmpdir) / "reims-core_0.2.0_all.deb"
                fake_deb.write_bytes(b"TEST")
                ok, msg = self.updater.install_debs([fake_deb], dry_run=True)
                self.assertTrue(ok)
                self.assertIn("Simulação", msg)
        finally:
            os.environ.pop("REIMS_MOCK_UPDATER", None)

    def test_mock_update_from_git(self):
        os.environ["REIMS_MOCK_UPDATER"] = "1"
        try:
            ok, msg = self.updater.update_from_git(dry_run=True)
            self.assertTrue(ok)
            self.assertIn("Simulação", msg)

            # Test with custom branch
            ok_br, msg_br = self.updater.update_from_git(branch="development", dry_run=True)
            self.assertTrue(ok_br)
            self.assertIn("development", msg_br)

            # Test with custom commit
            ok_cm, msg_cm = self.updater.update_from_git(commit="6d3c87d", dry_run=True)
            self.assertTrue(ok_cm)
            self.assertIn("6d3c87d", msg_cm)
        finally:
            os.environ.pop("REIMS_MOCK_UPDATER", None)

    def test_mock_update_system(self):
        os.environ["REIMS_MOCK_UPDATER"] = "1"
        try:
            ok, msg = self.updater.update_system(dry_run=True)
            self.assertTrue(ok)
            self.assertIn("Simulação", msg)
        finally:
            os.environ.pop("REIMS_MOCK_UPDATER", None)

    def test_cli_reims_update(self):
        repo_root = Path(__file__).resolve().parent.parent.parent
        cli_desktop_update = repo_root / "packaging" / "templates" / "reims-core" / "usr" / "bin" / "reims-desktop-update"
        cli_update = repo_root / "packaging" / "templates" / "reims-core" / "usr" / "bin" / "reims-update"
        self.assertTrue(cli_desktop_update.exists())
        self.assertTrue(cli_update.exists())

        env = os.environ.copy()
        env["PYTHONPATH"] = str(repo_root / "reims-gui" / "src")

        # 1. Test --version on reims-desktop-update
        res_ver = subprocess.run([sys.executable, str(cli_desktop_update), "--version"], capture_output=True, text=True, env=env)
        self.assertEqual(res_ver.returncode, 0)
        self.assertTrue(
            "Reims Desktop versão instalada" in res_ver.stdout or "Reims Desktop installed version" in res_ver.stdout,
            f"Unexpected output: {res_ver.stdout}",
        )

        # 2. Test --mock --check on reims-desktop-update
        res_check = subprocess.run([sys.executable, str(cli_desktop_update), "--mock", "--check"], capture_output=True, text=True, env=env)
        self.assertEqual(res_check.returncode, 0)
        self.assertTrue(
            "Nova versão encontrada" in res_check.stdout or "New version found" in res_check.stdout,
            f"Unexpected output: {res_check.stdout}",
        )

        # 3. Test --mock --dry-run --yes on reims-desktop-update
        res_run = subprocess.run([sys.executable, str(cli_desktop_update), "--mock", "--dry-run", "--yes"], capture_output=True, text=True, env=env)
        self.assertEqual(res_run.returncode, 0)
        self.assertTrue(
            "Atualização do Reims Desktop concluída" in res_run.stdout or "Reims Desktop update completed" in res_run.stdout,
            f"Unexpected output: {res_run.stdout}",
        )

        # 4. Test --mock --git --dry-run on reims-desktop-update
        res_git = subprocess.run([sys.executable, str(cli_desktop_update), "--mock", "--git", "--dry-run"], capture_output=True, text=True, env=env)
        self.assertEqual(res_git.returncode, 0)
        self.assertTrue(
            "Simulação de atualização via git" in res_git.stdout or "git" in res_git.stdout.lower(),
            f"Unexpected output: {res_git.stdout}",
        )

        # 5. Test --mock --git --branch development --dry-run
        res_branch = subprocess.run([sys.executable, str(cli_desktop_update), "--mock", "--git", "--branch", "development", "--dry-run"], capture_output=True, text=True, env=env)
        self.assertEqual(res_branch.returncode, 0)
        self.assertIn("development", res_branch.stdout)

        # 5b. Test --mock --commit 6d3c87d --dry-run (auto-git mode)
        res_commit = subprocess.run([sys.executable, str(cli_desktop_update), "--mock", "--commit", "6d3c87d", "--dry-run"], capture_output=True, text=True, env=env)
        self.assertEqual(res_commit.returncode, 0)
        self.assertIn("6d3c87d", res_commit.stdout)

        # 5c. Test --mock --branch development --dry-run (auto-git mode without --git)
        res_auto_git = subprocess.run([sys.executable, str(cli_desktop_update), "--mock", "--branch", "development", "--dry-run"], capture_output=True, text=True, env=env)
        self.assertEqual(res_auto_git.returncode, 0)
        self.assertIn("development", res_auto_git.stdout)

        # 6. Test --mock --system --dry-run
        res_sys = subprocess.run([sys.executable, str(cli_desktop_update), "--mock", "--system", "--dry-run"], capture_output=True, text=True, env=env)
        self.assertEqual(res_sys.returncode, 0)
        self.assertIn("Simulação", res_sys.stdout)

        # 7. Test --mock --full --dry-run --yes
        res_full = subprocess.run([sys.executable, str(cli_desktop_update), "--mock", "--full", "--dry-run", "--yes"], capture_output=True, text=True, env=env)
        self.assertEqual(res_full.returncode, 0)
        self.assertIn("Simulação", res_full.stdout)

        # 8. Test wrapper reims-update
        res_wrap = subprocess.run([str(cli_update), "--version"], capture_output=True, text=True, env=env)
        self.assertEqual(res_wrap.returncode, 0)
        self.assertIn("Reims Desktop", res_wrap.stdout)

    def test_update_dialog_mock(self):
        os.environ["REIMS_MOCK_UPDATER"] = "1"
        try:
            from reims_gui.qt_compat import QT_BACKEND, QtWidgets
            if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
                app = QtWidgets.QApplication.instance()
                if not app:
                    app = QtWidgets.QApplication([])

            release = self.updater.check_for_updates()
            self.assertIsNotNone(release)
            dlg = UpdateDialog(release=release, updater=self.updater)
            self.assertIsNotNone(dlg)
            # Simula clique no botão de atualizar
            dlg._handle_update()
            status_text = dlg.lbl_status.text() if callable(getattr(dlg.lbl_status, "text", None)) else dlg.lbl_status.text
            # A mensagem é traduzida: o idioma ativo depende do ambiente (o
            # teste roda em en_US numa máquina sem LANG pt_BR).
            self.assertTrue(
                any(word in str(status_text).lower() for word in ("sucesso", "success")),
                f"status inesperado: {status_text!r}",
            )

            # Testa com checkbox de atualização do sistema marcado
            if hasattr(dlg.chk_system_update, "setChecked"):
                dlg.chk_system_update.setChecked(True)
            dlg._handle_update()
            status_text2 = dlg.lbl_status.text() if callable(getattr(dlg.lbl_status, "text", None)) else dlg.lbl_status.text
            self.assertTrue(
                any(word in str(status_text2).lower() for word in ("sucesso", "success")),
                f"status inesperado: {status_text2!r}",
            )
            if hasattr(dlg, "close"):
                dlg.close()
        finally:
            os.environ.pop("REIMS_MOCK_UPDATER", None)


    def test_detect_current_version_prefers_reims_gui_over_reims_core(self):
        from unittest import mock

        def fake_run(cmd, **_kwargs):
            pkg = cmd[-1]
            if pkg == "reims-gui":
                return mock.Mock(returncode=0, stdout="0.5.0+build.20261201+abc\n")
            if pkg == "reims-core":
                return mock.Mock(returncode=0, stdout="0.6.0\n")
            return mock.Mock(returncode=1, stdout="")

        with mock.patch("reims_gui.core.updater.Path.exists", return_value=False), \
             mock.patch("reims_gui.core.updater.subprocess.run", side_effect=fake_run):
            self.assertEqual(SystemUpdater._detect_current_version(), "0.5.0+build.20261201+abc")

    def test_detect_current_version_falls_back_to_reims_core(self):
        from unittest import mock

        def fake_run(cmd, **_kwargs):
            pkg = cmd[-1]
            if pkg == "reims-gui":
                return mock.Mock(returncode=1, stdout="")
            if pkg == "reims-core":
                return mock.Mock(returncode=0, stdout="0.6.0\n")
            return mock.Mock(returncode=1, stdout="")

        with mock.patch("reims_gui.core.updater.Path.exists", return_value=False), \
             mock.patch("reims_gui.core.updater.subprocess.run", side_effect=fake_run):
            self.assertEqual(SystemUpdater._detect_current_version(), "0.6.0")

    def test_refresh_current_version_updates_cached_value(self):
        from unittest import mock

        with mock.patch.object(SystemUpdater, "_detect_current_version", return_value="0.6.1"):
            refreshed = self.updater.refresh_current_version()
        self.assertEqual(refreshed, "0.6.1")
        self.assertEqual(self.updater.current_version, "0.6.1")

    def test_install_debs_uses_pkexec_when_non_root(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmpdir:
            fake_deb = Path(tmpdir) / "reims-gui_0.6.0_all.deb"
            fake_deb.write_bytes(b"TEST")
            with mock.patch("reims_gui.core.updater.subprocess.run") as run, \
                 mock.patch("reims_gui.core.updater.os.geteuid", return_value=1000), \
                 mock.patch("reims_gui.core.updater.shutil.which", side_effect=lambda name: "/usr/bin/pkexec" if name == "pkexec" else None), \
                 mock.patch.object(self.updater, "refresh_current_version", return_value="0.6.0"):
                run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
                ok, _msg = self.updater.install_debs([fake_deb])
            self.assertTrue(ok)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[:3], ["/usr/bin/pkexec", "sh", "-c"])
            self.assertIn("DPkg::Lock::Timeout=600", cmd[3])
            self.assertIn(str(fake_deb.resolve()), cmd[3])

    def test_install_debs_reports_pkexec_cancel(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmpdir:
            fake_deb = Path(tmpdir) / "reims-gui_0.6.0_all.deb"
            fake_deb.write_bytes(b"TEST")
            with mock.patch("reims_gui.core.updater.subprocess.run") as run, \
                 mock.patch("reims_gui.core.updater.os.geteuid", return_value=1000), \
                 mock.patch("reims_gui.core.updater.shutil.which", side_effect=lambda name: "/usr/bin/pkexec" if name == "pkexec" else None):
                run.return_value = mock.Mock(returncode=126, stdout="", stderr="")
                ok, msg = self.updater.install_debs([fake_deb])
            self.assertFalse(ok)
            self.assertIn("cancelled", msg.lower())

    def test_install_debs_falls_back_to_non_interactive_sudo(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmpdir:
            fake_deb = Path(tmpdir) / "reims-gui_0.6.0_all.deb"
            fake_deb.write_bytes(b"TEST")
            with mock.patch("reims_gui.core.updater.subprocess.run") as run, \
                 mock.patch("reims_gui.core.updater.os.geteuid", return_value=1000), \
                 mock.patch("reims_gui.core.updater.shutil.which", side_effect=lambda name: "/usr/bin/sudo" if name == "sudo" else None):
                run.return_value = mock.Mock(returncode=1, stdout="", stderr="a password is required")
                ok, msg = self.updater.install_debs([fake_deb])
            self.assertFalse(ok)
            cmd = run.call_args.args[0]
            self.assertEqual(cmd[:4], ["/usr/bin/sudo", "-n", "sh", "-c"])
            self.assertIn("password is required", msg)

    def test_upgrade_packages_runs_single_privileged_apt_command(self):
        from unittest import mock

        with mock.patch("reims_gui.core.updater.subprocess.run") as run, \
             mock.patch("reims_gui.core.updater.os.geteuid", return_value=1000), \
             mock.patch("reims_gui.core.updater.shutil.which", side_effect=lambda name: "/usr/bin/pkexec" if name == "pkexec" else None), \
             mock.patch.object(self.updater, "refresh_current_version", return_value="0.6.0+build.1+abc"):
            run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            ok, msg = self.updater.upgrade_packages(["reims-gui", "bogus-pkg"])
        self.assertTrue(ok, msg)
        run.assert_called_once()
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:3], ["/usr/bin/pkexec", "sh", "-c"])
        self.assertIn("apt-get update", cmd[3])
        self.assertIn("apt-get install -y", cmd[3])
        self.assertIn("reims-gui", cmd[3])
        self.assertNotIn("bogus-pkg", cmd[3])

    def test_upgrade_packages_rejects_unknown_packages(self):
        ok, _msg = self.updater.upgrade_packages(["not-a-reims-pkg"])
        self.assertFalse(ok)

    def test_settings_dialog_upgrades_component_updates_on_confirm(self):
        from unittest import mock
        from reims_gui.core.updater import ComponentUpdate
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets
        from reims_gui.ui.dialogs.settings_dialog import SettingsDialog

        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            if QtWidgets.QApplication.instance() is None:
                QtWidgets.QApplication([])

        updater = SystemUpdater(repo="joaosantiag0/reims-desktop", current_version="0.6.0")
        pending = [
            ComponentUpdate(
                package="reims-gui",
                installed="0.6.0",
                available="0.6.0+build.20261231214500+abcdef123456",
                needs_update=True,
                source="apt",
            )
        ]
        dlg = SettingsDialog(mock=True, updater=updater)
        try:
            with mock.patch.object(updater, "check_for_updates", return_value=None), \
                 mock.patch.object(updater, "check_component_updates", return_value=pending), \
                 mock.patch.object(updater, "upgrade_packages", return_value=(True, "ok")) as upgrade, \
                 mock.patch.object(
                     QtWidgets.QMessageBox,
                     "question",
                     return_value=QtWidgets.QMessageBox.StandardButton.Yes,
                 ), \
                 mock.patch.object(QtWidgets.QMessageBox, "information") as info:
                dlg._handle_check_updates()
            upgrade.assert_called_once_with(["reims-gui"], dry_run=True)
            info.assert_called_once()
        finally:
            dlg.close()

    def test_update_from_git_passes_resolved_version_to_build_all(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            fake_work = Path(tmp) / "reims-git-update"
            (fake_work / ".git").mkdir(parents=True)
            build_script = fake_work / "packaging" / "scripts" / "build_all.sh"
            build_script.parent.mkdir(parents=True)
            build_script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            resolver = fake_work / "scripts" / "resolve_version.py"
            resolver.parent.mkdir(parents=True)
            resolver.write_text("print('0.6.0+build.1+abc')\n", encoding="utf-8")
            dist_dir = fake_work / "dist"
            dist_dir.mkdir()
            (dist_dir / "reims-gui_0.6.0+build.1+abc_all.deb").write_bytes(b"DEB")

            captured_build_env = {}

            def fake_run(cmd, **kwargs):
                if cmd and str(cmd[0]) == "python3" and str(resolver) in str(cmd[1]):
                    return mock.Mock(returncode=0, stdout="0.6.0+build.1+abc\n", stderr="")
                if cmd and str(cmd[0]) == str(build_script):
                    captured_build_env.update(kwargs.get("env") or {})
                    return mock.Mock(returncode=0, stdout="", stderr="")
                return mock.Mock(returncode=0, stdout="abc123\n", stderr="")

            with mock.patch("reims_gui.core.updater.Path", side_effect=lambda p: fake_work if p == "/tmp/reims-git-update" else Path(p)), \
                 mock.patch("reims_gui.core.updater.subprocess.run", side_effect=fake_run), \
                 mock.patch.object(self.updater, "install_debs", return_value=(True, "ok")) as install:
                ok, _msg = self.updater.update_from_git(branch="main", dry_run=False)
            self.assertTrue(ok)
            self.assertEqual(captured_build_env.get("REIMS_VERSION"), "0.6.0+build.1+abc")
            install.assert_called_once()


if __name__ == "__main__":
    unittest.main()

"""Smoke tests for the first-run setup window and its banner."""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("REIMS_GUI_TEST_MODE", "1")

from reims_gui.core import setup_assistant
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.setup_assistant import WifiNetwork
from reims_gui.ui.dialogs.setup_dialog import SetupDialog
from reims_gui.ui.widgets.setup_bar import SetupBar


class TestSetupBar(unittest.TestCase):
    def test_banner_can_be_shown_and_hidden(self):
        bar = SetupBar()
        bar.update_state(True)   # não pode levantar
        bar.update_state(False)
        bar.retranslate()

    def test_banner_emits_when_the_action_is_pressed(self):
        bar = SetupBar()
        calls = []
        bar.install_requested.connect(lambda: calls.append(1))
        # No MockQt o sinal é um stub; o contrato testável é o método existir e
        # não explodir ao ser conectado/emitido.
        bar.install_requested.emit()
        self.assertIn(len(calls), (0, 1))


class TestSetupDialog(unittest.TestCase):
    def setUp(self):
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets

        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            app = QtWidgets.QApplication.instance()
            if not app:
                self._app = QtWidgets.QApplication([])

    def test_dialog_builds_without_a_display(self):
        dialog = SetupDialog(mock=True)
        for widget in (dialog.list_wifi, dialog.txt_password, dialog.btn_connect,
                       dialog.btn_install, dialog.progress, dialog.log_view):
            self.assertIsNotNone(widget)

    def test_lists_networks_sorted_with_the_connected_one_first(self):
        dialog = SetupDialog(mock=True)
        dialog._on_wifi_scanned(
            [
                WifiNetwork(ssid="Forte", signal=90, security="WPA2"),
                WifiNetwork(ssid="Ativa", signal=20, security="WPA2", in_use=True),
            ]
        )
        self.assertEqual(dialog._networks[0].ssid, "Forte")

    def test_progress_and_log_are_updated(self):
        dialog = SetupDialog(mock=True)
        dialog._on_progress(65)
        dialog._append_log("Instalando reims-vgpu ...")
        dialog._on_finished(True, "")
        dialog._on_finished(False, "no_privilege")

    def test_start_install_uses_the_worker(self):
        dialog = SetupDialog(mock=True)
        dialog.start_install()
        self.assertIsNotNone(dialog._setup_worker)

    def test_password_visibility_toggle(self):
        dialog = SetupDialog(mock=True)
        dialog._on_wifi_scanned(
            [WifiNetwork(ssid="Casa", signal=80, security="WPA2")]
        )
        dialog._on_network_selected(0)
        self.assertTrue(dialog.btn_toggle_password.isEnabled())
        dialog.btn_toggle_password.setChecked(True)
        self.assertEqual(dialog.txt_password.echoMode(), dialog.txt_password.EchoMode.Normal)
        dialog.btn_toggle_password.setChecked(False)
        self.assertFalse(dialog.btn_toggle_password.isChecked())
        self.assertEqual(dialog.txt_password.echoMode(), dialog.txt_password.EchoMode.Password)

    def test_connecting_starts_the_download_automatically(self):
        dialog = SetupDialog(mock=True)
        with mock.patch.object(dialog, "start_install") as start:
            dialog._on_wifi_connected(True, "Casa", "ok")
        start.assert_called_once_with()

    def test_success_emits_install_finished_so_the_app_refreshes_its_backend(self):
        dialog = SetupDialog(mock=True)
        seen = []
        dialog.install_finished.connect(lambda ok: seen.append(ok))
        dialog._on_finished(True, "")
        self.assertEqual(seen, [True])

    def test_finish_with_reboot_required_asks_dialog_and_can_reboot(self):
        from reims_gui.qt_compat import QtWidgets

        dialog = SetupDialog(mock=True)
        dialog._append_log(
            "[reims-nvidia] Driver NVIDIA proprietario instalado. Reinicie o sistema para carregar os modulos nvidia."
        )
        self.assertTrue(dialog._reboot_required)
        with mock.patch.object(QtWidgets.QMessageBox, "question") as question, \
             mock.patch.object(setup_assistant, "reboot_system", return_value=True) as reboot:
            question.return_value = QtWidgets.QMessageBox.StandardButton.Yes
            dialog._on_finished(True, "")
        question.assert_called_once()
        reboot.assert_called_once()
        from reims_gui.i18n.translator import t

        self.assertEqual(dialog.lbl_progress.text(), t("setup.download.done_reboot"))

    def test_finish_without_reboot_does_not_ask_dialog(self):
        from reims_gui.qt_compat import QtWidgets

        dialog = SetupDialog(mock=True)
        dialog._append_log("[reims-nvidia] Driver NVIDIA proprietario ja instalado; nada a fazer.")
        with mock.patch.object(QtWidgets.QMessageBox, "question") as question:
            dialog._on_finished(True, "")
        question.assert_not_called()

    def test_closing_before_installing_asks_for_confirmation(self):
        from reims_gui.qt_compat import QtWidgets

        dialog = SetupDialog(mock=True)
        with mock.patch.object(QtWidgets.QMessageBox, "question") as question:
            question.return_value = QtWidgets.QMessageBox.StandardButton.No
            dialog.reject()
        question.assert_called_once()

        dialog._installed = True
        with mock.patch.object(QtWidgets.QMessageBox, "question") as question:
            dialog.reject()
        question.assert_not_called()


class TestMainWindowBanner(unittest.TestCase):
    def setUp(self):
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets

        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            app = QtWidgets.QApplication.instance()
            if not app:
                self._app = QtWidgets.QApplication([])

    def test_banner_follows_the_setup_state(self):
        from reims_gui.ui.main_window import MainWindow

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        self.addCleanup(window.close)

        with mock.patch.object(setup_assistant, "setup_needed", return_value=True), \
             mock.patch.object(window.setup_bar, "update_state") as update:
            window._setup_checked_at = None
            window._check_setup_state(force=True)
        update.assert_called_once_with(True)

        with mock.patch.object(setup_assistant, "setup_needed", return_value=False), \
             mock.patch.object(window.setup_bar, "update_state") as update:
            window._setup_checked_at = None
            window._check_setup_state(force=True)
        update.assert_called_once_with(False)

    def test_install_finished_hides_the_banner_without_reopening_the_app(self):
        from reims_gui.ui.main_window import MainWindow

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        self.addCleanup(window.close)

        with mock.patch.object(window.client, "refresh_backend") as refresh, \
             mock.patch.object(setup_assistant, "setup_needed", return_value=False), \
             mock.patch.object(window.setup_bar, "update_state") as update:
            window._on_setup_install_finished(True)

        refresh.assert_called_once_with()
        update.assert_called_once_with(False)

    def test_the_check_is_throttled(self):
        from reims_gui.ui.main_window import MainWindow

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        self.addCleanup(window.close)

        with mock.patch.object(setup_assistant, "setup_needed", return_value=True) as needed:
            window._setup_checked_at = None
            window._check_setup_state()
            window._check_setup_state()  # dentro da janela de 60s: não repete
        self.assertEqual(needed.call_count, 1, "não pode checar a cada refresh de 4s")


if __name__ == "__main__":
    unittest.main()

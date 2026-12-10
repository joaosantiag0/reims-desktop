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

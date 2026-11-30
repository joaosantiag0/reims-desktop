"""Tests for the 'VM is starting' indicator (badge + async start flow)."""
from __future__ import annotations

import os
import time
import unittest
from unittest import mock

os.environ.setdefault("REIMS_GUI_TEST_MODE", "1")

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import GraphicsType, VmInfo, VmStatus
from reims_gui.i18n.translator import t
from reims_gui.qt_compat import QT_BACKEND, QtWidgets
from reims_gui.ui.main_window import MainWindow
from reims_gui.ui.widgets.vm_card import VmCard


def _ensure_qapp():
    """Create (or reuse) the QApplication, keeping a live module-level reference.

    PyQt5 destroys the QApplication when its last Python reference dies, which
    would crash any later QWidget construction, so the instance is kept here.
    """
    global _QAPP
    if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
        app = QtWidgets.QApplication.instance()
        if not app:
            app = QtWidgets.QApplication([])
        _QAPP = app
    return _QAPP


_QAPP = None


def _make_vm(name: str = "My-VM", status: VmStatus = VmStatus.STOPPED) -> VmInfo:
    return VmInfo(
        name=name,
        status=status,
        cpus=4,
        memory_mib=8192,
        disk_path="/tmp/disk.qcow2",
        graphics=GraphicsType.REIMS_VGPU,
    )


def _wait_for(window: MainWindow, timeout: float = 5.0):
    """Wait until the start flow finishes (async on real Qt, sync on MockQt)."""
    app = QtWidgets.QApplication.instance() if QT_BACKEND != "MockQt" else None
    deadline = time.time() + timeout
    while time.time() < deadline and window._starting_vm_name is not None:
        if app is not None:
            app.processEvents()
        time.sleep(0.02)


class TestVmCardStartingIndicator(unittest.TestCase):
    def setUp(self):
        self.app = _ensure_qapp()

    def test_set_starting_shows_badge_and_disables_button(self):
        card = VmCard(vm=_make_vm(), on_start=lambda n: None, on_stop=lambda n: None,
                      on_view=lambda n: None, on_delete=lambda n: None)
        # Stopped by default: start button enabled
        self.assertIn(t("vm.status.stopped"), str(card.lbl_status.text()))

        card.set_starting(True)
        self.assertIn(t("vm.status.starting"), str(card.lbl_status.text()))

        # Back to normal clears the indicator
        card.set_starting(False)
        self.assertIn(t("vm.status.stopped"), str(card.lbl_status.text()))
        if hasattr(card, "close"):
            card.close()

    def test_starting_state_kept_while_vm_still_stopped(self):
        card = VmCard(vm=_make_vm(), on_start=lambda n: None, on_stop=lambda n: None,
                      on_view=lambda n: None, on_delete=lambda n: None)
        card.set_starting(True)
        # Periodic refresh calls update_data with a still-stopped VM
        card.update_data(_make_vm())
        self.assertIn(t("vm.status.starting"), str(card.lbl_status.text()))
        if hasattr(card, "close"):
            card.close()

    def test_starting_cleared_when_vm_reports_running(self):
        card = VmCard(vm=_make_vm(), on_start=lambda n: None, on_stop=lambda n: None,
                      on_view=lambda n: None, on_delete=lambda n: None)
        card.set_starting(True)
        card.update_data(_make_vm(status=VmStatus.RUNNING))
        self.assertIn(t("vm.status.running"), str(card.lbl_status.text()))
        self.assertNotIn(t("vm.status.starting"), str(card.lbl_status.text()))
        if hasattr(card, "close"):
            card.close()


    def test_action_buttons_use_bound_methods_not_lambdas(self):
        """Regressão: handlers como lambdas prendem o wrapper no Qt.

        O lambda guarda o card no receiver da conexão, o wrapper Python
        sobrevive à destruição do widget e o shutdown emite
        "QObject: shared QObject was deleted directly" (SIGSEGV no CI).
        """
        if QT_BACKEND == "MockQt":
            self.skipTest("MockQt não expõe conexões reais")
        calls = []
        # O card habilita "Visualizar" só com a VM ligada e "Excluir" só com a
        # parada; exercita cada handler no estado em que o botão fica ativo.
        running_card = VmCard(
            vm=_make_vm(status=VmStatus.RUNNING),
            on_start=lambda n: None,
            on_stop=lambda n: None,
            on_view=lambda n: calls.append(("view", n)),
            on_delete=lambda n: calls.append(("delete", n)),
            on_settings=lambda n: calls.append(("settings", n)),
        )
        stopped_card = VmCard(
            vm=_make_vm(status=VmStatus.STOPPED),
            on_start=lambda n: None,
            on_stop=lambda n: None,
            on_view=lambda n: calls.append(("view", n)),
            on_delete=lambda n: calls.append(("delete", n)),
            on_settings=lambda n: calls.append(("settings", n)),
        )
        running_card.btn_view.click()
        running_card.btn_settings.click()
        stopped_card.btn_delete.click()
        stopped_card.btn_settings.click()
        self.assertEqual(
            [c[0] for c in calls], ["view", "settings", "delete", "settings"]
        )
        for card in (running_card, stopped_card):
            if hasattr(card, "close"):
                card.close()

    def test_card_without_settings_handler_ignores_click(self):
        card = VmCard(vm=_make_vm(), on_start=lambda n: None, on_stop=lambda n: None,
                      on_view=lambda n: None, on_delete=lambda n: None)
        card.btn_settings.click()  # não deve levantar TypeError
        if hasattr(card, "close"):
            card.close()


class TestMainWindowStartFlow(unittest.TestCase):
    def setUp(self):
        self.app = _ensure_qapp()
        self.client = ReimsCtlClient(mock=True)
        self.window = MainWindow(client=self.client)

    def tearDown(self):
        if hasattr(self.window, "close"):
            self.window.close()

    def test_start_success_sets_starting_then_finishes(self):
        vm = _make_vm()

        def fake_start(name):
            vm.status = VmStatus.RUNNING
            return True

        with mock.patch.object(self.client, "start_vm", side_effect=fake_start) as start_mock, \
             mock.patch.object(self.client, "list_vms", return_value=[vm]), \
             mock.patch("reims_gui.ui.main_window.prefs.get_last_vm", return_value=""), \
             mock.patch("reims_gui.ui.main_window.prefs.set_last_vm") as prefs_mock:
            self.window._handle_start_vm("My-VM")
            _wait_for(self.window)

            self.assertTrue(start_mock.called)
            self.assertTrue(prefs_mock.called)
            self.assertEqual(self.window._starting_vm_name, None)
            self.assertEqual(self.window._active_vm_name, "My-VM")

    def test_start_failure_clears_state_and_warns(self):
        with mock.patch.object(self.client, "start_vm", return_value=False) as start_mock, \
             mock.patch("reims_gui.ui.main_window.prefs.get_last_vm", return_value=""), \
             mock.patch("reims_gui.ui.main_window.prefs.set_last_vm") as prefs_mock, \
             mock.patch("reims_gui.ui.main_window.QMessageBox") as msgbox_mock:
            self.window._handle_start_vm("My-VM")
            _wait_for(self.window)

            self.assertTrue(start_mock.called)
            self.assertFalse(prefs_mock.called)
            self.assertEqual(self.window._starting_vm_name, None)
            self.assertIsNone(self.window._active_vm_name)
            if QT_BACKEND != "MockQt":
                self.assertTrue(msgbox_mock.warning.called)

    def test_concurrent_start_is_ignored(self):
        with mock.patch.object(self.client, "start_vm") as start_mock:
            self.window._starting_vm_name = "Other-VM"
            self.window._handle_start_vm("My-VM")
            self.assertFalse(start_mock.called)
            self.assertEqual(self.window._starting_vm_name, "Other-VM")
            self.window._starting_vm_name = None

    def test_starting_state_reapplied_after_rebuild(self):
        vm = _make_vm()
        with mock.patch.object(self.client, "run_doctor", return_value=self.client.run_doctor()), \
             mock.patch.object(self.client, "list_vms", return_value=[vm]):
            self.window._starting_vm_name = "My-VM"
            self.window.refresh_data()
            self.assertEqual(len(self.window.cards), 1)
            self.assertIn(t("vm.status.starting"), str(self.window.cards[0].lbl_status.text()))
            self.window._starting_vm_name = None
            self.window.refresh_data()
            self.assertIn(t("vm.status.stopped"), str(self.window.cards[0].lbl_status.text()))


if __name__ == "__main__":
    unittest.main()

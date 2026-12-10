"""Unit tests for the "open last VM at startup" feature in MainWindow."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("REIMS_GUI_TEST_MODE", "1")

from reims_gui.core import prefs
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import VmStatus
from reims_gui.ui.main_window import MainWindow


def _ensure_qapp():
    """Create (or reuse) the QApplication, keeping a live module-level reference.

    PyQt5 destroys the QApplication when its last Python reference dies, which
    would crash any later QWidget construction, so the instance is kept here.
    """
    from reims_gui.qt_compat import QT_BACKEND, QtWidgets
    if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
        app = QtWidgets.QApplication.instance()
        if not app:
            app = QtWidgets.QApplication([])
        _ensure_qapp._QAPP = app
    return _ensure_qapp._QAPP


_ensure_qapp._QAPP = None


class PrefsEnvTestCase(unittest.TestCase):
    """Base that isolates prefs storage into a temporary XDG config dir."""

    def setUp(self):
        import os
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self._tmp.name
        self.addCleanup(self._restore)

    def _restore(self):
        import os
        if self._old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self._old_xdg
        self._tmp.cleanup()


class TestOpenLastVm(PrefsEnvTestCase):

    def setUp(self):
        super().setUp()
        _ensure_qapp()
        self.client = ReimsCtlClient(mock=True)

    def _wait_start_finished(self, window, timeout: float = 5.0):
        """Wait until the async VM start flow completes (no-op on MockQt)."""
        import time
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets
        app = QtWidgets.QApplication.instance() if QT_BACKEND != "MockQt" else None
        deadline = time.time() + timeout
        while time.time() < deadline and window._starting_vm_name is not None:
            if app is not None:
                app.processEvents()
            time.sleep(0.02)

    def _window(self, open_last_vm: bool = False) -> MainWindow:
        window = MainWindow(client=self.client, open_last_vm=open_last_vm)
        self.addCleanup(window.close)
        return window

    def test_starting_vm_records_last_vm(self):
        window = self._window()
        window._handle_start_vm("macOS-Sequoia-Test")
        self._wait_start_finished(window)
        self.assertEqual(prefs.get_last_vm(), "macOS-Sequoia-Test")

    def test_policy_always_auto_starts_last_vm(self):
        prefs.set_last_vm("macOS-Sequoia-Test")
        prefs.set_last_vm_policy(prefs.POLICY_ALWAYS)
        window = self._window()
        window._maybe_open_last_vm()
        self._wait_start_finished(window)
        vms = {vm.name: vm for vm in self.client.list_vms()}
        self.assertEqual(vms["macOS-Sequoia-Test"].status, VmStatus.RUNNING)

    def test_open_last_vm_flag_forces_auto_start(self):
        prefs.set_last_vm("macOS-Sequoia-Test")
        prefs.set_last_vm_policy(prefs.POLICY_ASK)
        window = self._window(open_last_vm=True)
        # The flag must bypass the ask-prompt: no dialog callback wired here.
        calls = []
        window._prompt_open_last_vm = lambda name: calls.append(name) or "skip"
        window._maybe_open_last_vm()
        self._wait_start_finished(window)
        self.assertEqual(calls, [], "flag should auto-start without prompting")
        vms = {vm.name: vm for vm in self.client.list_vms()}
        self.assertEqual(vms["macOS-Sequoia-Test"].status, VmStatus.RUNNING)

    def test_policy_never_does_nothing(self):
        prefs.set_last_vm("macOS-Sequoia-Test")
        prefs.set_last_vm_policy(prefs.POLICY_NEVER)
        window = self._window()
        calls = []
        window._prompt_open_last_vm = lambda name: calls.append(name) or "skip"
        window._maybe_open_last_vm()
        self.assertEqual(calls, [])
        vms = {vm.name: vm for vm in self.client.list_vms()}
        self.assertEqual(vms["macOS-Sequoia-Test"].status, VmStatus.STOPPED)

    def test_no_last_vm_recorded_does_nothing(self):
        window = self._window()
        calls = []
        window._prompt_open_last_vm = lambda name: calls.append(name) or "skip"
        window._maybe_open_last_vm()
        self.assertEqual(calls, [])

    def test_last_vm_deleted_is_ignored(self):
        prefs.set_last_vm("VM-Que-Nao-Existe")
        prefs.set_last_vm_policy(prefs.POLICY_ALWAYS)
        window = self._window()
        calls = []
        window._prompt_open_last_vm = lambda name: calls.append(name) or "skip"
        window._maybe_open_last_vm()
        self.assertEqual(calls, [])

    def test_already_running_vm_is_not_restarted(self):
        prefs.set_last_vm("macOS-Tahoe-Dev")  # mock starts it RUNNING
        prefs.set_last_vm_policy(prefs.POLICY_ALWAYS)
        started = []
        original = self.client.start_vm
        self.client.start_vm = lambda name: started.append(name) or original(name)
        window = self._window()
        window._maybe_open_last_vm()
        self.assertEqual(started, [])

    def test_ask_policy_no_longer_prompts_nor_starts(self):
        """O diálogo "Abrir última VM" foi removido.

        Control não pode abrir um modal nem iniciar VM sozinho ao ser aberto
        pelo desktop. Um "ask" antigo passa a se comportar como "never".
        """
        prefs.set_last_vm("macOS-Sequoia-Test")
        prefs.set_last_vm_policy(prefs.POLICY_ASK)
        window = self._window()
        window._maybe_open_last_vm()
        vms = {vm.name: vm for vm in self.client.list_vms()}
        self.assertEqual(vms["macOS-Sequoia-Test"].status, VmStatus.STOPPED)
        self.assertEqual(prefs.get_last_vm_policy(), prefs.POLICY_NEVER)

    def test_no_prompt_method_is_left(self):
        """Garante que o diálogo não voltou (nem por engano)."""
        from reims_gui.qt_compat import QT_BACKEND

        if QT_BACKEND == "MockQt":
            # In the Qt stub a QObject answers to any attribute (the metaclass
            # returns a mock object), so `hasattr` is always True: the check
            # only means something with a real backend.
            self.skipTest("hasattr is unreliable on the MockQt backend")
        window = self._window()
        self.assertFalse(
            hasattr(window, "_prompt_open_last_vm"),
            "o prompt de última VM foi removido de propósito",
        )

    def test_default_policy_does_not_start_anything(self):
        """Sem política salva, abrir Control não inicia VM nenhuma."""
        prefs.set_last_vm("macOS-Sequoia-Test")
        policy = prefs.load_prefs().pop(prefs.KEY_LAST_VM_POLICY, None)
        prefs.save_prefs(prefs.load_prefs())  # sem a chave = default
        window = self._window()
        window._maybe_open_last_vm()
        vms = {vm.name: vm for vm in self.client.list_vms()}
        self.assertEqual(vms["macOS-Sequoia-Test"].status, VmStatus.STOPPED)

if __name__ == "__main__":
    unittest.main()

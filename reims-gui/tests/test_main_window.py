"""Unit tests for MainWindow and UI initialization."""
from __future__ import annotations

import unittest
from pathlib import Path
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.ui.main_window import MainWindow


class TestMainWindow(unittest.TestCase):

    def test_main_window_init_and_icon(self):
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets
        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            app = QtWidgets.QApplication.instance()
            if not app:
                app = QtWidgets.QApplication([])

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        self.assertIsNotNone(window)
        title = window.windowTitle() if callable(getattr(window, "windowTitle", None)) else window.windowTitle
        self.assertIn("Reims", str(title))
        if hasattr(window, "close"):
            window.close()

        icon_path = Path(__file__).resolve().parent.parent / "src" / "reims_gui" / "assets" / "reims-logo.png"
        self.assertTrue(icon_path.exists(), "reims-logo.png asset must exist in reims_gui/assets")

    def test_refresh_data_resumes_desktop_when_active_vm_exits(self):
        from unittest import mock
        from reims_gui.core.models import VmInfo, VmStatus, GraphicsType
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets
        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            app = QtWidgets.QApplication.instance()
            if not app:
                app = QtWidgets.QApplication([])

        client = ReimsCtlClient(mock=True)
        client.mock = False
        window = MainWindow(client=client)
        window._active_vm_name = "My-VM"
        stopped_vm = VmInfo(
            name="My-VM",
            status=VmStatus.STOPPED,
            cpus=4,
            memory_mib=8192,
            disk_path="/tmp/disk.qcow2",
            graphics=GraphicsType.REIMS_VGPU,
        )
        with mock.patch.object(client, "run_doctor", return_value=ReimsCtlClient(mock=True).run_doctor()), \
             mock.patch.object(client, "list_vms", return_value=[stopped_vm]), \
             mock.patch("reims_gui.core.ctl_client.resume_desktop_after_vm") as resume_mock:
            window.refresh_data()
            import time
            deadline = time.time() + 2
            while time.time() < deadline and not resume_mock.called:
                time.sleep(0.02)
            self.assertTrue(resume_mock.called)
            self.assertIsNone(window._active_vm_name)
        if hasattr(window, "close"):
            window.close()

    def test_vm_settings_dialog_roundtrip(self):
        from reims_gui.ui.dialogs.vm_settings_dialog import VmSettingsDialog
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets
        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            app = QtWidgets.QApplication.instance()
            if not app:
                app = QtWidgets.QApplication([])

        client = ReimsCtlClient(mock=True)
        settings = client.get_vm_settings("macOS-Tahoe-Dev")
        dlg = VmSettingsDialog(
            vm_name="macOS-Tahoe-Dev",
            settings=settings,
            available_gpus=client.list_gpus(),
            client=client,
        )
        result = dlg.get_settings()
        self.assertEqual(result.cpus, settings.cpus)
        self.assertEqual(result.displays, settings.displays)
        if hasattr(dlg, "close"):
            dlg.close()

    def test_new_vm_dialog_advanced_accordion_toggle(self):
        from reims_gui.ui.dialogs.new_vm_dialog import NewVmDialog
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets
        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            app = QtWidgets.QApplication.instance()
            if not app:
                app = QtWidgets.QApplication([])

        client = ReimsCtlClient(mock=True)
        dlg = NewVmDialog(available_gpus=client.list_gpus())
        self.assertFalse(dlg._advanced_open)
        dlg._toggle_advanced()
        self.assertTrue(dlg._advanced_open)
        dlg._toggle_advanced()
        self.assertFalse(dlg._advanced_open)
        if hasattr(dlg, "close"):
            dlg.close()


if __name__ == "__main__":
    unittest.main()

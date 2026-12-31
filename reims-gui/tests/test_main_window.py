"""Unit tests for MainWindow and UI initialization."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("REIMS_GUI_TEST_MODE", "1")

from pathlib import Path
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.ui.main_window import MainWindow

_ENSURE_QAPP = {"app": None}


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
        _ENSURE_QAPP["app"] = app
    return _ENSURE_QAPP["app"]


class TestMainWindow(unittest.TestCase):

    def test_main_window_init_and_icon(self):
        from reims_gui.qt_compat import QT_BACKEND
        _ensure_qapp()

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
        _ensure_qapp()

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
             mock.patch("reims_gui.ui.main_window.desktop_vm_mode_status", return_value="suspended"), \
             mock.patch("reims_gui.ui.main_window.ensure_desktop_restored") as resume_mock:
            window.refresh_data()
            import time
            deadline = time.time() + 2
            while time.time() < deadline and not resume_mock.called:
                time.sleep(0.02)
            self.assertTrue(resume_mock.called)
            self.assertIsNone(window._active_vm_name)
        if hasattr(window, "close"):
            window.close()

    def test_refresh_data_restores_desktop_when_suspended_without_vm(self):
        """Safety net: no VM running but VM mode left the desktop suspended."""
        from unittest import mock
        _ensure_qapp()

        client = ReimsCtlClient(mock=True)
        client.mock = False
        window = MainWindow(client=client)
        with mock.patch.object(client, "run_doctor", return_value=ReimsCtlClient(mock=True).run_doctor()), \
             mock.patch.object(client, "list_vms", return_value=[]), \
             mock.patch("reims_gui.ui.main_window.desktop_vm_mode_status",
                        return_value="suspended") as status_mock, \
             mock.patch("reims_gui.ui.main_window.ensure_desktop_restored") as ensure_mock:
            window.refresh_data()
            import time
            deadline = time.time() + 2
            while time.time() < deadline and not ensure_mock.called:
                time.sleep(0.02)
            self.assertTrue(ensure_mock.called)
            self.assertTrue(status_mock.called)
        if hasattr(window, "close"):
            window.close()

    def test_restore_desktop_button_hidden_when_running(self):
        from unittest import mock
        _ensure_qapp()

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        with mock.patch.object(client, "run_doctor", return_value=ReimsCtlClient(mock=True).run_doctor()), \
             mock.patch.object(client, "list_vms", return_value=[]), \
             mock.patch("reims_gui.ui.main_window.desktop_vm_mode_status",
                        return_value="running"):
            window.refresh_data()
            # MockQt's isVisible() is a truthy stub, so assert the decision state.
            self.assertFalse(window._desktop_button_visible)
        if hasattr(window, "close"):
            window.close()

    def test_restore_desktop_button_shown_when_suspended(self):
        from unittest import mock
        _ensure_qapp()

        # A real backend leaves the desktop suspended when it cannot restore it;
        # the button must be visible so the user can retry by hand.
        client = ReimsCtlClient(mock=True)
        client.mock = False
        window = MainWindow(client=client)
        with mock.patch.object(client, "run_doctor", return_value=ReimsCtlClient(mock=True).run_doctor()), \
             mock.patch.object(client, "list_vms", return_value=[]), \
             mock.patch("reims_gui.ui.main_window.desktop_vm_mode_status",
                        return_value="suspended"), \
             mock.patch("reims_gui.ui.main_window.ensure_desktop_restored",
                        return_value=False):
            window.refresh_data()
            import time
            deadline = time.time() + 2
            while time.time() < deadline and window._desktop_check_running:
                time.sleep(0.02)
            self.assertTrue(window._desktop_button_visible)
        if hasattr(window, "close"):
            window.close()

    def test_handle_restore_desktop_reports_unavailable(self):
        from unittest import mock
        _ensure_qapp()

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        with mock.patch("reims_gui.ui.main_window.desktop_vm_mode_status",
                        return_value="unavailable"), \
             mock.patch("reims_gui.ui.main_window.QMessageBox") as box:
            window._handle_restore_desktop()
            self.assertTrue(box.information.called)
        if hasattr(window, "close"):
            window.close()

    def test_vm_settings_dialog_roundtrip(self):
        from reims_gui.ui.dialogs.vm_settings_dialog import VmSettingsDialog
        _ensure_qapp()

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

    def test_new_vm_dialog_opens_as_wizard(self):
        from reims_gui.ui.dialogs.new_vm_dialog import NewVmDialog
        _ensure_qapp()

        client = ReimsCtlClient(mock=True)
        dlg = NewVmDialog(
            available_gpus=client.list_gpus(),
            host_ram_gb=32,
            host_cpus=16,
            free_disk_gb=512,
            client=client,
        )
        self.assertEqual(dlg.current_step, NewVmDialog.STEP_SYSTEM)
        dlg._handle_next()
        self.assertEqual(dlg.current_step, NewVmDialog.STEP_HARDWARE)
        dlg.go_to_step(NewVmDialog.STEP_REVIEW)
        self.assertIn("macOS-Tahoe", dlg.lbl_review.text())
        if hasattr(dlg, "close"):
            dlg.close()

    def test_usb_panel_is_available_on_main_screen(self):
        _ensure_qapp()

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        self.assertTrue(hasattr(window, "usb_panel"))
        self.assertGreaterEqual(len(window.usb_panel._devices), 1)
        self.assertIsNotNone(window.usb_panel._selected_vm)

        device = window.usb_panel._devices[0]
        window.usb_panel._handle_toggle()
        refreshed = client.list_usb_devices(window.usb_panel._selected_vm)
        toggled = next(d for d in refreshed if d["id"] == device["id"])
        self.assertTrue(toggled["attached"])
        window.usb_panel._handle_toggle()
        refreshed = client.list_usb_devices(window.usb_panel._selected_vm)
        toggled = next(d for d in refreshed if d["id"] == device["id"])
        self.assertFalse(toggled["attached"])
        if hasattr(window, "close"):
            window.close()

    def test_doctor_warning_formats_failing_items_and_deduplicates(self):
        from unittest import mock
        from reims_gui.core.models import DoctorHealth
        _ensure_qapp()

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)

        bad_health = DoctorHealth(
            kvm_ok=True,
            udmabuf_ok=False,
            udmabuf_details="/dev/udmabuf: not openable",
            vulkan_ok=True,
            qemu_ok=True,
            all_ok=False,
        )
        msg = window._format_doctor_warning(bad_health)
        self.assertIn("/dev/udmabuf: not openable", msg)
        self.assertIn("udmabuf", msg)

        with mock.patch.dict("os.environ", {"REIMS_GUI_TEST_MODE": ""}, clear=False), \
             mock.patch("reims_gui.ui.main_window.QT_BACKEND", "PySide6"), \
             mock.patch("reims_gui.ui.main_window.QTimer.singleShot") as timer_mock:
            window._maybe_warn_doctor_health(bad_health)
            window._maybe_warn_doctor_health(bad_health)
            self.assertEqual(timer_mock.call_count, 1)

            good_health = DoctorHealth(all_ok=True)
            window._maybe_warn_doctor_health(good_health)
            self.assertIsNone(window._warned_doctor_issues)

            window._maybe_warn_doctor_health(bad_health)
            self.assertEqual(timer_mock.call_count, 2)

        if hasattr(window, "close"):
            window.close()

    def test_start_vm_warns_and_blocks_when_doctor_fails(self):
        from unittest import mock
        from reims_gui.core.models import DoctorHealth
        _ensure_qapp()

        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        window._last_health = DoctorHealth(
            kvm_ok=True,
            udmabuf_ok=False,
            udmabuf_details="/dev/udmabuf: not openable",
            vulkan_ok=True,
            qemu_ok=True,
            all_ok=False,
        )

        with mock.patch.object(window, "_show_doctor_warning") as warn_mock, \
             mock.patch.object(client, "start_vm") as start_mock:
            window._handle_start_vm("macOS-Sequoia-Test")
            warn_mock.assert_called_once_with(window._last_health)
            start_mock.assert_not_called()

        if hasattr(window, "close"):
            window.close()


if __name__ == "__main__":
    unittest.main()

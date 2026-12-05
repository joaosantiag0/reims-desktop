"""Tests for the doctor repair logic and its dialog."""
from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("REIMS_GUI_TEST_MODE", "1")

from reims_gui.core.doctor_repair import (
    build_repair_script,
    failing_items,
    run_doctor_repair,
    unfixable_items,
)
from reims_gui.core.models import DoctorHealth


def _health(**overrides) -> DoctorHealth:
    base = dict(
        kvm_ok=True,
        udmabuf_ok=True,
        vulkan_ok=True,
        qemu_ok=True,
        kernel_ok=True,
        all_ok=True,
    )
    base.update(overrides)
    base["all_ok"] = all(
        base[k] for k in ("kvm_ok", "udmabuf_ok", "vulkan_ok", "qemu_ok", "kernel_ok")
    )
    return DoctorHealth(**base)


class TestFailingItems(unittest.TestCase):
    def test_lists_only_failing_checks(self) -> None:
        health = _health(udmabuf_ok=False, qemu_ok=False)
        self.assertEqual(failing_items(health), ["udmabuf", "qemu"])

    def test_all_ok_has_no_failing_items(self) -> None:
        self.assertEqual(failing_items(_health()), [])

    def test_vulkan_is_reported_as_unfixable(self) -> None:
        self.assertEqual(unfixable_items(_health(vulkan_ok=False)), ["vulkan"])
        self.assertEqual(unfixable_items(_health()), [])

    def test_old_kernel_is_reported_as_failing(self) -> None:
        self.assertEqual(failing_items(_health(kernel_ok=False)), ["kernel"])
        self.assertNotIn("kernel", unfixable_items(_health(kernel_ok=False)))


class TestBuildRepairScript(unittest.TestCase):
    def test_only_touches_failing_components(self) -> None:
        script = build_repair_script(_health(udmabuf_ok=False))
        self.assertIn("modprobe udmabuf", script)
        # Healthy components must not be touched.
        self.assertNotIn("reims-firstboot-setup", script)
        self.assertNotIn("usermod", script)

    def test_qemu_runs_firstboot_with_force(self) -> None:
        script = build_repair_script(_health(qemu_ok=False))
        self.assertIn("REIMS_FORCE=1 /usr/bin/reims-firstboot-setup", script)

    def test_kvm_adds_human_users_to_group(self) -> None:
        script = build_repair_script(_health(kvm_ok=False))
        self.assertIn("modprobe kvm", script)
        self.assertIn("usermod -aG kvm", script)

    def test_always_emits_a_banner(self) -> None:
        script = build_repair_script(_health(udmabuf_ok=False))
        self.assertIn("reparo do host", script)
        self.assertIn("reparo concluido", script)

    def test_kernel_repair_runs_the_kernel_installer(self) -> None:
        script = build_repair_script(_health(kernel_ok=False))
        self.assertIn("/usr/bin/reims-install-kernel", script)
        # Instalar kernel exige reiniciar; o script precisa avisar.
        self.assertIn("reinicie", script)

    def test_kernel_repair_is_skipped_when_kernel_is_ok(self) -> None:
        script = build_repair_script(_health(udmabuf_ok=False))
        self.assertNotIn("reims-install-kernel", script)


class TestRunDoctorRepair(unittest.TestCase):
    def test_mock_mode_does_not_execute_anything(self) -> None:
        with mock.patch("subprocess.run") as run_mock:
            result = run_doctor_repair(_health(qemu_ok=False), mock=True)
        self.assertTrue(result.ok)
        run_mock.assert_not_called()

    def test_env_mock_disables_execution(self) -> None:
        with mock.patch.dict("os.environ", {"REIMS_MOCK_DOCTOR_REPAIR": "1"}), \
             mock.patch("subprocess.run") as run_mock:
            result = run_doctor_repair(_health(udmabuf_ok=False))
        self.assertTrue(result.ok)
        run_mock.assert_not_called()

    def test_reports_failure_without_privilege(self) -> None:
        with mock.patch("os.geteuid", return_value=1000), \
             mock.patch("shutil.which", return_value=None):
            result = run_doctor_repair(_health(qemu_ok=False))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "no_privilege")

    def test_runs_script_when_privileged(self) -> None:
        completed = mock.Mock(returncode=0, stdout="done", stderr="")
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch("subprocess.run", return_value=completed) as run_mock:
            result = run_doctor_repair(_health(qemu_ok=False))
        self.assertTrue(result.ok)
        self.assertEqual(result.log, "done")
        # root: no elevation prefix, the script is the only argv element.
        args = run_mock.call_args[0][0]
        self.assertEqual(len(args), 1)
        self.assertIn("REIMS_FORCE=1", args[0])

    def test_propagates_script_failure(self) -> None:
        completed = mock.Mock(returncode=1, stdout="", stderr="boom")
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch("subprocess.run", return_value=completed):
            result = run_doctor_repair(_health(udmabuf_ok=False))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "failed")
        self.assertIn("boom", result.log)

    def test_cancelled_polkit_prompt_maps_to_no_privilege(self) -> None:
        completed = mock.Mock(returncode=126, stdout="", stderr="dismissed")
        with mock.patch("os.geteuid", return_value=0), \
             mock.patch("subprocess.run", return_value=completed):
            result = run_doctor_repair(_health(udmabuf_ok=False))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "no_privilege")

    def test_healthy_host_is_a_noop(self) -> None:
        with mock.patch("subprocess.run") as run_mock:
            result = run_doctor_repair(_health())
        self.assertTrue(result.ok)
        run_mock.assert_not_called()


class TestDoctorRepairDialog(unittest.TestCase):
    def _ensure_qapp(self):
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets
        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            if not QtWidgets.QApplication.instance():
                QtWidgets.QApplication([])

    def test_dialog_offers_fix_button_for_fixable_items(self) -> None:
        self._ensure_qapp()
        from reims_gui.ui.dialogs.doctor_repair_dialog import DoctorRepairDialog

        dialog = DoctorRepairDialog(_health(udmabuf_ok=False))
        self.assertTrue(hasattr(dialog, "btn_fix"))
        self.assertTrue(dialog._failing)
        self.assertFalse(dialog.repaired)
        if hasattr(dialog, "close"):
            dialog.close()

    def test_clicking_fix_marks_repaired_in_mock_mode(self) -> None:
        self._ensure_qapp()
        from reims_gui.ui.dialogs.doctor_repair_dialog import DoctorRepairDialog

        dialog = DoctorRepairDialog(_health(qemu_ok=False))
        with mock.patch.dict("os.environ", {"REIMS_MOCK_DOCTOR_REPAIR": "1"}):
            dialog._on_fix_clicked()
        self.assertTrue(dialog.repaired)
        if hasattr(dialog, "close"):
            dialog.close()

    def test_vulkan_only_hides_fix_button(self) -> None:
        self._ensure_qapp()
        from reims_gui.ui.dialogs.doctor_repair_dialog import DoctorRepairDialog

        dialog = DoctorRepairDialog(_health(vulkan_ok=False))
        self.assertEqual(dialog._unfixable, ["vulkan"])
        if hasattr(dialog, "close"):
            dialog.close()

    def test_kernel_repair_asks_for_reboot_instead_of_closing(self) -> None:
        """Instalar kernel só vale após reiniciar: o diálogo deve avisar e
        continuar aberto em vez de fechar como se já estivesse resolvido."""
        self._ensure_qapp()
        from reims_gui.ui.dialogs.doctor_repair_dialog import DoctorRepairDialog

        dialog = DoctorRepairDialog(_health(kernel_ok=False))
        with mock.patch.dict("os.environ", {"REIMS_MOCK_DOCTOR_REPAIR": "1"}):
            dialog._on_fix_clicked()
        self.assertTrue(dialog.repaired)
        self.assertTrue(dialog.reboot_needed)
        if hasattr(dialog, "close"):
            dialog.close()

    def test_non_kernel_repair_closes_immediately(self) -> None:
        self._ensure_qapp()
        from reims_gui.ui.dialogs.doctor_repair_dialog import DoctorRepairDialog

        dialog = DoctorRepairDialog(_health(udmabuf_ok=False))
        with mock.patch.dict("os.environ", {"REIMS_MOCK_DOCTOR_REPAIR": "1"}):
            dialog._on_fix_clicked()
        self.assertTrue(dialog.repaired)
        self.assertFalse(dialog.reboot_needed)
        if hasattr(dialog, "close"):
            dialog.close()


class TestMainWindowUsesRepairDialog(unittest.TestCase):
    def test_show_doctor_warning_opens_repair_dialog_and_refreshes(self) -> None:
        from reims_gui.qt_compat import QT_BACKEND
        if QT_BACKEND == "MockQt":
            self.skipTest("MockQt não constrói diálogos")
        from reims_gui.core.ctl_client import ReimsCtlClient
        from reims_gui.ui.main_window import MainWindow

        if not hasattr(__import__("reims_gui.qt_compat", fromlist=["QtWidgets"]).QtWidgets, "QApplication"):
            self.skipTest("sem QApplication")
        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)

        health = _health(udmabuf_ok=False)
        with mock.patch(
            "reims_gui.ui.main_window.DoctorRepairDialog"
        ) as dialog_cls, \
             mock.patch.object(window, "refresh_data") as refresh_mock:
            dialog_cls.return_value.repaired = True
            window._show_doctor_warning(health)
        dialog_cls.assert_called_once()
        refresh_mock.assert_called_once()
        if hasattr(window, "close"):
            window.close()

    def test_show_doctor_warning_does_not_refresh_when_not_repaired(self) -> None:
        from reims_gui.qt_compat import QT_BACKEND
        if QT_BACKEND == "MockQt":
            self.skipTest("MockQt não constrói diálogos")
        from reims_gui.core.ctl_client import ReimsCtlClient
        from reims_gui.ui.main_window import MainWindow

        if not hasattr(__import__("reims_gui.qt_compat", fromlist=["QtWidgets"]).QtWidgets, "QApplication"):
            self.skipTest("sem QApplication")
        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)

        with mock.patch("reims_gui.ui.main_window.DoctorRepairDialog") as dialog_cls, \
             mock.patch.object(window, "refresh_data") as refresh_mock:
            dialog_cls.return_value.repaired = False
            window._show_doctor_warning(_health(udmabuf_ok=False))
        refresh_mock.assert_not_called()
        if hasattr(window, "close"):
            window.close()

    def test_repair_with_unfixable_leftover_does_not_reopen_dialog(self) -> None:
        """Depois do reparo, um item não corrigível (Vulkan) não deve reabrir
        o diálogo imediatamente — o usuário acabou de vê-lo."""
        from reims_gui.qt_compat import QT_BACKEND
        if QT_BACKEND == "MockQt":
            self.skipTest("MockQt não constrói diálogos")
        from reims_gui.core.ctl_client import ReimsCtlClient
        from reims_gui.ui.main_window import MainWindow

        if not hasattr(__import__("reims_gui.qt_compat", fromlist=["QtWidgets"]).QtWidgets, "QApplication"):
            self.skipTest("sem QApplication")
        client = ReimsCtlClient(mock=True)
        window = MainWindow(client=client)
        window._warned_doctor_issues = None

        leftover = _health(vulkan_ok=False)
        with mock.patch("reims_gui.ui.main_window.DoctorRepairDialog") as dialog_cls, \
             mock.patch.object(client, "run_doctor", return_value=leftover), \
             mock.patch.object(client, "list_vms", return_value=[]), \
             mock.patch("reims_gui.ui.main_window.QTimer.singleShot") as timer_mock:
            dialog_cls.return_value.repaired = True
            window._show_doctor_warning(_health(udmabuf_ok=False, vulkan_ok=False))

        # refresh_data ran, but no new doctor warning was scheduled.
        timer_mock.assert_not_called()
        self.assertEqual(window._warned_doctor_issues, ("vulkan",))
        if hasattr(window, "close"):
            window.close()


if __name__ == "__main__":
    unittest.main()

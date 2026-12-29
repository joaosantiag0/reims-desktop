"""Unit tests for VM creation dialog, progress reporting, and worker thread."""
from __future__ import annotations

import unittest
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import GpuDevice, NewVmRequest
from reims_gui.qt_compat import QT_BACKEND, QtWidgets
from reims_gui.ui.dialogs.new_vm_dialog import (
    NewVmDialog,
    compute_cpu_bounds,
    compute_disk_bounds_gb,
    compute_ram_bounds_gb,
    format_mib,
    parse_capacity_gb,
    parse_capacity_mib,
)
from reims_gui.ui.dialogs.vm_creation_dialog import VmCreationDialog, VmCreationWorker


class TestVmCreation(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            app = QtWidgets.QApplication.instance()
            if not app:
                cls.app = QtWidgets.QApplication([])
            else:
                cls.app = app
        else:
            cls.app = None

    def test_client_create_vm_with_progress(self):
        client = ReimsCtlClient(mock=True)
        req = NewVmRequest(
            name="macOS-Progress-Test",
            macos_release="tahoe",
            cpus=6,
            memory_mib=16384,
            disk_size_gb=100,
            gpu=GpuDevice(name="NVIDIA RTX 3060", vendor_id=0x10DE, device_id=0x2520),
        )

        progress_events = []

        def callback(pct: int, msg: str, log: str):
            progress_events.append((pct, msg, log))

        success = client.create_vm(req, progress_callback=callback)
        self.assertTrue(success)
        self.assertGreaterEqual(len(progress_events), 4)

        # Check milestones: 25%, 50%, 75%, 100%
        percentages = [p[0] for p in progress_events]
        self.assertIn(25, percentages)
        self.assertIn(50, percentages)
        self.assertIn(75, percentages)
        self.assertIn(100, percentages)

        # Verify VM is in list
        vms = client.list_vms()
        created_vm = next((v for v in vms if v.name == "macOS-Progress-Test"), None)
        self.assertIsNotNone(created_vm)
        self.assertEqual(created_vm.cpus, 6)
        self.assertEqual(created_vm.disk_size_gb, 100.0)

    def test_vm_creation_dialog_mock_execution(self):
        import time

        client = ReimsCtlClient(mock=True)
        req = NewVmRequest(
            name="macOS-Dialog-Test",
            macos_release="sequoia",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=80,
            gpu=None,
        )

        dlg = VmCreationDialog(req=req, client=client)
        self.assertIsNotNone(dlg)

        # Com backend Qt real, o worker roda em QThread assíncrono: processa
        # o event loop até o worker terminar (MockQt executa síncrono)
        app = QtWidgets.QApplication.instance() if QT_BACKEND != "MockQt" else None
        if app is not None and hasattr(dlg, "worker"):
            dlg.worker.wait(5000)
            for _ in range(100):
                if dlg.success:
                    break
                app.processEvents()
                time.sleep(0.02)

        # In mock mode, worker runs immediately and sets success=True
        self.assertTrue(dlg.success)
        if hasattr(dlg.progress_bar, "value"):
            val = dlg.progress_bar.value() if callable(dlg.progress_bar.value) else dlg.progress_bar.value
            self.assertEqual(int(val), 100)

        # Verify text log contains entries
        if hasattr(dlg.txt_logs, "toPlainText"):
            log_text = dlg.txt_logs.toPlainText()
            self.assertIn("macOS-Dialog-Test", log_text)

        # Verify dialog accept
        if hasattr(dlg, "accept"):
            dlg.accept()

    def test_creation_dialog_attaches_selected_usb_devices(self):
        import time

        client = ReimsCtlClient(mock=True)
        usb_id = client.list_usb_devices()[0]["id"]
        req = NewVmRequest(
            name="macOS-USB-Test",
            macos_release="tahoe",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=80,
            usb_devices=[usb_id],
        )
        dlg = VmCreationDialog(req=req, client=client)
        app = QtWidgets.QApplication.instance() if QT_BACKEND != "MockQt" else None
        if app is not None and hasattr(dlg, "worker"):
            dlg.worker.wait(5000)
            for _ in range(100):
                if dlg.success:
                    break
                app.processEvents()
                time.sleep(0.02)
        self.assertTrue(dlg.success)
        attached = {d["id"]: d["attached"] for d in client.list_usb_devices(req.name)}
        self.assertTrue(attached[usb_id])
        if hasattr(dlg, "close"):
            dlg.close()

    def test_compute_ram_bounds_prevents_oom(self):
        # 15 GiB host (e.g. 16 GB laptop): must not default to 16 GB or allow >= 15 GB
        min_gb, max_gb, default_gb = compute_ram_bounds_gb(15.3)
        self.assertEqual(min_gb, 4)
        self.assertEqual(max_gb, 12)
        self.assertEqual(default_gb, 8)

        # 32 GiB host: allows up to 29 GB, defaults to 16 GB
        self.assertEqual(compute_ram_bounds_gb(32.0), (4, 29, 16))

        # 64 GiB host: the real installed RAM is the limit (no artificial 32 GB cap)
        self.assertEqual(compute_ram_bounds_gb(64.0), (4, 61, 16))

        # Small 8 GiB host: clamps safely to 4 GB
        self.assertEqual(compute_ram_bounds_gb(7.8), (4, 4, 4))

        # Unknown host RAM: safe 8 GB fallback
        self.assertEqual(compute_ram_bounds_gb(None), (4, 32, 8))

    def test_compute_cpu_bounds_uses_real_host_count(self):
        self.assertEqual(compute_cpu_bounds(24), (2, 24, 6))
        self.assertEqual(compute_cpu_bounds(4), (2, 4, 4))
        self.assertEqual(compute_cpu_bounds(1), (1, 1, 1))
        self.assertEqual(compute_cpu_bounds(None), (2, 16, 6))

    def test_compute_disk_bounds_uses_real_free_space(self):
        self.assertEqual(compute_disk_bounds_gb(512.4), (40, 512, 100))
        self.assertEqual(compute_disk_bounds_gb(64.8), (40, 64, 64))
        self.assertEqual(compute_disk_bounds_gb(20.0), (20, 20, 20))
        self.assertEqual(compute_disk_bounds_gb(None), (40, 1024, 100))

    def test_parse_capacity_accepts_mb_and_gb(self):
        self.assertEqual(parse_capacity_mib("8 GB"), 8192)
        self.assertEqual(parse_capacity_mib("8192 MB"), 8192)
        self.assertEqual(parse_capacity_mib("1.5 GB"), 1536)
        self.assertEqual(parse_capacity_mib("1536 MB"), 1536)
        self.assertEqual(parse_capacity_mib("8192"), 8192)
        self.assertEqual(parse_capacity_mib("8g"), 8192)
        self.assertEqual(parse_capacity_mib("1,5 GB"), 1536)
        self.assertIsNone(parse_capacity_mib("muito"))
        self.assertIsNone(parse_capacity_mib(""))

        self.assertEqual(parse_capacity_gb("100 GB"), 100.0)
        self.assertEqual(parse_capacity_gb("102400 MB"), 100.0)
        self.assertEqual(parse_capacity_gb("100"), 100.0)
        self.assertEqual(parse_capacity_gb("102400", auto_mb_heuristic=True), 100.0)
        self.assertAlmostEqual(parse_capacity_gb("1.5 TB"), 1536.0)
        self.assertIsNone(parse_capacity_gb("10 PB"))
        self.assertEqual(format_mib(8192), "8 GB")
        self.assertEqual(format_mib(10240), "10 GB")
        self.assertEqual(format_mib(1536), "1536 MB")

    def test_new_vm_dialog_ram_defaults_below_host_ram(self):
        dlg = NewVmDialog(
            available_gpus=[],
            host_ram_gb=15.3,
            host_cpus=12,
            free_disk_gb=512,
        )
        self.assertAlmostEqual(dlg.host_ram_gb, 15.3)
        self.assertEqual(dlg.max_ram_gb, 12)
        self.assertEqual(dlg.max_cpu, 12)
        self.assertEqual(dlg.max_disk_gb, 512)
        if QT_BACKEND != "MockQt":
            self.assertEqual(dlg.txt_ram.text(), "8 GB")
            self.assertEqual(dlg.txt_disk.text(), "100 GB")
            req = dlg.get_request()
            self.assertEqual(req.memory_mib, 8192)
            self.assertEqual(req.cpus, 6)
            self.assertEqual(req.disk_size_gb, 100)

    def test_wizard_navigation_and_mb_inputs(self):
        dlg = NewVmDialog(
            available_gpus=[],
            host_ram_gb=32,
            host_cpus=16,
            free_disk_gb=512,
        )
        self.assertEqual(dlg.current_step, NewVmDialog.STEP_SYSTEM)
        dlg._handle_next()
        self.assertEqual(dlg.current_step, NewVmDialog.STEP_HARDWARE)

        # Invalid RAM keeps the wizard on the hardware step and shows an error.
        dlg.txt_ram.setText("1 GB")
        dlg._handle_next()
        self.assertEqual(dlg.current_step, NewVmDialog.STEP_HARDWARE)
        self.assertIn("4", dlg.lbl_hw_error.text())

        # Typed MB values are accepted and converted to canonical units.
        dlg.txt_ram.setText("10240 MB")
        dlg.txt_disk.setText("102400 MB")
        self.assertTrue(dlg.validate_current_page())
        req = dlg.get_request()
        self.assertEqual(req.memory_mib, 10240)
        self.assertEqual(req.disk_size_gb, 100)

        # "Use maximum" fills the real host limits.
        dlg._use_max_resources()
        req = dlg.get_request()
        self.assertEqual(req.cpus, 16)
        self.assertEqual(req.memory_mib, 29 * 1024)
        self.assertEqual(req.disk_size_gb, 512)

        dlg.go_to_step(NewVmDialog.STEP_REVIEW)
        self.assertEqual(dlg.current_step, NewVmDialog.STEP_REVIEW)
        self.assertIn("macOS-Tahoe", dlg.lbl_review.text())
        dlg.go_to_step(NewVmDialog.STEP_SYSTEM)
        dlg.go_to_step(NewVmDialog.STEP_REVIEW)
        dlg._handle_back()
        self.assertEqual(dlg.current_step, NewVmDialog.STEP_EXTRAS)
        dlg.close()

    def test_wizard_usb_devices_are_attached_to_request(self):
        client = ReimsCtlClient(mock=True)
        dlg = NewVmDialog(
            available_gpus=[],
            host_ram_gb=32,
            host_cpus=16,
            free_disk_gb=512,
            client=client,
        )
        self.assertGreaterEqual(len(dlg._usb_devices), 1)
        dev_id = str(dlg._usb_devices[0]["id"])
        dlg._usb_checkboxes[dev_id].setChecked(True)
        req = dlg.get_request()
        self.assertIn(dev_id, req.usb_devices)
        dlg.close()

    def test_wizard_golden_gate_release_and_ipsw(self):
        if QT_BACKEND == "MockQt":
            self.skipTest("MockQt não armazena item data de QComboBox")
        dlg = NewVmDialog(
            available_gpus=[],
            host_ram_gb=32,
            host_cpus=16,
            free_disk_gb=512,
        )
        index = dlg.cmb_version.findData("golden-gate")
        self.assertGreaterEqual(index, 0)
        dlg.cmb_version.setCurrentIndex(index)
        self.assertEqual(dlg._selected_release_id(), "golden-gate")
        self.assertEqual(dlg.txt_name.text(), "Golden-Gate")
        self.assertFalse(dlg.txt_ipsw.isHidden())
        # Missing IPSW blocks advancing from the system step.
        dlg.txt_ipsw.setText("")
        self.assertFalse(dlg.validate_current_page())
        with self.assertRaises(ValueError):
            dlg.get_request()
        ipsw = "/tmp/UniversalMac_27.2.1_26B131_Restore.ipsw"
        dlg.txt_name.setText("Golden-Gate")
        dlg.txt_ipsw.setText(ipsw)
        self.assertTrue(dlg.validate_current_page())
        req = dlg.get_request()
        self.assertEqual(req.name, "Golden-Gate")
        self.assertEqual(req.macos_release, "golden-gate")
        self.assertEqual(req.ipsw, ipsw)
        dlg.go_to_step(NewVmDialog.STEP_REVIEW)
        self.assertIn("Golden Gate", dlg.lbl_review.text())
        dlg.close()

    def test_gpu_combo_does_not_hold_python_objects(self):
        """Regressão: item data não pode guardar o dataclass GpuDevice.

        O shiboken libera o objeto Python quando o QComboBox é destruído no
        shutdown do interpretador — depois do runtime Python. Isso gerava
        "QObject: shared QObject was deleted directly" e SIGSEGV (exit 139)
        ao final da suíte. O combo guarda apenas o índice.
        """
        gpus = [
            GpuDevice(name="NVIDIA RTX 4070", vendor_id=0x10DE, device_id=0x2786, is_default=True),
            GpuDevice(name="AMD Radeon 780M", vendor_id=0x1002, device_id=0x15BF),
        ]
        dlg = NewVmDialog(available_gpus=gpus)
        if QT_BACKEND == "MockQt":
            self.skipTest("MockQt não armazena item data")

        for index in range(dlg.cmb_gpu.count()):
            data = dlg.cmb_gpu.itemData(index)
            self.assertNotIsInstance(data, GpuDevice,
                                     "QComboBox item data must not hold the GPU dataclass")
            self.assertIsInstance(data, int)
            self.assertGreaterEqual(data, 0)
            self.assertLess(data, len(gpus))

        # A resolução de volta para o dataclass continua correta.
        dlg.cmb_gpu.setCurrentIndex(1)
        self.assertEqual(dlg._selected_gpu(), gpus[1])
        self.assertEqual(dlg.get_request().gpu, gpus[1])

        # Sem GPUs (Auto/Lavapipe) não há seleção e o request fica sem GPU.
        dlg_auto = NewVmDialog(available_gpus=[])
        self.assertIsNone(dlg_auto._selected_gpu())
        self.assertIsNone(dlg_auto.get_request().gpu)

        dlg.close()
        dlg_auto.close()


class TestDialogTeardownIsSafe(unittest.TestCase):
    """O fechamento do NewVmDialog não pode deixar wrappers inválidos."""

    def test_deleting_dialog_emits_no_qt_warning(self):
        if QT_BACKEND == "MockQt":
            self.skipTest("Sem Qt real neste ambiente")
        import subprocess
        import sys
        from pathlib import Path

        src = Path(__file__).resolve().parents[1] / "src"
        script = (
            "import sys\n"
            "from PySide6.QtCore import qInstallMessageHandler\n"
            "msgs = []\n"
            "qInstallMessageHandler(lambda mode, ctx, msg: msgs.append(str(msg)))\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from reims_gui.qt_compat import QtWidgets\n"
            "from reims_gui.core.ctl_client import ReimsCtlClient\n"
            "from reims_gui.ui.dialogs.new_vm_dialog import NewVmDialog\n"
            "app = QtWidgets.QApplication([])\n"
            "def build():\n"
            "    client = ReimsCtlClient(mock=True)\n"
            "    dlg = NewVmDialog(available_gpus=client.list_gpus())\n"
            "    dlg.close()\n"
            "build()\n"
            "bad = [m for m in msgs if 'shared QObject' in m]\n"
            "print('BAD' if bad else 'CLEAN')\n"
        )
        res = subprocess.run(
            [sys.executable, "-c", script, str(src)],
            capture_output=True, text=True,
            env={**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"},
        )
        self.assertEqual(res.returncode, 0, f"dialog teardown crashed: {res.stderr[-800:]}")
        self.assertIn("CLEAN", res.stdout)
        self.assertNotIn("shared QObject", res.stderr)


if __name__ == "__main__":
    unittest.main()

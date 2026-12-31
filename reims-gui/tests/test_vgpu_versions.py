"""Tests for per-VM reims-vgpu version catalog and Golden Gate test harness."""
from __future__ import annotations

import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reims_gui.core import vgpu_versions as vv


class TestVgpuVersionCatalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(
            os.environ,
            {
                "REIMS_DESKTOP_DATA_DIR": str(self.root / "data"),
                "REIMS_DESKTOP_CONFIG_DIR": str(self.root / "config"),
                "REIMS_DESKTOP_VGPU_DIR": str(self.root / "versions"),
                "REIMS_DESKTOP_VMS_DIR": str(self.root / "vms"),
            },
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _make_stack(self, name: str, marker: str = "v1") -> Path:
        stack = self.root / name
        (stack / "bin").mkdir(parents=True)
        (stack / "qemu" / "current" / "bin").mkdir(parents=True)
        ctl = stack / "bin" / "reims-ctl"
        ctl.write_text(f"#!/bin/sh\necho {marker}\n")
        ctl.chmod(0o755)
        util = stack / "bin" / "reims-util"
        util.write_text("#!/bin/sh\n")
        util.chmod(0o755)
        qemu = stack / "qemu" / "current" / "bin" / "qemu-system-x86_64"
        qemu.write_text("#!/bin/sh\n")
        qemu.chmod(0o755)
        qimg = stack / "qemu" / "current" / "bin" / "qemu-img"
        qimg.write_text("#!/bin/sh\n")
        qimg.chmod(0o755)
        return stack

    def test_register_list_get_remove_and_launch_context(self):
        stack = self._make_stack("build-a")
        entry = vv.register_stack(
            "gg-a", stack, label="Golden Gate A", repo="https://example/repo", commit="abc123"
        )
        self.assertEqual(entry["id"], "gg-a")
        self.assertTrue(entry["has_reims_ctl"])
        self.assertTrue(entry["has_qemu_system_x86_64"])
        ids = [v["id"] for v in vv.list_versions()]
        self.assertIn("gg-a", ids)
        self.assertIn("system", ids)

        vv.pin_vm("Golden-Gate", "gg-a")
        self.assertEqual(vv.read_vm_version("Golden-Gate"), "gg-a")
        binary, env, version = vv.vm_launch_context("Golden-Gate", base_binary="/usr/bin/reims-ctl")
        self.assertEqual(version, "gg-a")
        self.assertEqual(binary, str(Path(stack / "bin" / "reims-ctl").resolve()))
        self.assertEqual(env["REIMS_CTL_QEMU"], str(Path(stack / "qemu/current/bin/qemu-system-x86_64").resolve()))

        # Unpinning falls back to the system stack.
        vv.pin_vm("Golden-Gate", None)
        self.assertIsNone(vv.read_vm_version("Golden-Gate"))
        binary2, env2, version2 = vv.vm_launch_context("Golden-Gate", base_binary="/usr/bin/reims-ctl")
        self.assertIsNone(version2)
        self.assertEqual(binary2, "/usr/bin/reims-ctl")
        self.assertNotIn("REIMS_CTL_QEMU", env2)

        self.assertTrue(vv.remove_version("gg-a"))
        self.assertIsNone(vv.get_version("gg-a"))

    def test_unknown_version_and_invalid_ids_rejected(self):
        with self.assertRaises(ValueError):
            vv.pin_vm("vm", "does-not-exist")
        with self.assertRaises(ValueError):
            vv.register_stack("../escape", self._make_stack("x"))
        with self.assertRaises(ValueError):
            vv.register_stack("system", self._make_stack("y"))

    def test_golden_gate_default_used_when_vm_unpinned(self):
        vv.register_stack("gg-b", self._make_stack("build-b"))
        vv.set_golden_gate_default("gg-b")
        self.assertEqual(vv.get_golden_gate_default(), "gg-b")
        self.assertIsNone(vv.resolve_vm_version("Any-VM"))
        self.assertEqual(
            vv.resolve_vm_version("Any-VM", include_golden_gate_default=True), "gg-b"
        )
        vv.pin_vm("Special", "gg-b")
        self.assertEqual(vv.read_vm_version("Special"), "gg-b")
        vv.set_golden_gate_default(None)
        self.assertIsNone(vv.get_golden_gate_default())

    def test_install_archive_and_discover_release_layout(self):
        stack = self._make_stack("release-src")
        archive = self.root / "release.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(stack, arcname="reims-vgpu-test")
        entry = vv.install_archive("rel-1", archive, label="Release 1")
        self.assertEqual(entry["id"], "rel-1")
        self.assertTrue(entry["has_qemu_system_x86_64"])
        self.assertTrue(Path(entry["reims_ctl"]).is_file())
        self.assertTrue(Path(entry["qemu_system_x86_64"]).is_file())

    def test_install_archive_rejects_unsafe_paths(self):
        archive = self.root / "evil.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            info = tarfile.TarInfo("../outside")
            info.size = 1
            import io

            tf.addfile(info, io.BytesIO(b"x"))
        with self.assertRaises(ValueError):
            vv.install_archive("evil", archive)


class TestGoldenGateVersionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = mock.patch.dict(
            os.environ,
            {
                "REIMS_DESKTOP_DATA_DIR": str(self.root / "data"),
                "REIMS_DESKTOP_CONFIG_DIR": str(self.root / "config"),
                "REIMS_DESKTOP_VGPU_DIR": str(self.root / "versions"),
                "REIMS_DESKTOP_VMS_DIR": str(self.root / "vms"),
            },
        )
        self.env.start()
        self.vm_dir = self.root / "vms" / "Golden-Gate"
        (self.vm_dir / "logs").mkdir(parents=True)
        (self.vm_dir / "vm.toml").write_text('name = "Golden-Gate"\n')
        self.stack_a = self._stack("a")
        self.stack_b = self._stack("b")
        vv.register_stack("good", self.stack_a)
        vv.register_stack("bad", self.stack_b)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _stack(self, name: str) -> Path:
        stack = self.root / name
        (stack / "bin").mkdir(parents=True)
        (stack / "qemu").mkdir(parents=True)
        ctl = stack / "bin" / "reims-ctl"
        ctl.write_text("#!/bin/sh\n")
        ctl.chmod(0o755)
        qemu = stack / "qemu" / "qemu-system-x86_64"
        qemu.write_text("#!/bin/sh\n")
        qemu.chmod(0o755)
        return stack

    def test_matrix_runs_each_version_and_pins_best(self):
        calls = []
        env_seen = {}

        def runner(cmd, **kwargs):
            calls.append(cmd)
            if cmd[1] == "start":
                key = "good" if "/a/" in cmd[0] else "bad"
                env_seen[key] = kwargs.get("env", {})
                if "b/bin" in cmd[0]:
                    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")
                (self.vm_dir / "qemu.pid").write_text(str(os.getpid()))
                (self.vm_dir / "logs" / "qemu.log").write_text(
                    "reims-vgpu: window shown: display 0\n"
                )
                return subprocess.CompletedProcess(cmd, 0, stdout="running", stderr="")
            if cmd[1] == "stop":
                try:
                    (self.vm_dir / "qemu.pid").unlink()
                except FileNotFoundError:
                    pass
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        ticks = iter(range(100))
        report = vv.test_golden_gate(
            "Golden-Gate",
            ["good", "bad"],
            boot_wait=0.01,
            pin_best=True,
            sleep_fn=lambda _s: None,
            clock_fn=lambda: float(next(ticks)),
            runner=runner,
        )
        self.assertEqual(report["winner"], "good")
        self.assertEqual(report["pinned"], "good")
        self.assertEqual(vv.read_vm_version("Golden-Gate"), "good")
        self.assertEqual(Path(report["report_path"]).is_file(), True)
        good = report["results"][0]
        bad = report["results"][1]
        self.assertTrue(good["ok"], good["detail"])
        self.assertFalse(bad["ok"])
        self.assertIn("boom", bad["detail"])
        # Matching QEMU binary from each stack is exported for its run.
        good_env = env_seen["good"]
        self.assertEqual(
            good_env["REIMS_CTL_QEMU"],
            str((self.stack_a / "qemu" / "qemu-system-x86_64").resolve()),
        )
        self.assertEqual(good_env["REIMS_VGPU_WINDOW"], "0")
        self.assertEqual(calls[0][:3], [str((self.stack_a / "bin" / "reims-ctl").resolve()), "start", "Golden-Gate"])

    def test_refuses_running_vm_and_unknown_version(self):
        (self.vm_dir / "qemu.pid").write_text(str(os.getpid()))
        with self.assertRaises(RuntimeError):
            vv.test_golden_gate("Golden-Gate", ["good"], boot_wait=0, sleep_fn=lambda _s: None)
        (self.vm_dir / "qemu.pid").unlink()
        with self.assertRaises(ValueError):
            vv.test_golden_gate("Golden-Gate", ["nope"], boot_wait=0, sleep_fn=lambda _s: None)

    def test_cli_list_pin_and_which(self):
        import importlib.util

        script = (
            Path(__file__).resolve().parents[2]
            / "packaging"
            / "templates"
            / "reims-gui"
            / "usr"
            / "bin"
            / "reims-desktop-vgpu"
        )
        from importlib.machinery import SourceFileLoader

        loader = SourceFileLoader("reims_desktop_vgpu_cli", str(script))
        spec = importlib.util.spec_from_loader("reims_desktop_vgpu_cli", loader)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        self.assertEqual(mod.main(["pin", "Golden-Gate", "good"]), 0)
        self.assertEqual(vv.read_vm_version("Golden-Gate"), "good")
        self.assertEqual(mod.main(["default-golden-gate", "good"]), 0)
        self.assertEqual(vv.get_golden_gate_default(), "good")
        self.assertEqual(mod.main(["which", "Golden-Gate", "--json"]), 0)


class TestClientVgpuMock(unittest.TestCase):
    def test_client_mock_versions_and_pinning(self):
        from reims_gui.core.ctl_client import ReimsCtlClient
        from reims_gui.core.models import NewVmRequest

        client = ReimsCtlClient(mock=True)
        versions = client.list_vgpu_versions()
        self.assertTrue(any(v["id"] == "gg-000f4824-335289fb" for v in versions))
        client.set_vm_vgpu_version("macOS-Tahoe-Dev", "gg-000f4824-335289fb")
        self.assertEqual(
            client.get_vm_vgpu_version("macOS-Tahoe-Dev"), "gg-000f4824-335289fb"
        )
        client.set_golden_gate_default_version("gg-000f4824-335289fb")
        self.assertEqual(
            client.get_golden_gate_default_version(), "gg-000f4824-335289fb"
        )
        report = client.test_golden_gate_versions(
            "macOS-Tahoe-Dev", ["gg-000f4824-335289fb", "system"], pin_best=True
        )
        self.assertEqual(report["winner"], "gg-000f4824-335289fb")
        req = NewVmRequest(
            name="GG",
            macos_release="golden-gate",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=64,
            vgpu_version="gg-000f4824-335289fb",
        )
        self.assertEqual(req.vgpu_version, "gg-000f4824-335289fb")


class TestVgpuUi(unittest.TestCase):
    def test_settings_dialog_has_vgpu_tab_and_test_dialog(self):
        import os as _os

        _os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from reims_gui.core.ctl_client import ReimsCtlClient
        from reims_gui.core.models import VmSettings
        from reims_gui.qt_compat import QtWidgets
        from reims_gui.ui.dialogs.vgpu_test_dialog import VgpuTestDialog
        from reims_gui.ui.dialogs.vm_settings_dialog import VmSettingsDialog

        if hasattr(QtWidgets, "QApplication") and QtWidgets.QApplication.instance() is None:
            QtWidgets.QApplication([])
        client = ReimsCtlClient(mock=True)
        dlg = VmSettingsDialog(
            "macOS-Tahoe-Dev", VmSettings(), client.list_gpus(), client
        )
        self.assertTrue(hasattr(dlg, "cmb_vgpu_version"))
        self.assertTrue(hasattr(dlg, "btn_test_vgpu"))
        self.assertTrue(hasattr(dlg, "chk_vgpu_default"))
        test_dlg = VgpuTestDialog("macOS-Tahoe-Dev", client)
        self.assertEqual(test_dlg.vm_name, "macOS-Tahoe-Dev")
        self.assertTrue(test_dlg.versions)
        # Capabilities disable controls not supported by the selected version.
        seen = {}
        dlg.txt_forwards.setEnabled = lambda value: seen.__setitem__("forwards", bool(value))
        dlg.cmb_gpu.setEnabled = lambda value: seen.__setitem__("gpu", bool(value))
        dlg._apply_vgpu_capabilities(
            {"supports": {"set_forward": False, "set_gpu": True}}
        )
        self.assertFalse(seen["forwards"])
        self.assertTrue(seen["gpu"])
        dlg.close()
        test_dlg.close()


if __name__ == "__main__":
    unittest.main()

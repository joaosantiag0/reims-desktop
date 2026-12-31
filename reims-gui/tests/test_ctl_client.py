"""Unit tests for ReimsCtlClient and core models."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reims_gui.core import ctl_client
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import (
    DoctorHealth,
    GpuDevice,
    GraphicsType,
    NewVmRequest,
    VmInfo,
    VmStatus,
)


class TestReimsCtlClient(unittest.TestCase):

    def test_client_mock_initial_state(self):
        client = ReimsCtlClient(mock=True)
        self.assertTrue(client.is_available())

        vms = client.list_vms()
        self.assertGreaterEqual(len(vms), 2)
        self.assertEqual(vms[0].name, "macOS-Tahoe-Dev")
        self.assertEqual(vms[0].status, VmStatus.RUNNING)
        self.assertEqual(vms[0].graphics, GraphicsType.REIMS_VGPU)

        gpus = client.list_gpus()
        self.assertGreaterEqual(len(gpus), 1)
        self.assertTrue(any("NVIDIA" in g.name for g in gpus))

    def test_client_mock_start_stop(self):
        client = ReimsCtlClient(mock=True)

        # Stop running VM
        stopped = client.stop_vm("macOS-Tahoe-Dev")
        self.assertTrue(stopped)
        vms = client.list_vms()
        vm = next(v for v in vms if v.name == "macOS-Tahoe-Dev")
        self.assertEqual(vm.status, VmStatus.STOPPED)

        # Start VM
        started = client.start_vm("macOS-Tahoe-Dev")
        self.assertTrue(started)
        vms = client.list_vms()
        vm = next(v for v in vms if v.name == "macOS-Tahoe-Dev")
        self.assertEqual(vm.status, VmStatus.RUNNING)

    def test_client_mock_create_delete(self):
        client = ReimsCtlClient(mock=True)

        req = NewVmRequest(
            name="macOS-New-VM",
            macos_release="tahoe",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=64,
            gpu=GpuDevice(name="Test GPU", vendor_id=0x10DE, device_id=0x1234),
        )

        created = client.create_vm(req)
        self.assertTrue(created)

        vms = client.list_vms()
        self.assertTrue(any(v.name == "macOS-New-VM" for v in vms))

        deleted = client.delete_vm("macOS-New-VM")
        self.assertTrue(deleted)

        vms_after = client.list_vms()
        self.assertFalse(any(v.name == "macOS-New-VM" for v in vms_after))

    def test_doctor_health_eval(self):
        health = DoctorHealth(kvm_ok=True, udmabuf_ok=True, vulkan_ok=True, qemu_ok=True)
        self.assertTrue(health.evaluate())

        health.kvm_ok = False
        self.assertFalse(health.evaluate())


class TestUpstreamBackend(unittest.TestCase):
    """Parsers and command mapping for the upstream Rust reims-ctl."""

    def test_detect_backend_by_help_marker(self):
        from reims_gui.core import ctl_client
        import unittest.mock as mock

        with mock.patch.object(ctl_client.subprocess, "run") as run:
            run.return_value = mock.Mock(
                stdout="reims-ctl\n\nCreate, boot and manage macOS VMs on QEMU with reims-vgpu",
                stderr="",
            )
            self.assertEqual(ctl_client.detect_ctl_backend("/fake/reims-ctl"), "upstream")

            run.return_value = mock.Mock(stdout="reims-desktop-ctl (Reims Desktop build 0.1.0)", stderr="")
            self.assertEqual(ctl_client.detect_ctl_backend("/fake/reims-ctl"), "desktop")

    def test_detect_backend_by_create_flags_when_top_help_lacks_marker(self):
        """A build whose `about` does not say "reims-vgpu" is still the Rust one.

        Regression of the real error: the marker was absent from `--help`, the
        backend fell back to "desktop" and every create died on `unexpected
        argument '--memory-mib'`. The `create` flags answer the same question
        without depending on the help wording.
        """
        from reims_gui.core import ctl_client
        import unittest.mock as mock

        top_help = mock.Mock(stdout="reims-ctl\n\nCreate, boot and manage macOS VMs on QEMU", stderr="")
        create_help = mock.Mock(
            stdout="Usage: reims-ctl create --cpus <CPUS> --memory <MEMORY> <NAME>\n"
                   "      --macos <VERSION>  Download this macOS from Apple to install",
            stderr="",
        )
        with mock.patch.object(ctl_client.subprocess, "run") as run:
            run.side_effect = [top_help, create_help]
            self.assertEqual(ctl_client.detect_ctl_backend("/fake/reims-ctl"), "upstream")

    def test_refresh_backend_sees_the_newly_installed_upstream_cli(self):
        """A GUI aberta antes do setup passa a usar o upstream sem reiniciar."""
        from reims_gui.core import ctl_client

        client = ReimsCtlClient.__new__(ReimsCtlClient)
        client.binary_path = "/usr/bin/reims-ctl"
        client.mock = False
        client.backend = "desktop"
        with mock.patch.object(ctl_client, "detect_ctl_backend", return_value="upstream"):
            client.refresh_backend()
        self.assertEqual(client.backend, "upstream")

    def test_refresh_backend_keeps_mock_untouched(self):
        client = ReimsCtlClient(mock=True)
        client.refresh_backend()
        self.assertEqual(client.backend, "mock")

    def test_detect_backend_keeps_the_bash_fallback(self):
        """The bash `create --help` advertises no flags: still "desktop"."""
        from reims_gui.core import ctl_client
        import unittest.mock as mock

        top_help = mock.Mock(stdout="Uso: reims-desktop-ctl {doctor|gpus|list|create}", stderr="")
        create_help = mock.Mock(stdout="", stderr="Erro: Nome da máquina virtual não especificado.")
        with mock.patch.object(ctl_client.subprocess, "run") as run:
            run.side_effect = [top_help, create_help]
            self.assertEqual(ctl_client.detect_ctl_backend("/fake/reims-ctl"), "desktop")

    def test_parse_upstream_doctor(self):
        output = "\n".join(
            [
                "ok  host: x86_64 Linux, runs x86_64 VMs",
                "ok  files: settings in ~/.config, VMs in ~/.local/share/reims-ctl",
                "ok  qemu: ~/.local/share/reims-ctl/qemu/current/bin/qemu-system-x86_64 (QEMU 9.0)",
                "ok  /dev/kvm: usable",
                "FAIL /dev/udmabuf: not openable",
                "ok  vulkan: NVIDIA GeForce RTX 3060 (discrete, nvidia_icd.json)",
            ]
        )
        checks, details = ctl_client.parse_upstream_doctor(output)
        self.assertTrue(checks["kvm"])
        self.assertFalse(checks["udmabuf"])
        self.assertTrue(checks["vulkan"])
        self.assertTrue(checks["qemu"])
        self.assertEqual(details["kvm"], "usable")
        self.assertEqual(details["udmabuf"], "not openable")

    def test_parse_upstream_doctor_qualified_line_does_not_override(self):
        """A linha exata "qemu:" vale mais que um "qemu for vmapple-arm64" FAIL.

        Regressão: num host x86-64 sem o QEMU aarch64, a linha qualificada
        deixava `qemu_ok=False` e o diálogo bloqueava toda VM, mesmo com o
        emulador x86-64 instalado e funcionando.
        """
        output = "\n".join(
            [
                "ok   qemu: /usr/lib/reims/qemu-system-x86_64 (QEMU emulator version 11.1.90)",
                "FAIL qemu for vmapple-arm64 VMs: QEMU is not installed "
                "(qemu-system-aarch64 is missing)",
                "ok   /dev/kvm: usable",
            ]
        )
        checks, details = ctl_client.parse_upstream_doctor(output)
        self.assertTrue(checks["qemu"], "the exact 'qemu:' line must win")
        self.assertIn("qemu-system-x86_64", details["qemu"])

    def test_parse_upstream_doctor_qualified_line_fills_when_no_exact(self):
        """Sem linha exata, a qualificada ainda define o estado do item."""
        output = "FAIL qemu for vmapple-arm64 VMs: QEMU is not installed (qemu-system-aarch64 is missing)"
        checks, details = ctl_client.parse_upstream_doctor(output)
        self.assertFalse(checks["qemu"])
        self.assertIn("aarch64", details["qemu"])

    def test_parse_upstream_doctor_kernel_failure(self):
        """O bloqueio real de kernel do reims-vgpu precisa virar item 'kernel'."""
        output = (
            "ok   qemu: /usr/lib/reims/qemu-system-x86_64 (QEMU 11.1.90)\n"
            "FAIL kernel: this host runs Linux 6.14, and a VM on reims-vgpu's GPU "
            "needs Linux 7.2 or later\n"
            "ok   /dev/kvm: usable\n"
        )
        checks, details = ctl_client.parse_upstream_doctor(output)
        self.assertFalse(checks["kernel"])
        self.assertIn("7.2", details["kernel"])
        # Os demais itens continuam funcionando.
        self.assertTrue(checks["kvm"])
        self.assertTrue(checks["qemu"])

    def test_parse_upstream_doctor_kernel_ok(self):
        output = "ok   kernel: Linux 7.3\nok   /dev/kvm: usable\n"
        checks, details = ctl_client.parse_upstream_doctor(output)
        self.assertTrue(checks["kernel"])
        self.assertEqual(details["kernel"], "Linux 7.3")

    def test_parse_upstream_doctor_without_kernel_line_defaults_ok(self):
        """Um ctl antigo que não reporta kernel não deve virar falso negativo."""
        checks, _ = ctl_client.parse_upstream_doctor("ok   /dev/kvm: usable\n")
        self.assertTrue(checks["kernel"])

    def test_parse_upstream_gpus(self):
        output = "\n".join(
            [
                "By default a VM gets the only GPU, or, of several, a discrete GPU before an integrated one.",
                " 1. NVIDIA GeForce RTX 3060  [10de:2520]  /usr/share/vulkan/icd.d/nvidia_icd.json",
                " 2. AMD Radeon 780M (RADV)  [1002:15bf]  /usr/share/vulkan/icd.d/radeon_icd.json",
                "Give a VM one with: reims-ctl set NAME --gpu NUMBER",
            ]
        )
        gpus = ctl_client.parse_upstream_gpus(output)
        self.assertEqual(len(gpus), 2)
        self.assertEqual(gpus[0].name, "NVIDIA GeForce RTX 3060")
        self.assertEqual(gpus[0].vendor_id, 0x10DE)
        self.assertEqual(gpus[0].device_id, 0x2520)
        self.assertTrue(gpus[0].is_default)
        self.assertFalse(gpus[1].is_default)
        self.assertEqual(gpus[1].device_id, 0x15BF)

    def test_parse_desktop_gpus(self):
        gpus = ctl_client.parse_desktop_gpus("[10de:2520] NVIDIA GeForce RTX 3060 Mobile")
        self.assertEqual(len(gpus), 1)
        self.assertEqual(gpus[0].name, "NVIDIA GeForce RTX 3060 Mobile")
        self.assertEqual(gpus[0].vendor_id, 0x10DE)

    def test_parse_usb_devices_upstream_formats(self):
        output = "\n".join(
            [
                " 1. [ ] SanDisk Cruzer Blade  [0781:5567]  storage, you can't open it",
                " 2. [x] Chicony Electronics Co.,Ltd. HD User Facing  [04f2:b64f]  camera, you can't open it",
                " 3. Intel Corp. AX201 Bluetooth  [8087:0026]  Bluetooth, you can't open it",
                " 4. [ ] Device On Port  [1234:abcd]  3-1.4  audio",
                "Give macOS-Tahoe one with: reims-ctl usb macOS-Tahoe --add NUMBER",
            ]
        )
        devices = ctl_client.parse_usb_devices(output)
        self.assertEqual(len(devices), 4)
        self.assertEqual(devices[0]["id"], "0781:5567")
        self.assertEqual(devices[0]["name"], "SanDisk Cruzer Blade")
        self.assertFalse(devices[0]["attached"])
        self.assertEqual(devices[0]["port"], "")
        self.assertTrue(devices[1]["attached"])
        self.assertEqual(devices[1]["name"], "Chicony Electronics Co.,Ltd. HD User Facing")
        self.assertFalse(devices[2]["attached"])
        self.assertEqual(devices[3]["port"], "3-1.4")
        self.assertTrue(devices[3]["attached"] is False)

    def test_parse_host_disks_upstream_format(self):
        output = "\n".join(
            [
                " 1. [ ] SAMSUNG MZVL2512HCJQ-00BT7, 512.1 GB  /dev/disk/by-id/nvme-SAMSUNG_S6W1NX0R912282  (holds this VM's own disk, you can't open it)",
                " 2. [x] SanDisk Cruzer Blade, 15.7 GB  /dev/disk/by-id/usb-SanDisk_Cruzer_4C5303-0:0  (you can't open it)",
                "Give macOS-Tahoe one with: reims-ctl disks macOS-Tahoe --add NUMBER",
            ]
        )
        disks = ctl_client.parse_host_disks(output)
        self.assertEqual(len(disks), 2)
        self.assertEqual(
            disks[0]["path"],
            "/dev/disk/by-id/nvme-SAMSUNG_S6W1NX0R912282",
        )
        self.assertEqual(disks[0]["name"], "SAMSUNG MZVL2512HCJQ-00BT7, 512.1 GB")
        self.assertFalse(disks[0]["attached"])
        self.assertTrue(disks[1]["attached"])

    def test_list_usb_devices_uses_real_output_parser(self):
        client = ReimsCtlClient.__new__(ReimsCtlClient)
        client.mock = False
        client.binary_path = "/usr/bin/reims-ctl"
        client.backend = "upstream"
        fake = mock.Mock(
            returncode=0,
            stdout=" 1. [x] SanDisk Cruzer Blade  [0781:5567]  storage, you can't open it\n",
            stderr="",
        )
        with mock.patch.object(ctl_client.subprocess, "run", return_value=fake) as run:
            devices = client.list_usb_devices("macOS-Tahoe")
        self.assertEqual(len(devices), 1)
        self.assertTrue(devices[0]["attached"])
        self.assertEqual(devices[0]["id"], "0781:5567")
        self.assertEqual(run.call_args[0][0], ["/usr/bin/reims-ctl", "usb", "macOS-Tahoe"])

    def test_parse_upstream_show_and_list(self):
        show = "\n".join(
            [
                "Tahoe",
                "  state         running (pid 4242)",
                "  cpus          6",
                "  memory        16G",
                "  directory     ~/.local/share/reims-ctl/vms/Tahoe",
                "  disk          disk.qcow2 (qcow2, virtio)",
                "  graphics      reims-vgpu",
                "  gpu           automatic: the only GPU, or a discrete one before an integrated one",
            ]
        )
        fields = ctl_client.parse_upstream_show(show)
        self.assertEqual(fields["cpus"], "6")
        self.assertEqual(fields["memory"], "16G")
        self.assertEqual(fields["disk"], "disk.qcow2 (qcow2, virtio)")

        info = ctl_client.vm_info_from_upstream(
            {"name": "Tahoe", "dir": "/home/u/.local/share/reims-ctl/vms/Tahoe", "state": "running", "pid": 4242},
            fields,
        )
        self.assertEqual(info.name, "Tahoe")
        self.assertEqual(info.status, VmStatus.RUNNING)
        self.assertEqual(info.cpus, 6)
        self.assertEqual(info.memory_mib, 16384)
        self.assertTrue(info.disk_path.endswith("disk.qcow2"))
        self.assertEqual(info.gpu_name, "Auto")
        self.assertEqual(info.pid, 4242)

    def test_parse_mib(self):
        self.assertEqual(ctl_client._parse_mib("16G"), 16384)
        self.assertEqual(ctl_client._parse_mib("512M"), 512)
        self.assertEqual(ctl_client._parse_mib("8192"), 8192)
        self.assertIsNone(ctl_client._parse_mib("bogus"))

    def test_build_upstream_create_cmd(self):
        req = NewVmRequest(
            name="Tahoe",
            macos_release="tahoe",
            cpus=6,
            memory_mib=16384,
            disk_size_gb=128,
        )
        cmd = ctl_client.build_upstream_create_cmd("/usr/bin/reims-ctl", req)
        self.assertEqual(
            cmd,
            [
                "/usr/bin/reims-ctl",
                "create",
                "Tahoe",
                "--cpus",
                "6",
                "--memory",
                "16G",
                "--disk-size",
                "128G",
                "--macos",
                "tahoe",
                # A VM roda sempre em tela cheia; a opção de janela foi removida.
                "--borderless",
                "true",
            ],
        )

        req_installer = NewVmRequest(
            name="Sequoia",
            macos_release="sequoia",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=100,
            custom_installer_path="/home/u/Install macOS Sequoia.iso",
        )
        cmd2 = ctl_client.build_upstream_create_cmd("/usr/bin/reims-ctl", req_installer)
        self.assertIn("--installer", cmd2)
        self.assertIn("/home/u/Install macOS Sequoia.iso", cmd2)
        self.assertIn("--macos", cmd)  # online flow kept --macos

    def test_client_backend_attribute(self):
        client = ReimsCtlClient(mock=True)
        self.assertEqual(client.backend, "mock")


class TestVMDesktopSuspendIntegration(unittest.TestCase):
    """VM-mode helpers: suspend/resume the LXQt desktop around VM lifecycle."""

    def setUp(self):
        # Fake reims-desktop-suspend that records invocations.
        self.tmp = tempfile.TemporaryDirectory()
        fake = Path(self.tmp.name) / "fake-suspend"
        fake.write_text(
            "#!/usr/bin/env bash\n"
            "echo \"$@\" >> \"${REIMS_FAKE_LOG}\"\n"
        )
        fake.chmod(0o755)
        self.fake_bin = str(fake)
        self.log_file = Path(self.tmp.name) / "calls.log"
        os.environ["REIMS_SUSPEND_BIN"] = self.fake_bin
        os.environ["REIMS_FAKE_LOG"] = str(self.log_file)

    def tearDown(self):
        os.environ.pop("REIMS_SUSPEND_BIN", None)
        os.environ.pop("REIMS_FAKE_LOG", None)
        os.environ.pop("REIMS_FAKE_STATE", None)
        self.tmp.cleanup()

    def _calls(self):
        text = self.log_file.read_text() if self.log_file.exists() else ""
        return [line.strip() for line in text.splitlines() if line.strip()]

    def test_find_suspend_binary_prefers_env(self):
        self.assertEqual(ctl_client.find_suspend_binary(), self.fake_bin)

    def test_find_suspend_binary_absent(self):
        os.environ["REIMS_SUSPEND_BIN"] = "/nonexistent/reims-desktop-suspend"
        with mock.patch.object(
            ctl_client, "_SUSPEND_BINARY_CANDIDATES", ("/definitely/not/installed",)
        ):
            self.assertIsNone(ctl_client.find_suspend_binary())

    def test_suspend_and_resume_call_helper(self):
        ctl_client.suspend_desktop_for_vm()
        ctl_client.resume_desktop_after_vm()
        calls = self._calls()
        self.assertEqual(calls, ["pause", "resume"])

    def test_helpers_survive_missing_binary(self):
        os.environ["REIMS_SUSPEND_BIN"] = "/nonexistent/reims-desktop-suspend"
        with mock.patch.object(
            ctl_client, "_SUSPEND_BINARY_CANDIDATES", ("/definitely/not/installed",)
        ):
            # Must not raise when the helper binary is not installed.
            ctl_client.suspend_desktop_for_vm()
            self.assertFalse(ctl_client.resume_desktop_after_vm())

    def _fake_status_helper(self, status_output: str) -> str:
        """Fake helper that logs calls and prints `status_output` for `status`.

        `resume` clears the suspended state, so a following `status` reports
        "running" — mirroring the real helper.
        """
        state_file = Path(self.tmp.name) / "desktop.state"
        state_file.write_text(status_output)
        fake = Path(self.tmp.name) / "fake-status-suspend"
        fake.write_text(
            "#!/usr/bin/env bash\n"
            "echo \"$@\" >> \"${REIMS_FAKE_LOG}\"\n"
            "state_file=\"${REIMS_FAKE_STATE}\"\n"
            "case \"${1:-}\" in\n"
            "  status) cat \"${state_file}\" ;;\n"
            "  resume) echo running > \"${state_file}\" ;;\n"
            "esac\n"
            "exit 0\n"
        )
        fake.chmod(0o755)
        os.environ["REIMS_SUSPEND_BIN"] = str(fake)
        os.environ["REIMS_FAKE_STATE"] = str(state_file)
        return str(fake)

    def test_desktop_vm_mode_status_parses_helper_output(self):
        self._fake_status_helper("paused (mode=kill)")
        self.assertEqual(
            ctl_client.desktop_vm_mode_status(), ctl_client.DESKTOP_STATE_SUSPENDED
        )

        self._fake_status_helper("running")
        self.assertEqual(
            ctl_client.desktop_vm_mode_status(), ctl_client.DESKTOP_STATE_RUNNING
        )

    def test_desktop_vm_mode_status_unavailable_without_binary(self):
        os.environ["REIMS_SUSPEND_BIN"] = "/nonexistent/reims-desktop-suspend"
        with mock.patch.object(
            ctl_client, "_SUSPEND_BINARY_CANDIDATES", ("/definitely/not/installed",)
        ):
            self.assertEqual(
                ctl_client.desktop_vm_mode_status(),
                ctl_client.DESKTOP_STATE_UNAVAILABLE,
            )

    def test_ensure_desktop_restored_only_when_suspended(self):
        self._fake_status_helper("paused (mode=kill)")
        self.assertTrue(ctl_client.ensure_desktop_restored())
        # status probe, resume, then a confirming status probe.
        self.assertEqual(self._calls(), ["status", "resume", "status"])

    def test_ensure_desktop_restored_noop_when_running(self):
        self._fake_status_helper("running")
        self.assertFalse(ctl_client.ensure_desktop_restored())
        # A healthy desktop must never be resumed.
        self.assertEqual(self._calls(), ["status"])

    def test_ensure_desktop_restored_noop_when_unavailable(self):
        os.environ["REIMS_SUSPEND_BIN"] = "/nonexistent/reims-desktop-suspend"
        with mock.patch.object(
            ctl_client, "_SUSPEND_BINARY_CANDIDATES", ("/definitely/not/installed",)
        ):
            self.assertFalse(ctl_client.ensure_desktop_restored())

    def _make_client(self) -> ReimsCtlClient:
        # An existing file is required (mock falls back otherwise); backend
        # detection fails on it and lands on the "desktop" path.
        fake_ctl = Path(self.tmp.name) / "fake-ctl"
        fake_ctl.write_text("#!/bin/sh\nexit 0\n")
        fake_ctl.chmod(0o755)
        self.fake_ctl = str(fake_ctl)
        return ReimsCtlClient(mock=False, binary_path=str(fake_ctl))

    @staticmethod
    def _subcommands(invoked):
        """Extract the suspend/ctl subcommands (last argv element) per call,
        skipping backend-detection --help calls."""
        return [call[-1] for call in invoked if call[-1] != "--help"]

    def test_start_vm_real_backend_suspends_desktop(self):
        with mock.patch.object(ctl_client.subprocess, "run") as run_mock:
            run_mock.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            self.assertTrue(self._make_client().start_vm("Some-VM"))
            invoked = [c.args[0] for c in run_mock.call_args_list if c.args]
            self.assertIn("pause", self._subcommands(invoked))

    def test_stop_vm_real_backend_resumes_desktop(self):
        with mock.patch.object(ctl_client.subprocess, "run") as run_mock:
            run_mock.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            self.assertTrue(self._make_client().stop_vm("Some-VM"))
            invoked = [c.args[0] for c in run_mock.call_args_list if c.args]
            self.assertIn("resume", self._subcommands(invoked))

    def test_start_vm_failure_resumes_desktop(self):
        with mock.patch.object(ctl_client.subprocess, "run") as run_mock:
            # pause succeeds; the ctl start call fails
            run_mock.side_effect = [
                mock.Mock(returncode=0, stdout="", stderr=""),
                subprocess.CalledProcessError(1, ["start"]),
            ]
            client = self._make_client()
            self.assertFalse(client.start_vm("Some-VM"))
            invoked = [c.args[0] for c in run_mock.call_args_list if c.args]
            subcommands = self._subcommands(invoked)
            self.assertEqual(subcommands[0], "pause")
            self.assertEqual(subcommands[-1], "resume")
            self.assertTrue(client.last_start_error)

    def test_start_vm_upstream_wraps_with_suspend(self):
        """Solo mode: upstream start daemonizes QEMU, then watch-pid restores
        the desktop when the QEMU process exits."""
        with mock.patch.object(ctl_client, "detect_ctl_backend", return_value="upstream"), \
             mock.patch.object(ctl_client.subprocess, "Popen") as popen_mock:
            popen_mock.return_value = mock.Mock(wait=mock.Mock(return_value=0))
            client = self._make_client()
            self.assertTrue(client.start_vm("Some-VM"))
        self.assertGreaterEqual(popen_mock.call_count, 2)
        popen_cmds = [c for c in popen_mock.call_args_list if c.args and c.args[0][1] != "list"]
        start_call, watch_call = popen_cmds[-2:]
        self.assertEqual(start_call.args[0], [client.binary_path, "start", "Some-VM"])
        self.assertTrue(start_call.kwargs.get("start_new_session"))
        watch_cmd = watch_call.args[0]
        self.assertEqual(watch_cmd[0], self.fake_bin)
        self.assertEqual(watch_cmd[1], "watch-pid")
        self.assertTrue(watch_cmd[2].endswith("Some-VM/qemu.pid"))
        self.assertIn("--vm", watch_cmd)
        self.assertIn("Some-VM", watch_cmd)
        self.assertIn("--ctl", watch_cmd)
        self.assertTrue(watch_call.kwargs.get("start_new_session"))

    def test_start_vm_upstream_passes_resolved_pid_and_dir(self):
        """When list --json reports dir and pid, watch-pid receives them directly."""
        with mock.patch.object(ctl_client, "detect_ctl_backend", return_value="upstream"), \
             mock.patch.object(ctl_client.subprocess, "Popen") as popen_mock, \
             mock.patch.object(
                 ctl_client.ReimsCtlClient,
                 "_upstream_vm_runtime",
                 return_value=("/custom/vms/Some-VM", 4242),
             ):
            popen_mock.return_value = mock.Mock(wait=mock.Mock(return_value=0))
            client = self._make_client()
            self.assertTrue(client.start_vm("Some-VM"))
        watch_cmd = popen_mock.call_args_list[-1].args[0]
        self.assertEqual(watch_cmd[2], "/custom/vms/Some-VM/qemu.pid")
        self.assertIn("--pid", watch_cmd)
        self.assertEqual(watch_cmd[watch_cmd.index("--pid") + 1], "4242")

    def test_ensure_upstream_qemu_links_runs_setup_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            with mock.patch.object(ctl_client, "detect_ctl_backend", return_value="upstream"), \
                 mock.patch.object(ctl_client.Path, "home", return_value=fake_home), \
                 mock.patch("os.path.isfile", return_value=True), \
                 mock.patch("os.access", return_value=True), \
                 mock.patch.object(ctl_client.subprocess, "run") as run_mock:
                client = self._make_client()
                client._ensure_upstream_qemu_links()
            run_mock.assert_called_once()
            self.assertEqual(run_mock.call_args.args[0], ["/usr/bin/reims-ctl-env-setup"])

    def test_ensure_upstream_qemu_links_is_throttled(self):
        """A missing QEMU must not spawn setup on every 4s doctor refresh."""
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            with mock.patch.object(ctl_client, "detect_ctl_backend", return_value="upstream"), \
                 mock.patch.object(ctl_client.Path, "home", return_value=fake_home), \
                 mock.patch("os.path.isfile", return_value=True), \
                 mock.patch("os.access", return_value=True), \
                 mock.patch.object(ctl_client.time, "monotonic", side_effect=[100.0, 110.0, 200.0, 201.0]), \
                 mock.patch.object(ctl_client.subprocess, "run") as run_mock:
                client = self._make_client()
                client._ensure_upstream_qemu_links()  # first attempt runs
                client._ensure_upstream_qemu_links()  # within cooldown: skipped
                client._ensure_upstream_qemu_links()  # after cooldown: runs again
                client._ensure_upstream_qemu_links(force=True)  # explicit action: runs
            self.assertEqual(run_mock.call_count, 3)

    def test_ensure_upstream_qemu_links_skips_when_all_links_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            bin_dir = fake_home / ".local" / "share" / "reims-ctl" / "qemu" / "current" / "bin"
            bin_dir.mkdir(parents=True)
            for name in ("qemu-system-x86_64", "qemu-img"):
                (bin_dir / name).write_text("")
            with mock.patch.object(ctl_client, "detect_ctl_backend", return_value="upstream"), \
                 mock.patch.object(ctl_client.Path, "home", return_value=fake_home), \
                 mock.patch.object(ctl_client.ReimsCtlClient, "_required_qemu_links",
                                   return_value=["qemu-system-x86_64", "qemu-img"]), \
                 mock.patch.object(ctl_client.subprocess, "run") as run_mock:
                client = self._make_client()
                client._ensure_upstream_qemu_links()
            run_mock.assert_not_called()

    def test_missing_qemu_img_link_reruns_setup(self):
        """Regressão: só qemu-system-x86_64 no diretório não basta.

        `reims-ctl create` chama qemu-img e abortava com "qemu-img is missing",
        mesmo com o emulador linkado, porque a checagem antiga só olhava
        qemu-system-*.
        """
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            bin_dir = fake_home / ".local" / "share" / "reims-ctl" / "qemu" / "current" / "bin"
            bin_dir.mkdir(parents=True)
            (bin_dir / "qemu-system-x86_64").write_text("")
            with mock.patch.object(ctl_client, "detect_ctl_backend", return_value="upstream"), \
                 mock.patch.object(ctl_client.Path, "home", return_value=fake_home), \
                 mock.patch.object(ctl_client.ReimsCtlClient, "_required_qemu_links",
                                   return_value=["qemu-system-x86_64", "qemu-img"]), \
                 mock.patch("os.path.isfile", return_value=True), \
                 mock.patch("os.access", return_value=True), \
                 mock.patch.object(ctl_client.subprocess, "run") as run_mock:
                client = self._make_client()
                client._ensure_upstream_qemu_links()
            run_mock.assert_called_once()
            self.assertEqual(run_mock.call_args.args[0], ["/usr/bin/reims-ctl-env-setup"])

    def test_required_qemu_links_covers_every_packaged_binary(self):
        """A lista vem do que o pacote realmente instalou em /usr/lib/reims."""
        with tempfile.TemporaryDirectory() as tmp:
            qemu_dir = Path(tmp) / "reims"
            qemu_dir.mkdir()
            for name in ("qemu-system-x86_64", "qemu-img", "qemu-io", "reims-vgpu-compile"):
                (qemu_dir / name).write_text("")

            real_path = ctl_client.Path

            def fake_path(value, *args, **kwargs):
                if str(value) == "/usr/lib/reims":
                    return qemu_dir
                return real_path(value, *args, **kwargs)

            with mock.patch.object(ctl_client, "Path", side_effect=fake_path):
                names = ctl_client.ReimsCtlClient._required_qemu_links()

        self.assertEqual(
            sorted(names),
            ["qemu-img", "qemu-io", "qemu-system-x86_64"],
            "only qemu-* binaries must be required (not reims-vgpu-compile)",
        )

    def test_required_qemu_links_falls_back_without_package_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            real_path = ctl_client.Path
            missing = Path(tmp) / "does-not-exist"

            def fake_path(value, *args, **kwargs):
                if str(value) == "/usr/lib/reims":
                    return missing
                return real_path(value, *args, **kwargs)

            with mock.patch.object(ctl_client, "Path", side_effect=fake_path):
                names = ctl_client.ReimsCtlClient._required_qemu_links()
        self.assertEqual(names, ["qemu-system-x86_64", "qemu-img"])

    def test_force_fullscreen_rewrites_existing_vm_toml(self):
        """VMs criadas antes da regra têm borderless=false; o start corrige."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            vm_dir = home / ".local" / "share" / "reims-ctl" / "vms" / "Old-VM"
            vm_dir.mkdir(parents=True)
            toml = vm_dir / "vm.toml"
            toml.write_text('[display]\nresolution = "1920x1080"\nborderless = false\n\n[q35]\nport = 3\n')

            client = ReimsCtlClient.__new__(ReimsCtlClient)
            with mock.patch.object(ctl_client.Path, "home", return_value=home):
                client._force_fullscreen("Old-VM")

            text = toml.read_text()
            self.assertIn("borderless = true", text)
            self.assertIn('[q35]', text, "o resto do arquivo deve ser preservado")

    def test_force_fullscreen_keeps_already_fullscreen_vm(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            vm_dir = home / ".local" / "share" / "reims-ctl" / "vms" / "New-VM"
            vm_dir.mkdir(parents=True)
            toml = vm_dir / "vm.toml"
            original = '[display]\nborderless = true\n'
            toml.write_text(original)

            client = ReimsCtlClient.__new__(ReimsCtlClient)
            with mock.patch.object(ctl_client.Path, "home", return_value=home):
                client._force_fullscreen("New-VM")

            self.assertEqual(toml.read_text(), original)

    def test_force_fullscreen_adds_key_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            vm_dir = home / ".local" / "share" / "reims-ctl" / "vms" / "NoKey"
            vm_dir.mkdir(parents=True)
            toml = vm_dir / "vm.toml"
            toml.write_text('[display]\nresolution = "2560x1440"\n\n[q35]\nport = 3\n')

            client = ReimsCtlClient.__new__(ReimsCtlClient)
            with mock.patch.object(ctl_client.Path, "home", return_value=home):
                client._force_fullscreen("NoKey")

            text = toml.read_text()
            self.assertIn("borderless = true", text)
            self.assertIn('[display]', text)

    def test_force_fullscreen_is_safe_without_vm_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            client = ReimsCtlClient.__new__(ReimsCtlClient)
            with mock.patch.object(ctl_client.Path, "home", return_value=home):
                client._force_fullscreen("Does-Not-Exist")  # não pode levantar

    # --- The reported bug: bash flags sent to the Rust reims-ctl --------------
    #
    # Reported symptom: "Erro ao criar máquina virtual / Falha ao criar máquina
    # virtual" with `error: unexpected argument '--memory-mib' found`. The
    # backend was detected as "desktop" and create sent `--memory-mib=` /
    # `--disk-gb=` to the Rust binary. These rules guarantee the outcome is the
    # created VM, not the flag error.

    def _bare_client(self, backend: str = "desktop") -> ReimsCtlClient:
        client = ReimsCtlClient.__new__(ReimsCtlClient)
        client.binary_path = "/usr/bin/reims-ctl"
        client.mock = False
        client.backend = backend
        client._show_cache = {}
        client._qemu_links_attempt_at = None
        return client

    def test_create_vm_retries_with_upstream_flags_after_memory_mib_rejection(self):
        req = NewVmRequest(
            name="macOS-Tahoe",
            macos_release="tahoe",
            cpus=6,
            memory_mib=8192,
            disk_size_gb=100,
        )
        client = self._bare_client("desktop")
        rejected = (
            1,
            "error: unexpected argument '--memory-mib' found\n"
            "tip: a similar argument exists: '--memory'",
        )
        created = (0, "created macOS-Tahoe")

        with mock.patch.object(
            ReimsCtlClient,
            "_stream_create_command",
            side_effect=[rejected, created],
        ) as stream, mock.patch.object(ReimsCtlClient, "_ensure_upstream_qemu_links"):
            self.assertTrue(client.create_vm(req))

        first_cmd = stream.call_args_list[0].args[0]
        second_cmd = stream.call_args_list[1].args[0]
        self.assertIn("--memory-mib=8192", first_cmd)
        self.assertEqual(
            second_cmd,
            ctl_client.build_upstream_create_cmd("/usr/bin/reims-ctl", req),
            "o retry precisa usar as flags do reims-ctl Rust",
        )
        self.assertIn("--memory", second_cmd)
        self.assertEqual(client.backend, "upstream")

    def test_create_vm_retries_when_the_rejection_is_not_the_last_line(self):
        """O erro real vem seguido de tip/usage/for more info; o último line era só o aviso."""
        req = NewVmRequest(
            name="macOS-Tahoe",
            macos_release="tahoe",
            cpus=6,
            memory_mib=8192,
            disk_size_gb=100,
        )
        client = self._bare_client("desktop")
        full_error = (
            "error: unexpected argument '--memory-mib' found\n"
            "tip: a similar argument exists: '--memory'\n"
            "Usage: reims-desktop-ctl create --cpus <CPUS> --memory <MEMORY> [NAME]\n"
            "For more information, try '--help'."
        )
        last_line = "For more information, try '--help'."
        calls = []

        def fake_stream(cmd, req, progress_callback, timeout_sec=600):
            calls.append(cmd)
            if len(calls) == 1:
                client._last_create_output = full_error
                return 1, last_line
            return 0, "created macOS-Tahoe"

        with mock.patch.object(ReimsCtlClient, "_stream_create_command", side_effect=fake_stream), \
             mock.patch.object(ReimsCtlClient, "_ensure_upstream_qemu_links"):
            self.assertTrue(client.create_vm(req))
        self.assertEqual(len(calls), 2)
        self.assertEqual(client.backend, "upstream")

    def test_create_vm_does_not_retry_unrelated_failures(self):
        req = NewVmRequest(
            name="macOS-Tahoe",
            macos_release="tahoe",
            cpus=6,
            memory_mib=8192,
            disk_size_gb=100,
        )
        client = self._bare_client("desktop")
        with mock.patch.object(
            ReimsCtlClient,
            "_stream_create_command",
            return_value=(1, "qemu-img is missing: reinstall with scripts/install-ctl.sh"),
        ) as stream:
            self.assertFalse(client.create_vm(req))
        self.assertEqual(stream.call_count, 1)
        self.assertEqual(client.backend, "desktop")

    def test_list_gpus_reads_upstream_output_even_if_backend_says_desktop(self):
        """No sample GPU: the real output is read, not replaced."""
        client = self._bare_client("desktop")
        with mock.patch.object(ctl_client.subprocess, "run") as run:
            run.return_value = mock.Mock(
                returncode=0,
                stdout=" 1. NVIDIA GeForce RTX 4070  [10de:2786]  /icd/nv-vk64.json\n",
                stderr="",
            )
            gpus = client.list_gpus()
        self.assertEqual(len(gpus), 1)
        self.assertEqual(gpus[0].name, "NVIDIA GeForce RTX 4070")
        self.assertEqual(gpus[0].vendor_id, 0x10DE)
        self.assertEqual(gpus[0].device_id, 0x2786)
        self.assertTrue(gpus[0].is_default)

    def test_list_gpus_returns_empty_instead_of_mock_on_error(self):
        """`NVIDIA GeForce RTX 4070` was the mocked value; it must never leak."""
        client = self._bare_client("desktop")
        with mock.patch.object(ctl_client.subprocess, "run", side_effect=FileNotFoundError("no ctl")):
            self.assertEqual(client.list_gpus(), [])

    def test_build_upstream_create_cmd_extended_flags(self):
        req = NewVmRequest(
            name="Tahoe-Pro",
            macos_release="tahoe",
            cpus=8,
            memory_mib=16384,
            disk_size_gb=128,
            offline_installer=True,
            graphics="vmware-svga",
            displays=2,
            resolution="2560x1440",
            borderless=True,
            audio_enabled=False,
            network_enabled=False,
            ssh_port=2222,
            mac_address="52:54:00:11:22:33",
            logs_enabled=True,
        )
        cmd = ctl_client.build_upstream_create_cmd("/usr/bin/reims-ctl", req)
        for flag in (
            "--offline",
            "--graphics",
            "vmware-svga",
            "--displays",
            "2",
            "--resolution",
            "2560x1440",
            "--borderless",
            "--audio",
            "--network",
            "--ssh-port",
            "2222",
            "--mac",
            "52:54:00:11:22:33",
            "--logs",
        ):
            self.assertIn(flag, cmd)

    def test_build_upstream_set_cmd_and_parse_toml(self):
        data = {
            "cpus": 6,
            "memory_mib": 12288,
            "graphics": "reims-vgpu",
            "stop_timeout_secs": 45,
            "extra_args": ["-device", "virtio-rng-pci"],
            "extra_env": {"REIMS_VGPU_WINDOW": "0"},
            "display": {
                "count": 3,
                "resolution": "3840x2160",
                "borderless": True,
                "capture": False,
            },
            "gpu": {"name": "RTX 4070"},
            "audio": {"enabled": True, "backend": "none"},
            "network": {"enabled": True, "ssh_port": 2222, "mac": "52:54:00:aa:bb:cc"},
            "logs": {"enabled": True, "level": "debug"},
            "q35": {"disk_controller": "nvme"},
        }
        settings = ctl_client.parse_vm_toml_data(data)
        self.assertEqual(settings.displays, 3)
        self.assertFalse(settings.capture)
        self.assertEqual(settings.audio_backend, "none")
        self.assertEqual(settings.log_level, "debug")
        self.assertEqual(settings.mac_address, "52:54:00:aa:bb:cc")
        self.assertEqual(settings.stop_timeout_secs, 45)
        self.assertEqual(settings.extra_env, {"REIMS_VGPU_WINDOW": "0"})

        with mock.patch.object(
            ctl_client, "_set_help_text", return_value="  --capture [<CAPTURE>]"
        ):
            cmd = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "Tahoe", settings)
        self.assertIn("--displays", cmd)
        self.assertIn("3", cmd)
        self.assertIn("--capture", cmd)
        self.assertIn("--audio-backend", cmd)
        self.assertIn("none", cmd)
        self.assertIn("--log-level", cmd)
        self.assertIn("debug", cmd)
        self.assertIn("--mac", cmd)
        self.assertIn("--stop-timeout", cmd)
        self.assertIn("--extra-args", cmd)
        self.assertIn("--env", cmd)
        self.assertIn("REIMS_VGPU_WINDOW=0", cmd)

    def test_build_upstream_set_cmd_omits_capture_when_the_cli_lacks_it(self):
        """Current upstream `reims-ctl set` has no `--capture`.

        Sending it made every save fail with
        `error: unexpected argument '--capture' found`, and no setting was
        applied. The command must follow the flags the CLI advertises.
        """
        settings = ctl_client.parse_vm_toml_data(
            {
                "cpus": 6,
                "memory_mib": 12288,
                "graphics": "reims-vgpu",
                "display": {"count": 1, "resolution": "1920x1080", "capture": False},
            }
        )
        help_without_capture = (
            "Usage: reims-ctl set [OPTIONS] <NAME>\n"
            "      --cpus <CPUS>\n"
            "      --memory <MEMORY>\n"
            "      --audio [<AUDIO>]\n"
        )
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_without_capture):
            cmd = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "Tahoe", settings)
        self.assertNotIn("--capture", cmd)
        self.assertIn("--cpus", cmd)
        self.assertIn("--audio", cmd)

    def test_build_upstream_set_cmd_ignores_capture_in_descriptions(self):
        """A help sentence mentioning capture is not the `--capture` option."""
        settings = ctl_client.parse_vm_toml_data({"cpus": 4, "memory_mib": 8192})
        help_text = (
            "Usage: reims-ctl set [OPTIONS] <NAME>\n"
            "      --cpus <CPUS>\n"
            "The display's capture mode is not an option here.\n"
        )
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            cmd = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "Tahoe", settings)
        self.assertNotIn("--capture", cmd)


    def test_mock_maintenance_and_passthrough_methods(self):
        client = ReimsCtlClient(mock=True)
        settings = client.get_vm_settings("macOS-Tahoe-Dev")
        settings.displays = 2
        settings.capture = False
        settings.audio_backend = "none"
        updated = client.update_vm_settings("macOS-Tahoe-Dev", settings)
        self.assertEqual(updated.displays, 2)
        self.assertFalse(updated.capture)

        self.assertIn("attached", client.insert_installer("macOS-Tahoe-Dev", "/tmp/BaseSystem.dmg"))
        self.assertIn("removed", client.eject_installer("macOS-Tahoe-Dev"))
        self.assertIn("OpenCore", client.update_opencore("macOS-Tahoe-Dev", boot_selection=True))
        self.assertTrue(client.generate_report("macOS-Tahoe-Dev").endswith(".zip"))

        usbs = client.list_usb_devices("macOS-Tahoe-Dev")
        self.assertGreaterEqual(len(usbs), 1)
        client.change_usb_devices("macOS-Tahoe-Dev", add=[usbs[0]["id"]])
        self.assertTrue(client.list_usb_devices("macOS-Tahoe-Dev")[0]["attached"])

        disks = client.list_host_disks("macOS-Tahoe-Dev")
        self.assertGreaterEqual(len(disks), 1)
        client.change_host_disks("macOS-Tahoe-Dev", add=[disks[0]["path"]])
        self.assertTrue(client.list_host_disks("macOS-Tahoe-Dev")[0]["attached"])

        dls = client.list_downloads()
        self.assertGreaterEqual(len(dls), 1)
        client.delete_download(dls[0]["name"])
        self.assertEqual(len(client.list_downloads()), 0)

    def test_resize_vm_disk_mock(self):
        client = ReimsCtlClient(mock=True)
        # macOS-Sequoia-Test is stopped at 80.0 GB by default
        new_size = client.resize_vm_disk("macOS-Sequoia-Test", add_gb=40)
        self.assertEqual(new_size, 120.0)
        vm = next(v for v in client.list_vms() if v.name == "macOS-Sequoia-Test")
        self.assertEqual(vm.disk_size_gb, 120.0)

        # Target total size works when larger
        new_size2 = client.resize_vm_disk("macOS-Sequoia-Test", new_size_gb=200)
        self.assertEqual(new_size2, 200.0)

        # Shrinking is rejected
        with self.assertRaises(ValueError):
            client.resize_vm_disk("macOS-Sequoia-Test", new_size_gb=100)

        # Running VM cannot be resized
        with self.assertRaises(RuntimeError):
            client.resize_vm_disk("macOS-Tahoe-Dev", add_gb=20)

        # Unknown VM raises FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            client.resize_vm_disk("No-Such-VM", add_gb=20)

    def test_resize_vm_disk_real_with_qemu_img(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            disk_file = Path(tmpdir) / "disk.qcow2"
            disk_file.write_bytes(b"qcow2")
            cfg_file = Path(tmpdir) / "config.json"
            cfg_file.write_text(json.dumps({"disk_size_gb": 80.0}), encoding="utf-8")

            client = ReimsCtlClient(binary_path="/usr/bin/reims-ctl", mock=False)
            client.mock = False
            vm = VmInfo(
                name="Tahoe-Test",
                status=VmStatus.STOPPED,
                cpus=4,
                memory_mib=8192,
                disk_path=str(disk_file),
                disk_size_gb=80.0,
            )
            info_proc = mock.Mock(
                returncode=0,
                stdout=json.dumps({"virtual-size": 80 * (1024 ** 3)}),
                stderr="",
            )
            resize_proc = mock.Mock(returncode=0, stdout="Image resized.", stderr="")

            with (
                mock.patch.object(client, "list_vms", return_value=[vm]),
                mock.patch("reims_gui.core.ctl_client.shutil.which", return_value="/usr/bin/qemu-img"),
                mock.patch("reims_gui.core.ctl_client.subprocess.run", side_effect=[info_proc, resize_proc]) as run_mock,
            ):
                result = client.resize_vm_disk("Tahoe-Test", add_gb=50)

            self.assertEqual(result, 130.0)
            self.assertEqual(run_mock.call_count, 2)
            self.assertEqual(run_mock.call_args_list[1].args[0], ["/usr/bin/qemu-img", "resize", str(disk_file), "+50G"])
            updated_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(updated_cfg["disk_size_gb"], 130.0)


class TestGoldenGateBackend(unittest.TestCase):
    """Golden Gate VMs are built and registered by `reims-golden-gate build`."""

    def _bare_client(self) -> ReimsCtlClient:
        client = ReimsCtlClient.__new__(ReimsCtlClient)
        client.binary_path = "/usr/bin/reims-ctl"
        client.mock = False
        client.backend = "upstream"
        client._show_cache = {}
        client._qemu_links_attempt_at = None
        client._last_create_output = ""
        return client

    def test_build_golden_gate_create_cmd(self):
        req = NewVmRequest(
            name="Golden-Gate",
            macos_release="golden-gate",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=100,
            gpu=GpuDevice(
                name="NVIDIA GeForce RTX 3060 Laptop GPU",
                vendor_id=0x10DE,
                device_id=0x2520,
            ),
            ipsw="/tmp/UniversalMac_27.2.1_26B131_Restore.ipsw",
            ssh_port=2222,
            resolution="1920x1080",
        )
        cmd = ctl_client.build_golden_gate_create_cmd("/usr/bin/reims-golden-gate", req)
        self.assertEqual(
            cmd[:4],
            [
                "/usr/bin/reims-golden-gate",
                "build",
                "--ipsw",
                "/tmp/UniversalMac_27.2.1_26B131_Restore.ipsw",
            ],
        )
        self.assertEqual(cmd[cmd.index("--name") + 1], "Golden-Gate")
        self.assertEqual(cmd[cmd.index("--cpus") + 1], "4")
        self.assertEqual(cmd[cmd.index("--memory") + 1], "8G")
        self.assertEqual(
            cmd[cmd.index("--gpu") + 1],
            "NVIDIA GeForce RTX 3060 Laptop GPU",
        )
        self.assertEqual(cmd[cmd.index("--resolution") + 1], "1920x1080")
        self.assertEqual(cmd[cmd.index("--borderless") + 1], "true")
        out_dir = cmd[cmd.index("--out-dir") + 1]
        self.assertTrue(out_dir.endswith("reims-ctl/golden-gate/Golden-Gate"), out_dir)
        self.assertTrue(ctl_client.is_golden_gate_release("golden-gate"))
        self.assertTrue(ctl_client.is_golden_gate_release("Golden Gate"))
        self.assertTrue(ctl_client.is_golden_gate_release("27"))
        self.assertFalse(ctl_client.is_golden_gate_release("tahoe"))

    def test_create_golden_gate_requires_ipsw(self):
        client = self._bare_client()
        req = NewVmRequest(
            name="Golden-Gate",
            macos_release="golden-gate",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=100,
            ipsw=None,
        )
        self.assertFalse(client.create_vm(req))

    def test_create_golden_gate_invokes_helper_with_long_timeout(self):
        client = self._bare_client()
        req = NewVmRequest(
            name="Golden-Gate",
            macos_release="golden-gate",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=100,
            ipsw="/tmp/UniversalMac_27.2.1_26B131_Restore.ipsw",
        )
        with mock.patch.object(
            ReimsCtlClient,
            "_find_golden_gate_binary",
            return_value="/usr/bin/reims-golden-gate",
        ), mock.patch.object(
            ReimsCtlClient,
            "_stream_create_command",
            return_value=(0, "registered in reims-ctl"),
        ) as stream:
            self.assertTrue(client.create_vm(req))
        cmd = stream.call_args.args[0]
        self.assertEqual(cmd[0], "/usr/bin/reims-golden-gate")
        self.assertEqual(cmd[1], "build")
        self.assertIn("--ipsw", cmd)
        self.assertEqual(stream.call_args.kwargs.get("timeout_sec"), 21600)

    def test_create_golden_gate_missing_helper_fails_cleanly(self):
        client = self._bare_client()
        req = NewVmRequest(
            name="Golden-Gate",
            macos_release="golden-gate",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=100,
            ipsw="/tmp/UniversalMac_27.2.1_26B131_Restore.ipsw",
        )
        with mock.patch.object(ReimsCtlClient, "_find_golden_gate_binary", return_value=None):
            self.assertFalse(client.create_vm(req))


if __name__ == "__main__":
    unittest.main()

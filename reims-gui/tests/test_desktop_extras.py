"""Tests for the VM configuration features added to the Control Center."""
from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("REIMS_GUI_TEST_MODE", "1")

from reims_gui.core import ctl_client
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import GpuDevice, NewVmRequest, VmSettings


class TestUpstreamNetworkAndDisplayOptions(unittest.TestCase):
    def test_parse_refresh_rate_and_forwards_from_toml(self):
        data = {
            "cpus": 4,
            "memory_mib": 8192,
            "display": {
                "count": 2,
                "resolution": "1920x1080,2560x1440",
                "refresh_rate": 59.94,
            },
            "network": {
                "enabled": True,
                "mac": "52:54:00:aa:bb:cc",
                "ssh_port": 2222,
                "forwards": [
                    {
                        "protocol": "tcp",
                        "bind": "all",
                        "host_port": 1445,
                        "guest_port": 445,
                    },
                    {
                        "protocol": "udp",
                        "bind": "loopback",
                        "host_port": 5353,
                        "guest_addr": "10.0.2.15",
                        "guest_port": 5353,
                    },
                ],
            },
            "extra_env": {},
        }
        settings = ctl_client.parse_vm_toml_data(data)
        self.assertEqual(settings.refresh_rate, "59.94")
        self.assertEqual(
            settings.forwards,
            ["tcp:0.0.0.0:1445-:445", "udp:127.0.0.1:5353-10.0.2.15:5353"],
        )

    def test_parse_refresh_rate_integer_and_missing(self):
        s = ctl_client.parse_vm_toml_data({"display": {"refresh_rate": 60}})
        self.assertEqual(s.refresh_rate, "60")
        s2 = ctl_client.parse_vm_toml_data({"display": {}})
        self.assertEqual(s2.refresh_rate, "")
        self.assertEqual(s2.forwards, [])

    def test_build_create_cmd_includes_new_flags(self):
        req = NewVmRequest(
            name="Arm64",
            macos_release="tahoe",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=64,
            ipsw="latest",
            prev_lang="pt-BR:0",
            refresh_rate="60",
            forwards=["tcp:0.0.0.0:1445-:445"],
        )
        cmd = ctl_client.build_upstream_create_cmd("/usr/bin/reims-ctl", req)
        self.assertIn("--ipsw", cmd)
        self.assertIn("--prev-lang", cmd)
        self.assertIn("pt-BR:0", cmd)
        self.assertIn("--refresh-rate", cmd)
        self.assertIn("60", cmd)
        self.assertIn("--forward", cmd)
        self.assertIn("tcp:0.0.0.0:1445-:445", cmd)

    def test_build_create_cmd_opencore_path(self):
        req = NewVmRequest(
            name="OC",
            macos_release="tahoe",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=64,
            opencore_path="/tmp/opencore.qcow2",
        )
        cmd = ctl_client.build_upstream_create_cmd("/usr/bin/reims-ctl", req)
        self.assertIn("--opencore", cmd)
        self.assertIn("/tmp/opencore.qcow2", cmd)

    def test_build_set_cmd_includes_refresh_rate_and_forwards(self):
        settings = ctl_client.parse_vm_toml_data(
            {
                "cpus": 4,
                "memory_mib": 8192,
                "display": {"refresh_rate": 60},
                "network": {
                    "forwards": [
                        {"protocol": "tcp", "bind": "all", "host_port": 1445, "guest_port": 445}
                    ]
                },
            }
        )
        help_text = "Usage: reims-ctl set\n  --capture\n  --refresh-rate <HZ|auto>\n  --forward <FORWARD>\n"
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            cmd = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "vm", settings)
        self.assertIn("--refresh-rate", cmd)
        self.assertIn("60", cmd)
        self.assertIn("--forward", cmd)
        self.assertIn("tcp:0.0.0.0:1445-:445", cmd)

    def test_build_set_cmd_clears_forwards_with_none(self):
        settings = VmSettings(forwards=[])
        help_text = "Usage: reims-ctl set\n  --forward <FORWARD>\n"
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            cmd = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "vm", settings)
        idx = cmd.index("--forward")
        self.assertEqual(cmd[idx + 1], "none")

    def test_build_set_cmd_omits_flags_on_old_cli(self):
        settings = VmSettings(refresh_rate="60", forwards=["tcp:0.0.0.0:1445-:445"])
        help_text = "Usage: reims-ctl set\n  --cpus <CPUS>\n"
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            cmd = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "vm", settings)
        self.assertNotIn("--refresh-rate", cmd)
        self.assertNotIn("--forward", cmd)

    def test_shared_folder_renders_to_extra_args_and_roundtrips(self):
        import shlex

        settings = VmSettings(
            extra_args="-device virtio-rng-pci",
            shared_folder="/home/user/Minha Pasta",
        )
        help_text = "Usage: reims-ctl set\n  --capture [<CAPTURE>]\n"
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            cmd = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "Tahoe", settings)
        self.assertIn("--extra-args", cmd)
        extra_value = cmd[cmd.index("--extra-args") + 1]
        tokens = shlex.split(extra_value)
        self.assertIn("-device", tokens)
        self.assertIn("virtio-rng-pci", tokens)
        self.assertIn("-drive", tokens)
        drive = tokens[tokens.index("-drive") + 1]
        self.assertIn("file=fat:rw:/home/user/Minha Pasta", drive)
        self.assertIn("format=raw", drive)
        self.assertIn("id=reims-shared-folder", drive)
        self.assertIn("usb-storage,drive=reims-shared-folder,bus=xhci.0", tokens)

        parsed = ctl_client.parse_vm_toml_data(
            {"cpus": 4, "memory_mib": 8192, "extra_args": tokens}
        )
        self.assertEqual(parsed.shared_folder, "/home/user/Minha Pasta")
        self.assertEqual(parsed.extra_args, "-device virtio-rng-pci")

        # Removing the shared folder removes the generated QEMU args.
        settings.shared_folder = ""
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            cleared = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "Tahoe", settings)
        cleared_tokens = shlex.split(cleared[cleared.index("--extra-args") + 1])
        self.assertEqual(cleared_tokens, ["-device", "virtio-rng-pci"])

        # No user args and no shared folder sends an explicit empty value.
        empty_settings = VmSettings(extra_args="", shared_folder="")
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            empty_cmd = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "Tahoe", empty_settings)
        self.assertEqual(empty_cmd[empty_cmd.index("--extra-args") + 1], "")

    def test_shared_folder_does_not_duplicate_previously_saved_args(self):
        import shlex

        settings = VmSettings(
            extra_args="",
            shared_folder="/srv/share",
        )
        help_text = "Usage: reims-ctl set\n  --capture [<CAPTURE>]\n"
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            cmd1 = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "Tahoe", settings)
        tokens1 = shlex.split(cmd1[cmd1.index("--extra-args") + 1])
        settings.extra_args = " ".join(shlex.quote(tok) for tok in tokens1)
        with mock.patch.object(ctl_client, "_set_help_text", return_value=help_text):
            cmd2 = ctl_client.build_upstream_set_cmd("/usr/bin/reims-ctl", "Tahoe", settings)
        tokens2 = shlex.split(cmd2[cmd2.index("--extra-args") + 1])
        self.assertEqual(tokens1, tokens2)

    def test_mock_settings_roundtrip_forwards_and_refresh_rate(self):
        client = ReimsCtlClient(mock=True)
        settings = client.get_vm_settings("macOS-Tahoe-Dev")
        settings.refresh_rate = "60"
        settings.forwards = ["tcp:0.0.0.0:1445-:445"]
        updated = client.update_vm_settings("macOS-Tahoe-Dev", settings)
        self.assertEqual(updated.refresh_rate, "60")
        self.assertEqual(updated.forwards, ["tcp:0.0.0.0:1445-:445"])

    def test_mock_snapshots_crud(self):
        client = ReimsCtlClient(mock=True)
        before = client.list_snapshots("macOS-Sequoia-Test")
        self.assertEqual(before, [])
        msg = client.create_snapshot("macOS-Sequoia-Test", "clean")
        self.assertIn("clean", msg)
        snaps = client.list_snapshots("macOS-Sequoia-Test")
        self.assertEqual([s["name"] for s in snaps], ["clean"])
        client.rename_snapshot("macOS-Sequoia-Test", "clean", "renamed")
        self.assertEqual(client.list_snapshots("macOS-Sequoia-Test")[0]["name"], "renamed")
        self.assertIn("restored", client.restore_snapshot("macOS-Sequoia-Test", "renamed"))
        client.delete_snapshot("macOS-Sequoia-Test", "renamed")
        self.assertEqual(client.list_snapshots("macOS-Sequoia-Test"), [])

    def test_mock_backups_crud_and_restore(self):
        client = ReimsCtlClient(mock=True)
        self.assertEqual(client.list_backups("macOS-Sequoia-Test"), [])
        created = client.create_backup("macOS-Sequoia-Test", "before-update")
        self.assertEqual(created["label"], "before-update")
        backups = client.list_backups("macOS-Sequoia-Test")
        self.assertEqual([b["id"] for b in backups], [created["id"]])
        restored = client.restore_backup("macOS-Sequoia-Test", created["id"])
        self.assertTrue(restored["ok"])
        client.delete_backup("macOS-Sequoia-Test", created["id"])
        self.assertEqual(client.list_backups("macOS-Sequoia-Test"), [])
        # Running VM is refused for backup creation and restore.
        with self.assertRaises(RuntimeError):
            client.create_backup("macOS-Tahoe-Dev", "live")

    def test_list_snapshots_parses_upstream_table(self):
        client = ReimsCtlClient.__new__(ReimsCtlClient)
        client.mock = False
        client.binary_path = "/usr/bin/reims-ctl"
        client.backend = "upstream"
        client._show_cache = {}
        output = (
            "name          taken                space\n"
            "before       2026-01-10 12:00:00  1.2 GB\n"
            "not in snapshots: /dev/sdb (host disk)\n"
        )
        with mock.patch.object(ctl_client.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout=output, stderr="")
            snaps = client.list_snapshots("Tahoe")
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["name"], "before")
        self.assertEqual(snaps[0]["taken"], "2026-01-10 12:00:00")
        self.assertEqual(snaps[0]["space"], "1.2 GB")


class TestDesktopDialogsExtras(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets

        cls.app = None
        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_new_vm_dialog_reads_extended_fields(self):
        from reims_gui.ui.dialogs.new_vm_dialog import NewVmDialog

        dlg = NewVmDialog(available_gpus=[], host_ram_gb=16)
        dlg.txt_refresh_rate.setText("60")
        dlg.txt_ipsw.setText("/tmp/arm64.ipsw")
        dlg.txt_opencore.setText("/tmp/opencore.qcow2")
        dlg.txt_prev_lang.setText("pt-BR:0")
        dlg.txt_forwards.setPlainText("tcp:0.0.0.0:1445-:445\ntcp:127.0.0.1:2222-:22")
        dlg.chk_logs.setChecked(True)
        req = dlg.get_request()
        self.assertEqual(req.refresh_rate, "60")
        self.assertEqual(req.ipsw, "/tmp/arm64.ipsw")
        self.assertEqual(req.opencore_path, "/tmp/opencore.qcow2")
        self.assertEqual(req.prev_lang, "pt-BR:0")
        self.assertEqual(
            req.forwards,
            ["tcp:0.0.0.0:1445-:445", "tcp:127.0.0.1:2222-:22"],
        )
        self.assertTrue(req.logs_enabled)
        dlg.close()

    def test_vm_settings_dialog_forwards_refresh_usb_disks(self):
        from reims_gui.ui.dialogs.vm_settings_dialog import VmSettingsDialog

        client = ReimsCtlClient(mock=True)
        settings = client.get_vm_settings("macOS-Tahoe-Dev")
        settings.refresh_rate = "59.94"
        settings.forwards = ["tcp:0.0.0.0:1445-:445"]
        dlg = VmSettingsDialog(
            vm_name="macOS-Tahoe-Dev",
            settings=settings,
            available_gpus=client.list_gpus(),
            client=client,
        )
        result = dlg.get_settings()
        self.assertEqual(result.refresh_rate, "59.94")
        self.assertEqual(result.forwards, ["tcp:0.0.0.0:1445-:445"])

        self.assertGreaterEqual(len(dlg._usb_devices), 1)
        dlg._handle_usb_toggle()
        self.assertTrue(client.list_usb_devices("macOS-Tahoe-Dev")[0]["attached"])

        self.assertGreaterEqual(len(dlg._host_disks), 1)
        dlg._handle_disk_toggle()
        self.assertTrue(client.list_host_disks("macOS-Tahoe-Dev")[0]["attached"])

        # Shared folder field roundtrip + validation.
        dlg.txt_shared_folder.setText("/tmp")
        result = dlg.get_settings()
        self.assertEqual(result.shared_folder, "/tmp")
        self.assertTrue(dlg._shared_folder_is_valid())

        with mock.patch("reims_gui.ui.dialogs.vm_settings_dialog.QMessageBox") as box:
            dlg.txt_shared_folder.setText("relative/path")
            self.assertFalse(dlg._shared_folder_is_valid())
            self.assertTrue(box.warning.called)
            dlg.txt_shared_folder.setText("/tmp/with,comma")
            self.assertFalse(dlg._shared_folder_is_valid())
            dlg.txt_shared_folder.setText("")
            self.assertTrue(dlg._shared_folder_is_valid())
        dlg.close()

    def test_snapshots_and_downloads_dialogs_build(self):
        from reims_gui.ui.dialogs.downloads_dialog import DownloadsDialog
        from reims_gui.ui.dialogs.snapshots_dialog import SnapshotsDialog

        client = ReimsCtlClient(mock=True)
        snap_dlg = SnapshotsDialog("macOS-Tahoe-Dev", client)
        self.assertGreaterEqual(len(snap_dlg._snapshots), 1)
        snap_dlg.txt_snapshot_name.setText("unit-test")
        with mock.patch("reims_gui.ui.dialogs.snapshots_dialog.QMessageBox"):
            snap_dlg._handle_create()
        self.assertIn("unit-test", [s["name"] for s in snap_dlg._snapshots])
        snap_dlg.close()
        # Backups tab uses the shared backup manager (stopped VM).
        bkp_dlg = SnapshotsDialog("macOS-Sequoia-Test", client)
        bkp_dlg.txt_backup_label.setText("bkp-unit")
        with mock.patch("reims_gui.ui.dialogs.snapshots_dialog.QMessageBox"):
            bkp_dlg._handle_create_backup()
        self.assertIn("bkp-unit", [b["label"] for b in bkp_dlg._backups])
        with mock.patch("reims_gui.ui.dialogs.snapshots_dialog.QMessageBox") as box:
            box.question.return_value = box.StandardButton.Yes
            bkp_dlg._handle_restore_backup()
            self.assertTrue(box.information.called)
        with mock.patch("reims_gui.ui.dialogs.snapshots_dialog.QMessageBox") as box:
            box.question.return_value = box.StandardButton.Yes
            bkp_dlg._handle_delete_backup()
        self.assertEqual(bkp_dlg._backups, [])
        bkp_dlg.close()

        dl = DownloadsDialog(client)
        self.assertGreaterEqual(len(dl._items), 1)
        dl._handle_delete()
        self.assertEqual(dl._items, [])
        dl.close()


if __name__ == "__main__":
    unittest.main()

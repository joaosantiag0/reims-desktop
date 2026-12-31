"""Tests for per-version reims-ctl capability detection and command filtering."""
from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reims_gui.core import version_caps
from reims_gui.core.ctl_client import (
    build_upstream_create_cmd,
    build_upstream_set_cmd,
)
from reims_gui.core.models import NewVmRequest, VmSettings


OLD_TOP = """reims-ctl

Commands:
  create      Create a VM
  list        List VMs
  set         Change settings
  show        Show a VM
  snapshot    Snapshots
  start       Start a VM
  stop        Stop a VM
"""
OLD_CREATE = """Usage: reims-ctl create [OPTIONS] <NAME>
      --cpus <CPUS>
      --memory <MEMORY>
      --disk-size <DISK_SIZE>
      --macos <VERSION>
      --opencore <PATH>
      --installer <PATH>
      --graphics <GRAPHICS>
      --displays <N>
      --resolution <RES>
      --refresh-rate <HZ>
      --borderless <BOOL>
      --audio <BOOL>
      --network <BOOL>
      --ssh-port <PORT>
      --mac <MAC>
      --logs <BOOL>
      --gpu <GPU>
"""
OLD_SET = """Usage: reims-ctl set [OPTIONS] <NAME>
      --cpus <CPUS>
      --memory <MEMORY>
      --graphics <GRAPHICS>
      --gpu <GPU>
      --displays <N>
      --resolution <RES>
      --borderless <BOOL>
      --audio <BOOL>
      --audio-backend <BACKEND>
      --network <BOOL>
      --ssh-port <PORT>
      --mac <MAC>
      --disk-controller <CTRL>
      --logs <BOOL>
      --log-level <LEVEL>
      --stop-timeout <SECS>
      --extra-args <ARGS>
"""
NEW_SET = OLD_SET + """      --env <KEY=VALUE>
      --refresh-rate <HZ>
      --forward <FORWARD>
      --capture <BOOL>
"""
NEW_CREATE = OLD_CREATE + """      --prev-lang <LANG>
      --forward <FORWARD>
      --ipsw <IPSW>
"""


class TestCapabilitiesFromHelp(unittest.TestCase):
    def test_old_version_capabilities_and_filtering(self):
        caps = version_caps.capabilities_from_help(
            "old",
            "/fake/reims-ctl",
            top_help=OLD_TOP,
            create_help=OLD_CREATE,
            set_help=OLD_SET,
            start_help="Usage: reims-ctl start\n      --headless\n",
            stop_help="Usage: reims-ctl stop\n      --force\n      --timeout <T>\n",
            snapshot_help="Usage: reims-ctl snapshot\nCommands:\n  list\n  take\n  restore\n  delete\n",
        )
        sup = caps["supports"]
        self.assertTrue(sup["create_macos"])
        self.assertFalse(sup["create_prev_lang"])
        self.assertFalse(sup["create_forward"])
        self.assertFalse(sup["set_refresh_rate"])
        self.assertFalse(sup["set_forward"])
        self.assertFalse(sup["set_capture"])
        self.assertFalse(sup["set_env"])
        self.assertTrue(sup["snapshot"])
        self.assertFalse(sup["snapshot_rename"])

        req = NewVmRequest(
            name="OldVM",
            macos_release="tahoe",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=64,
            prev_lang="pt-BR:0",
            forwards=["tcp:127.0.0.1:2222-:22"],
        )
        cmd = build_upstream_create_cmd("/fake/reims-ctl", req, capabilities=caps)
        self.assertIn("--macos", cmd)
        self.assertNotIn("--prev-lang", cmd)
        self.assertNotIn("--forward", cmd)

        settings = VmSettings(
            refresh_rate="60",
            forwards=["tcp:127.0.0.1:2222-:22"],
            capture=True,
            extra_env={"FOO": "bar"},
        )
        set_cmd = build_upstream_set_cmd("/fake/reims-ctl", "OldVM", settings, capabilities=caps)
        self.assertIn("--cpus", set_cmd)
        self.assertNotIn("--refresh-rate", set_cmd)
        self.assertNotIn("--forward", set_cmd)
        self.assertNotIn("--capture", set_cmd)
        self.assertNotIn("--env", set_cmd)
        # extra-args is supported by OLD_SET, so it is still emitted.
        self.assertIn("--extra-args", set_cmd)

    def test_new_version_includes_new_flags(self):
        caps = version_caps.capabilities_from_help(
            "new",
            "/fake/reims-ctl",
            top_help=OLD_TOP,
            create_help=NEW_CREATE,
            set_help=NEW_SET,
            start_help="Usage: reims-ctl start\n      --headless\n      --env <E>\n      --extra-args <A>\n",
            stop_help="Usage: reims-ctl stop\n      --force\n      --timeout <T>\n",
            snapshot_help="Usage: reims-ctl snapshot\nCommands:\n  list\n  take\n  restore\n  go-back\n  rename\n  delete\n",
        )
        sup = caps["supports"]
        self.assertTrue(sup["create_prev_lang"])
        self.assertTrue(sup["set_refresh_rate"])
        self.assertTrue(sup["set_forward"])
        self.assertTrue(sup["set_env"])
        self.assertTrue(sup["start_env"])
        self.assertTrue(sup["snapshot_go_back"])
        self.assertTrue(sup["snapshot_rename"])

        req = NewVmRequest(
            name="NewVM",
            macos_release="tahoe",
            cpus=4,
            memory_mib=8192,
            disk_size_gb=64,
            prev_lang="pt-BR:0",
            forwards=["tcp:127.0.0.1:2222-:22"],
        )
        cmd = build_upstream_create_cmd("/fake/reims-ctl", req, capabilities=caps)
        self.assertIn("--prev-lang", cmd)
        self.assertIn("--forward", cmd)

        settings = VmSettings(
            refresh_rate="60",
            forwards=["tcp:127.0.0.1:2222-:22"],
            capture=True,
            extra_env={"FOO": "bar"},
        )
        set_cmd = build_upstream_set_cmd("/fake/reims-ctl", "NewVM", settings, capabilities=caps)
        self.assertIn("--refresh-rate", set_cmd)
        self.assertIn("--forward", set_cmd)
        self.assertIn("--capture", set_cmd)
        self.assertIn("--env", set_cmd)

    def test_desktop_fallback_capabilities(self):
        caps = version_caps.capabilities_from_help(
            "system",
            "/usr/bin/reims-desktop-ctl",
            top_help="Uso: reims-desktop-ctl {doctor|gpus|list|create}",
            create_help="--memory-mib --disk-gb --cpus --macos",
        )
        self.assertEqual(caps["backend"], "desktop")
        self.assertTrue(caps["supports"]["create_disk_size"])
        self.assertFalse(caps["supports"]["snapshot"])
        self.assertFalse(caps["supports"]["set_forward"])


class TestProbeCapabilities(unittest.TestCase):
    def test_probe_fake_binary_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "reims-ctl"
            script.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--help\" ]; then\n"
                "  echo 'reims-ctl'\n"
                "  echo 'Commands:'\n"
                "  echo '  create  Create a VM'\n"
                "  echo '  set     Set settings'\n"
                "  echo '  snapshot Snapshot'\n"
                "elif [ \"$1\" = \"create\" ]; then\n"
                "  echo '--cpus --memory --macos --prev-lang --forward'\n"
                "elif [ \"$1\" = \"set\" ]; then\n"
                "  echo '--cpus --memory --forward --env --extra-args'\n"
                "elif [ \"$1\" = \"snapshot\" ]; then\n"
                "  echo 'Commands:'\n"
                "  echo '  list'\n"
                "  echo '  take'\n"
                "  echo '  go-back'\n"
                "fi\n"
            )
            script.chmod(script.stat().st_mode | stat.S_IXUSR)
            version_caps.clear_cache()
            caps = version_caps.probe_capabilities(str(script), "fake")
            self.assertEqual(caps["version_id"], "fake")
            self.assertTrue(caps["supports"]["create_prev_lang"])
            self.assertTrue(caps["supports"]["set_forward"])
            self.assertTrue(caps["supports"]["snapshot_go_back"])
            self.assertFalse(caps["supports"]["set_refresh_rate"])
            # Cached probe changes only the requested version_id.
            with mock.patch.object(version_caps.subprocess, "run", side_effect=AssertionError("no second probe")):
                again = version_caps.probe_capabilities(str(script), "alias")
            self.assertEqual(again["version_id"], "alias")
            self.assertTrue(again["supports"]["set_forward"])

    def test_all_capabilities_has_every_feature(self):
        caps = version_caps.all_capabilities("mock")
        self.assertTrue(all(caps["supports"].values()))
        self.assertIn("mcp-server", caps["commands"])


class TestClientVersionCapabilities(unittest.TestCase):
    def test_mock_versions_include_capabilities(self):
        from reims_gui.core.ctl_client import ReimsCtlClient

        client = ReimsCtlClient(mock=True)
        versions = client.list_vgpu_versions()
        self.assertTrue(all("capabilities" in v for v in versions))
        caps = client.get_vm_capabilities("macOS-Tahoe-Dev")
        self.assertEqual(caps["version_id"], "system")
        self.assertTrue(caps["supports"]["set_forward"])


if __name__ == "__main__":
    unittest.main()

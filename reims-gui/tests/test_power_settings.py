"""Unit tests for power_settings and PowerSettingsDialog."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reims_gui.core import power_settings
from reims_gui.core.power_settings import (
    MAX_TIMEOUT_MINUTES,
    MIN_TIMEOUT_MINUTES,
    PowerSettings,
)
from reims_gui.qt_compat import QT_BACKEND, QtWidgets
from reims_gui.ui.dialogs.power_settings_dialog import PowerSettingsDialog


class TestPowerSettings(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self._tmp.name

    def tearDown(self) -> None:
        if self._old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self._old_xdg
        self._tmp.cleanup()

    def test_defaults_and_roundtrip(self) -> None:
        default = power_settings.load_power_settings()
        self.assertTrue(default.screensaver_enabled)
        self.assertEqual(default.screensaver_timeout_minutes, 5)
        self.assertFalse(default.shutdown_on_lid_close)

        custom = PowerSettings(
            screensaver_enabled=False,
            screensaver_timeout_minutes=15,
            shutdown_on_lid_close=True,
        )
        self.assertTrue(power_settings.save_power_settings(custom))

        loaded = power_settings.load_power_settings()
        self.assertFalse(loaded.screensaver_enabled)
        self.assertEqual(loaded.screensaver_timeout_minutes, 15)
        self.assertTrue(loaded.shutdown_on_lid_close)

    def test_timeout_clamping(self) -> None:
        power_settings.save_power_settings(
            PowerSettings(screensaver_enabled=True, screensaver_timeout_minutes=0)
        )
        self.assertEqual(
            power_settings.load_power_settings().screensaver_timeout_minutes,
            MIN_TIMEOUT_MINUTES,
        )

        power_settings.save_power_settings(
            PowerSettings(screensaver_enabled=True, screensaver_timeout_minutes=999)
        )
        self.assertEqual(
            power_settings.load_power_settings().screensaver_timeout_minutes,
            MAX_TIMEOUT_MINUTES,
        )

    def test_apply_mock_mode_persists_without_subprocess(self) -> None:
        settings = PowerSettings(
            screensaver_enabled=False,
            screensaver_timeout_minutes=20,
            shutdown_on_lid_close=True,
        )
        with patch("reims_gui.core.power_settings.subprocess.run") as mock_run:
            ok, err = power_settings.apply_power_settings(settings, mock=True)
        self.assertTrue(ok)
        self.assertEqual(err, "")
        mock_run.assert_not_called()
        loaded = power_settings.load_power_settings()
        self.assertFalse(loaded.screensaver_enabled)
        self.assertEqual(loaded.screensaver_timeout_minutes, 20)
        self.assertTrue(loaded.shutdown_on_lid_close)

    def test_apply_non_mock_runs_xset_and_pkexec(self) -> None:
        settings = PowerSettings(
            screensaver_enabled=True,
            screensaver_timeout_minutes=10,
            shutdown_on_lid_close=True,
        )
        fake_xss = self._tmp.name + "/xscreensaver-conf"
        with (
            patch("reims_gui.core.power_settings.shutil.which", return_value="/usr/bin/fake"),
            patch("reims_gui.core.power_settings.os.geteuid", return_value=1000),
            patch("reims_gui.core.power_settings.XSCREENSAVER_CONF", Path(fake_xss)),
            patch("reims_gui.core.power_settings.subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 0
            mock_run.return_value.stderr = ""
            mock_run.return_value.stdout = ""
            ok, err = power_settings.apply_power_settings(settings, mock=False)

        self.assertTrue(ok)
        self.assertEqual(err, "")
        cmds = [call.args[0] for call in mock_run.call_args_list]
        self.assertIn(["xset", "s", "on"], cmds)
        self.assertIn(["xset", "s", "600", "600"], cmds)
        self.assertIn(["xset", "+dpms"], cmds)
        self.assertTrue(any(c[0] == "pkexec" for c in cmds))

    def test_apply_non_mock_writes_lxqt_and_xscreensaver_conf(self) -> None:
        fake_xss = Path(self._tmp.name) / "xscreensaver-conf"

        def _apply(enabled: bool, lid: bool) -> tuple[bool, str]:
            settings = PowerSettings(
                screensaver_enabled=enabled,
                screensaver_timeout_minutes=10,
                shutdown_on_lid_close=lid,
            )
            with (
                patch("reims_gui.core.power_settings.shutil.which", return_value="/usr/bin/fake"),
                patch("reims_gui.core.power_settings.os.geteuid", return_value=1000),
                patch(
                    "reims_gui.core.power_settings.subprocess.run"
                ) as mock_run,
                patch("reims_gui.core.power_settings.XSCREENSAVER_CONF", fake_xss),
            ):
                mock_run.return_value.returncode = 0
                mock_run.return_value.stderr = ""
                mock_run.return_value.stdout = ""
                return power_settings.apply_power_settings(settings, mock=False)

        # Enabled + lid shutdown
        ok, err = _apply(enabled=True, lid=True)
        self.assertTrue(ok, err)

        lxqt_conf = Path(self._tmp.name) / "lxqt" / "lxqt-powermanagement.conf"
        self.assertTrue(lxqt_conf.exists())
        text = lxqt_conf.read_text(encoding="utf-8")
        self.assertIn("[General]", text)
        self.assertIn("runCheckLevel=1", text)
        self.assertIn("lidClosedAction=3", text)
        self.assertIn("lidClosedAcAction=3", text)
        self.assertIn("enableIdlenessWatcher=false", text)

        self.assertTrue(fake_xss.exists())
        text = fake_xss.read_text(encoding="utf-8")
        self.assertIn("mode: one", text)
        self.assertIn("timeout: 0:10:00", text)
        self.assertIn("dpmsEnabled: True", text)
        self.assertIn("lock: False", text)

        # Disabled + no lid shutdown
        ok, err = _apply(enabled=False, lid=False)
        self.assertTrue(ok, err)
        text = lxqt_conf.read_text(encoding="utf-8")
        self.assertIn("lidClosedAction=-1", text)
        self.assertIn("lidClosedAcAction=-1", text)
        text = fake_xss.read_text(encoding="utf-8")
        self.assertIn("mode: off", text)
        self.assertIn("dpmsEnabled: False", text)
        self.assertNotIn("mode: one", text)

    def test_conf_updates_preserve_other_keys(self) -> None:
        lxqt_conf = Path(self._tmp.name) / "lxqt" / "lxqt-powermanagement.conf"
        lxqt_conf.parent.mkdir(parents=True, exist_ok=True)
        lxqt_conf.write_text(
            "[General]\n"
            "runCheckLevel=1\n"
            "enableBatteryWatcher=false\n"
            "lidClosedAction=4\n"
            "\n"
            "[Sections]\n"
            "other=1\n",
            encoding="utf-8",
        )
        ok = power_settings._update_ini_keys(
            lxqt_conf, {"lidClosedAction": "-1", "enableIdlenessWatcher": "false"}
        )
        self.assertTrue(ok)
        text = lxqt_conf.read_text(encoding="utf-8")
        self.assertIn("runCheckLevel=1", text)
        self.assertIn("enableBatteryWatcher=false", text)
        self.assertIn("lidClosedAction=-1", text)
        self.assertIn("enableIdlenessWatcher=false", text)
        self.assertIn("[Sections]\nother=1", text)
        self.assertNotIn("lidClosedAction=4", text)

        fake_xss = Path(self._tmp.name) / "xscreensaver-conf"
        fake_xss.write_text(
            "# comment\nmode: one\ntimeout: 0:10:00\nsplash: False\n",
            encoding="utf-8",
        )
        ok = power_settings._update_colon_keys(fake_xss, {"mode": "off"})
        self.assertTrue(ok)
        text = fake_xss.read_text(encoding="utf-8")
        self.assertIn("# comment", text)
        self.assertIn("splash: False", text)
        self.assertIn("mode: off", text)
        self.assertIn("timeout: 0:10:00", text)

    def test_reapply_session_settings(self) -> None:
        # Save disabled screensaver prefs, then re-apply in a patched session.
        power_settings.save_power_settings(
            PowerSettings(
                screensaver_enabled=False,
                screensaver_timeout_minutes=15,
                shutdown_on_lid_close=False,
            )
        )
        fake_xss = Path(self._tmp.name) / "xscreensaver-conf"
        with (
            patch("reims_gui.core.power_settings.shutil.which", return_value="/usr/bin/fake"),
            patch("reims_gui.core.power_settings.XSCREENSAVER_CONF", fake_xss),
            patch("reims_gui.core.power_settings.subprocess.run") as mock_run,
        ):
            mock_run.return_value.returncode = 0
            mock_run.return_value.stderr = ""
            mock_run.return_value.stdout = ""
            power_settings.reapply_session_settings(mock=False)

        cmds = [call.args[0] for call in mock_run.call_args_list]
        self.assertIn(["xset", "s", "off"], cmds)
        self.assertIn(["xset", "-dpms"], cmds)
        self.assertIn(["xscreensaver-command", "-restart"], cmds)
        self.assertFalse(any(c[0] == "pkexec" for c in cmds))

        lxqt_conf = Path(self._tmp.name) / "lxqt" / "lxqt-powermanagement.conf"
        self.assertTrue(lxqt_conf.exists())
        text = lxqt_conf.read_text(encoding="utf-8")
        self.assertIn("lidClosedAction=-1", text)
        text = fake_xss.read_text(encoding="utf-8")
        self.assertIn("mode: off", text)

    def test_reapply_session_mock_is_noop(self) -> None:
        with (
            patch("reims_gui.core.power_settings.shutil.which", return_value="/usr/bin/fake"),
            patch("reims_gui.core.power_settings.subprocess.run") as mock_run,
        ):
            power_settings.reapply_session_settings(mock=True)
        mock_run.assert_not_called()
        self.assertFalse((Path(self._tmp.name) / "lxqt").exists())

    def test_apply_non_mock_reports_errors(self) -> None:
        settings = PowerSettings(shutdown_on_lid_close=True)
        with (
            patch("reims_gui.core.power_settings.shutil.which", return_value="/usr/bin/fake"),
            patch("reims_gui.core.power_settings.os.geteuid", return_value=1000),
            patch("reims_gui.core.power_settings.subprocess.run") as mock_run,
            patch(
                "reims_gui.core.power_settings.XSCREENSAVER_CONF",
                Path(self._tmp.name) / "xscreensaver-conf",
            ),
        ):
            mock_run.return_value.returncode = 1
            mock_run.return_value.stderr = "pkexec denied"
            mock_run.return_value.stdout = ""
            ok, err = power_settings.apply_power_settings(settings, mock=False)
        self.assertFalse(ok)
        self.assertIn("pkexec denied", err)

    def test_dialog_ui_state_and_save(self) -> None:
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertIsNotNone(app)

        dlg = PowerSettingsDialog(mock=True)
        if not isinstance(dlg.spn_screensaver_timeout.isEnabled(), bool):
            # _MockQtObject does not track widget state; verify save path does not raise.
            dlg._sync_ui_state()
            dlg._handle_save()
            return

        self.assertTrue(dlg.chk_screensaver_enabled.isChecked())
        self.assertTrue(dlg.spn_screensaver_timeout.isEnabled())

        dlg.chk_screensaver_enabled.setChecked(False)
        self.assertFalse(dlg.spn_screensaver_timeout.isEnabled())

        dlg.spn_screensaver_timeout.setValue(30)
        dlg.chk_shutdown_lid.setChecked(True)
        dlg._handle_save()

        loaded = power_settings.load_power_settings()
        self.assertFalse(loaded.screensaver_enabled)
        self.assertEqual(loaded.screensaver_timeout_minutes, 30)
        self.assertTrue(loaded.shutdown_on_lid_close)


if __name__ == "__main__":
    unittest.main()

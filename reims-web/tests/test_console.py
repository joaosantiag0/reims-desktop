"""Unit tests for reims_web.console input serialization and screen size caching."""
from __future__ import annotations

import subprocess
import unittest
from unittest.mock import patch

from reims_web import console


class TestConsole(unittest.TestCase):
    def setUp(self):
        console._SCREEN_CACHE = None

    def test_get_screen_size_caches_xwininfo(self):
        fake_res = subprocess.CompletedProcess(
            args=["xwininfo", "-root"],
            returncode=0,
            stdout="  Width: 2560\n  Height: 1440\n",
            stderr="",
        )
        with patch("reims_web.console.shutil.which", return_value="/usr/bin/xwininfo"), patch(
            "reims_web.console.subprocess.run", return_value=fake_res
        ) as run_mock:
            first = console.get_screen_size(mock=False)
            second = console.get_screen_size(mock=False)

        self.assertEqual(first, (2560, 1440))
        self.assertEqual(second, (2560, 1440))
        self.assertEqual(run_mock.call_count, 1)

    def test_send_input_mousedown_mouseup_without_sync(self):
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

        console._SCREEN_CACHE = (1e12, (1920, 1080))
        with patch("reims_web.console.shutil.which", return_value="/usr/bin/xdotool"), patch(
            "reims_web.console.time.monotonic", return_value=1e12
        ), patch("reims_web.console.subprocess.run", side_effect=fake_run):
            ok_down = console.send_input({"type": "mousedown", "x": 0.5, "y": 0.5, "button": 1})
            ok_up = console.send_input({"type": "mouseup", "x": 0.5, "y": 0.5, "button": 1})

        self.assertTrue(ok_down)
        self.assertTrue(ok_up)
        self.assertEqual(calls[0], ["/usr/bin/xdotool", "mousemove", "960", "540", "mousedown", "1"])
        self.assertEqual(calls[1], ["/usr/bin/xdotool", "mousemove", "960", "540", "mouseup", "1"])


if __name__ == "__main__":
    unittest.main()

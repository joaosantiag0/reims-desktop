"""Tests for the VM-mode keyboard release and single-instance guard.

Two reported problems:

1. The guest did not receive every key combination. QEMU receives the keyboard
   while its window is focused, but X "passive grabs" run first: openbox
   (Alt+Tab, Alt+F4, Super+d, Ctrl+Alt+*) and lxqt-globalkeysd (Super+1..9,
   Print, ...) swallow them. VM mode now loads an openbox config without
   keybinds and restores the original on resume.

2. Clicking the Control icon twice opened two windows. A per-user lock now
   allows exactly one instance; a second launch activates the existing window.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SUSPEND_SCRIPT = REPO_ROOT / "packaging" / "templates" / "reims-core" / "usr" / "bin" / "reims-desktop-suspend"

RC_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <keyboard>
    <keybind key="A-Tab">
      <action name="NextWindow"/>
    </keybind>
    <keybind key="A-F4">
      <action name="Close"/>
    </keybind>
    <keybind key="W-d"/>
  </keyboard>
  <mouse>
    <dragThreshold>1</dragThreshold>
  </mouse>
</openbox_config>
"""


class TestOpenboxKeybindExtraction(unittest.TestCase):
    """O regex que remove os atalhos, testado com um rc.xml de exemplo."""

    PATTERN_BLOCK = r"[ \t]*<keybind\b[^>]*>.*?</keybind>\s*"
    PATTERN_SELF = r"[ \t]*<keybind\b[^>]*/>\s*"

    def _strip(self, text: str) -> str:
        text = re.sub(self.PATTERN_BLOCK, "", text, flags=re.S)
        return re.sub(self.PATTERN_SELF, "", text)

    def test_removes_all_keybind_forms(self):
        out = self._strip(RC_SAMPLE)
        self.assertNotIn("<keybind", out)
        self.assertNotIn("A-Tab", out)
        self.assertNotIn("A-F4", out)
        self.assertNotIn("W-d", out)

    def test_keeps_the_rest_of_the_file(self):
        out = self._strip(RC_SAMPLE)
        self.assertIn("<keyboard>", out)
        self.assertIn("</keyboard>", out)
        self.assertIn("<mouse>", out)
        self.assertIn("dragThreshold", out)

    def test_result_is_still_valid_xml(self):
        import xml.etree.ElementTree as ET

        out = self._strip(RC_SAMPLE)
        root = ET.fromstring(out)
        self.assertTrue(root.tag.endswith("openbox_config"))

    def test_script_uses_the_same_patterns(self):
        text = SUSPEND_SCRIPT.read_text(encoding="utf-8")
        self.assertIn(r"<keybind\b[^>]*>.*?</keybind>", text)
        self.assertIn(r"<keybind\b[^>]*/>", text)


class TestKeyboardReleaseWiring(unittest.TestCase):
    def test_pause_releases_keys_and_resume_restores(self):
        text = SUSPEND_SCRIPT.read_text(encoding="utf-8")
        pause_body = text[text.index("do_pause()"):text.index("restore_window_manager_keys()")]
        resume_body = text[text.index("do_resume()"):]
        self.assertIn("release_window_manager_keys", pause_body)
        self.assertIn("restore_window_manager_keys", resume_body)

    def test_restores_original_rc_or_removes_the_temporary_one(self):
        text = SUSPEND_SCRIPT.read_text(encoding="utf-8")
        body = text[text.index("restore_window_manager_keys()"):]
        # Se o usuário já tinha rc, restaura; senão remove o que criamos.
        self.assertIn("user-rc-existed", body)
        self.assertIn('rm -f "${OPENBOX_RC_USER}"', body)

    def test_is_idempotent_saves_rc_once(self):
        text = SUSPEND_SCRIPT.read_text(encoding="utf-8")
        body = text[text.index("release_window_manager_keys()"):text.index("restore_window_manager_keys()")]
        self.assertIn('if [[ ! -f "${rc_saved}" ]]', body)

    def test_lxqt_globalkeysd_is_a_suspend_target(self):
        text = SUSPEND_SCRIPT.read_text(encoding="utf-8")
        targets_line = next(l for l in text.splitlines() if l.startswith("DEFAULT_TARGETS="))
        self.assertIn("lxqt-globalkeysd", targets_line)


class TestSingleInstance(unittest.TestCase):
    def _module(self):
        import sys
        sys.path.insert(0, str(REPO_ROOT / "reims-gui" / "src"))
        try:
            from reims_gui.core import single_instance
        finally:
            sys.path.pop(0)
        return single_instance

    def test_second_instance_is_refused(self):
        mod = self._module()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "instance.lock"
            first = mod.SingleInstance(path)
            self.assertTrue(first.acquire())
            second = mod.SingleInstance(path)
            self.assertFalse(second.acquire(), "uma segunda instância deve ser recusada")
            first.release()

    def test_release_allows_a_new_instance(self):
        mod = self._module()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "instance.lock"
            first = mod.SingleInstance(path)
            self.assertTrue(first.acquire())
            first.release()
            again = mod.SingleInstance(path)
            self.assertTrue(again.acquire())
            again.release()

    def test_stale_pid_does_not_block(self):
        """Num lock abandonado por crash, o PID morto não pode travar o app."""
        mod = self._module()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "instance.lock"
            # PID improvável de existir.
            path.write_text("999999")
            inst = mod.SingleInstance(path)
            self.assertTrue(inst.acquire())
            inst.release()

    def test_lock_path_is_per_user(self):
        mod = self._module()
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_RUNTIME_DIR": tmp}
            old = os.environ.get("XDG_RUNTIME_DIR")
            os.environ.update(env)
            try:
                path = mod._lock_path()
            finally:
                if old is None:
                    os.environ.pop("XDG_RUNTIME_DIR", None)
                else:
                    os.environ["XDG_RUNTIME_DIR"] = old
            self.assertEqual(path.parent, Path(tmp))


class TestMainUsesSingleInstance(unittest.TestCase):
    def test_main_acquires_the_lock_before_showing_the_window(self):
        text = (REPO_ROOT / "reims-gui" / "src" / "reims_gui" / "main.py").read_text(encoding="utf-8")
        self.assertIn("SingleInstance", text)
        self.assertIn("activate_existing_window", text)
        self.assertLess(
            text.index("instance.acquire()"),
            text.index("window.show()"),
            "o lock deve ser tomado antes de abrir a janela",
        )


if __name__ == "__main__":
    unittest.main()

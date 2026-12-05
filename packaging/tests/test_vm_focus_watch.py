"""Tests for reims-vm-focus-watch (bring Control back after leaving the VM).

While the guest holds the keyboard, the QEMU does XGrabKeyboard, which blocks
the keyboard for every X client: no openbox/LXQt/xbindkeys shortcut is
delivered, so only the QEMU itself can release it (Ctrl+Alt+Super). But the
reims-vgpu publishes that state in the window title, and reading a title does
not need the keyboard:

    captured : "Reims vGPU - press Ctrl+Alt+Super to release the keyboard"
    released : "Reims vGPU"

When the title goes back to "released", the user has just left the VM, and the
watcher brings the Control to the front.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WATCHER = REPO_ROOT / "packaging" / "templates" / "reims-core" / "usr" / "bin" / "reims-vm-focus-watch"
AUTOSTART = (
    REPO_ROOT / "packaging" / "templates" / "reims-core" / "etc" / "xdg" / "autostart"
    / "reims-vm-focus-watch.desktop"
)


class TestFocusWatcher(unittest.TestCase):
    def test_exists_and_is_executable(self):
        self.assertTrue(WATCHER.is_file(), f"faltando: {WATCHER}")
        self.assertTrue(os.access(WATCHER, os.X_OK))

    def test_is_strict_bash(self):
        text = WATCHER.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", text)

    def test_syntax_is_valid(self):
        res = subprocess.run(["bash", "-n", str(WATCHER)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_detects_the_capture_marker_in_the_title(self):
        text = WATCHER.read_text(encoding="utf-8")
        # O reims-vgpu sinaliza o grab no título (teclado e ponteiro).
        self.assertIn("release the keyboard", text)
        self.assertIn("release the pointer", text)

    def test_polls_without_needing_the_keyboard(self):
        text = WATCHER.read_text(encoding="utf-8")
        self.assertIn("getwindowname", text, "o estado vem do título da janela")

    def test_activates_control_on_transition(self):
        text = WATCHER.read_text(encoding="utf-8")
        self.assertIn("was_grabbed", text)
        # A transição capturado -> solto é o que dispara a ativação.
        body = text[text.index("was_grabbed"):]
        self.assertIn('"${was_grabbed}" == "yes"', body)
        self.assertIn("activate_control", body)

    def test_activation_does_not_rely_on_windowactivate_only(self):
        """windowactivate sozinho falha em janelas Qt; map+raise+focus funciona."""
        text = WATCHER.read_text(encoding="utf-8")
        body = text[text.index("activate_control()"):text.index("has_vm()")]
        self.assertIn("windowmap", body)
        self.assertIn("windowraise", body)
        self.assertIn("windowfocus", body)

    def test_only_considers_vm_windows(self):
        text = WATCHER.read_text(encoding="utf-8")
        self.assertIn('"Reims vGPU"', text)

    def test_is_a_noop_without_display(self):
        env = dict(os.environ, PATH=os.environ.get("PATH", "/usr/bin:/bin"))
        env.pop("DISPLAY", None)
        proc = subprocess.Popen(
            ["bash", str(WATCHER)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )
        try:
            # Sem DISPLAY o watcher sai sozinho; se não sair, é porque ficou
            # preso no loop (o que seria um bug: não deve rodar sem display).
            proc.wait(timeout=3)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)
        self.assertEqual(proc.returncode, 0)

    def test_handles_missing_xdotool(self):
        # PATH sem xdotool: o script sai 0 (não quebra o login).
        bash = subprocess.run(["which", "bash"], capture_output=True, text=True).stdout.strip() or "/bin/bash"
        env = dict(os.environ, PATH="/nonexistent", DISPLAY=":0")
        res = subprocess.run([bash, str(WATCHER)], capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0)


class TestFocusWatcherAutostart(unittest.TestCase):
    def test_autostart_entry_exists(self):
        self.assertTrue(AUTOSTART.is_file(), f"faltando: {AUTOSTART}")

    def test_autostart_runs_the_watcher(self):
        text = AUTOSTART.read_text(encoding="utf-8")
        self.assertIn("Exec=/usr/bin/reims-vm-focus-watch", text)
        self.assertIn("NoDisplay=true", text)
        self.assertIn("Type=Application", text)

    def test_autostart_has_no_duplicate_keys(self):
        text = AUTOSTART.read_text(encoding="utf-8")
        keys = [
            line.split("=", 1)[0]
            for line in text.splitlines()
            if line and not line.startswith("#") and not line.startswith("[") and "=" in line
        ]
        self.assertEqual(len(keys), len(set(keys)))

    def test_packaged_by_the_core_build(self):
        build = (REPO_ROOT / "packaging" / "scripts" / "build_core_deb.sh").read_text(encoding="utf-8")
        self.assertIn("reims-vm-focus-watch.desktop", build)


if __name__ == "__main__":
    unittest.main()

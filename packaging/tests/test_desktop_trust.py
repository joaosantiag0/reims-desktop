"""Tests for reims-desktop-trust (marking desktop shortcuts as trusted).

PCManFM-Qt shows "This file 'Reims Desktop Control' seems to be an executable
file. What do you want to do with it?" when a .desktop on the Desktop is not
marked ``metadata::trusted``. That dialog appeared every time Control was
opened from its desktop icon. The helper marks the shortcuts and an autostart
entry runs it at login.
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "packaging" / "templates" / "reims-core" / "usr" / "bin" / "reims-desktop-trust"
AUTOSTART = (
    REPO_ROOT / "packaging" / "templates" / "reims-core" / "etc" / "xdg" / "autostart"
    / "reims-desktop-trust.desktop"
)


def _fake_gio(tmp: Path) -> tuple[Path, Path]:
    """Creates a fake `gio` that records the calls, and returns (bindir, log)."""
    bindir = tmp / "bin"
    bindir.mkdir()
    log = tmp / "gio.log"
    gio = bindir / "gio"
    gio.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        "exit 0\n"
    )
    gio.chmod(0o755)
    return bindir, log


class TestDesktopTrustScript(unittest.TestCase):
    def test_script_exists_and_is_executable(self):
        self.assertTrue(SCRIPT.is_file(), f"faltando: {SCRIPT}")
        self.assertTrue(os.access(SCRIPT, os.X_OK), "o script precisa ser executável")

    def test_is_strict_bash(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", text)

    def test_syntax_is_valid(self):
        res = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_marks_desktop_shortcuts_trusted(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            desktop = home / "Desktop"
            desktop.mkdir(parents=True)
            (desktop / "reims-desktop.desktop").write_text("[Desktop Entry]\nName=X\n")
            bindir, log = _fake_gio(Path(tmp))

            env = dict(os.environ, HOME=str(home), PATH=f"{bindir}:{os.environ['PATH']}")
            env.pop("XDG_DESKTOP_DIR", None)
            res = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env)

            self.assertEqual(res.returncode, 0, res.stderr)
            calls = log.read_text() if log.exists() else ""
            self.assertIn("metadata::trusted true", calls)
            self.assertIn("reims-desktop.desktop", calls)

    def test_ignores_non_reims_desktop_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            desktop = home / "Desktop"
            desktop.mkdir(parents=True)
            (desktop / "firefox.desktop").write_text("[Desktop Entry]\nName=F\n")
            bindir, log = _fake_gio(Path(tmp))

            env = dict(os.environ, HOME=str(home), PATH=f"{bindir}:{os.environ['PATH']}")
            env.pop("XDG_DESKTOP_DIR", None)
            subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env)

            calls = log.read_text() if log.exists() else ""
            self.assertNotIn("firefox.desktop", calls)

    def test_is_safe_without_desktop_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            bindir, _ = _fake_gio(Path(tmp))
            env = dict(os.environ, HOME=str(home), PATH=f"{bindir}:{os.environ['PATH']}")
            env.pop("XDG_DESKTOP_DIR", None)
            res = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_is_safe_without_gio(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            (home / "Desktop").mkdir(parents=True)
            (home / "Desktop" / "reims-desktop.desktop").write_text("x")
            env = dict(os.environ, HOME=str(home), PATH="/usr/bin:/bin")
            res = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env)
            # Sem gio o script sai 0 em silêncio (nunca quebra o login).
            self.assertEqual(res.returncode, 0, res.stderr)


class TestDesktopTrustAutostart(unittest.TestCase):
    def test_autostart_entry_exists(self):
        self.assertTrue(AUTOSTART.is_file(), f"faltando: {AUTOSTART}")

    def test_autostart_calls_the_trust_script(self):
        text = AUTOSTART.read_text(encoding="utf-8")
        self.assertIn("Exec=/usr/bin/reims-desktop-trust", text)
        self.assertIn("Type=Application", text)
        self.assertIn("NoDisplay=true", text)

    def test_autostart_does_not_break_desktop_file_parsing(self):
        text = AUTOSTART.read_text(encoding="utf-8")
        # Duplicate keys fazem o gerenciador escolher a última ocorrência.
        keys = [
            line.split("=", 1)[0]
            for line in text.splitlines()
            if line and not line.startswith("#") and "=" in line and not line.startswith("[")
        ]
        self.assertEqual(len(keys), len(set(keys)), f"chaves duplicadas: {keys}")

    def test_desktop_shortcut_is_executable_in_iso_copy(self):
        """O atalho do Desktop precisa ser +x para o PCManFM-Qt executar."""
        remaster = (REPO_ROOT / "iso-builder" / "scripts" / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn('chmod +x "$DESKTOP_DIR"/*.desktop', remaster)


if __name__ == "__main__":
    unittest.main()

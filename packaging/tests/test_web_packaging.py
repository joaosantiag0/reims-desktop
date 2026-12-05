"""Packaging tests for the reims-web .deb template and build script."""
from __future__ import annotations

import configparser
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = REPO_ROOT / "packaging" / "templates" / "reims-web"
UNIT_PATH = TEMPLATE_DIR / "lib" / "systemd" / "system" / "reims-web.service"
POSTINST_PATH = TEMPLATE_DIR / "DEBIAN" / "postinst"


def _unit_fields() -> dict[str, str]:
    """Parses a systemd unit into {key: value} (systemd allows duplicates)."""
    fields: dict[str, str] = {}
    for line in UNIT_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";", "[")):
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip()
    return fields


def _unit_env() -> dict[str, str]:
    """Collects every ``Environment=`` entry (duplicates are legal in units)."""
    env: dict[str, str] = {}
    for line in UNIT_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("Environment=") and not line.startswith("EnvironmentFile="):
            assignment = line.split("=", 1)[1].strip()
            if "=" in assignment:
                key, value = assignment.split("=", 1)
                env[key] = value
    return env


def _paths_from(fields: dict[str, str], key: str) -> list[str]:
    return (fields.get(key) or "").split()


class TestReimsWebTemplate(unittest.TestCase):

    def test_control_fields(self):
        control = (TEMPLATE_DIR / "DEBIAN" / "control").read_text(encoding="utf-8")
        self.assertTrue(control.startswith("Package: reims-web"))
        self.assertIn("Depends:", control)
        self.assertIn("python3-fastapi", control)
        self.assertIn("reims-core", control)
        # Legal compliance disclaimer is mandatory in package descriptions.
        self.assertIn("no affiliation with", control)

    def test_postinst_is_strict_and_generates_password(self):
        postinst = TEMPLATE_DIR / "DEBIAN" / "postinst"
        text = postinst.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", text)
        self.assertIn("web-password", text)
        self.assertIn("chmod 600", text)

    def test_launcher_is_strict(self):
        launcher = TEMPLATE_DIR / "usr" / "bin" / "reims-web"
        text = launcher.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", text)
        self.assertIn("python3 -m reims_web", text)

    def test_systemd_unit_present_and_binds_8006(self):
        unit = TEMPLATE_DIR / "lib" / "systemd" / "system" / "reims-web.service"
        text = unit.read_text(encoding="utf-8")
        self.assertIn("[Install]", text)
        self.assertIn("--port 8006", text)
        self.assertIn("WantedBy=multi-user.target", text)

    def test_build_script_exists_and_is_strict(self):
        script = REPO_ROOT / "packaging" / "scripts" / "build_web_deb.sh"
        self.assertTrue(script.exists())
        self.assertTrue(script.stat().st_mode & 0o111, "build script must be executable")
        text = script.read_text(encoding="utf-8")
        self.assertIn("set -euo pipefail", text)
        self.assertIn("build_web_deb.sh", (REPO_ROOT / "packaging" / "scripts" / "build_all.sh").read_text(encoding="utf-8"))


class TestReimsWebSystemdUnit(unittest.TestCase):
    """Issue #2 item 3: the unit must start on a fresh install.

    Every path the service needs (WorkingDirectory, log/state/runtime dirs)
    must be created by the unit itself or by the postinst, and every path the
    service writes must be covered by ReadWritePaths.
    """

    def test_unit_parses(self):
        self.assertTrue(UNIT_PATH.is_file())
        fields = _unit_fields()
        self.assertEqual(fields.get("Type"), "simple")
        self.assertIn("--port 8006", fields.get("ExecStart", ""))

    def test_working_directory_is_created(self):
        fields = _unit_fields()
        workdir = fields.get("WorkingDirectory", "")
        self.assertTrue(workdir.startswith("/"), "WorkingDirectory must be absolute")
        # /usr/share/reims is not expressible as StateDirectory=/LogsDirectory=,
        # so the postinst must create it -- otherwise systemd fails the unit
        # with 226/NAMESPACE under ProtectSystem=strict on a fresh install.
        postinst = POSTINST_PATH.read_text(encoding="utf-8")
        self.assertIn(f'"{workdir}"', postinst,
                      f"postinst does not create WorkingDirectory {workdir}")

    def test_state_log_runtime_directories_declared(self):
        fields = _unit_fields()
        self.assertIn("reims-ctl", fields.get("StateDirectory", ""))
        self.assertIn("reims", fields.get("LogsDirectory", ""))
        self.assertIn("reims", fields.get("RuntimeDirectory", ""))

    def test_home_points_into_writable_state_dir(self):
        """ProtectHome=read-only would break Path.home() writes as root."""
        fields = _unit_fields()
        env = _unit_env()
        home = env.get("HOME", "")
        state = fields.get("StateDirectory", "")
        self.assertTrue(home.startswith("/var/lib/"), f"HOME not set to system state: {home!r}")
        self.assertTrue(home.endswith(state), f"HOME={home} must be under StateDirectory={state}")
        self.assertIn(home, _paths_from(fields, "ReadWritePaths"))

    def test_readwrite_paths_cover_every_writable_dir(self):
        fields = _unit_fields()
        rw = _paths_from(fields, "ReadWritePaths")
        # Dirs the service writes: state/HOME, logs, /etc/reims (web-auth.json,
        # web-password, web.env), /run/reims (runtime).
        for expected in ("/var/lib/reims-ctl", "/var/log/reims", "/etc/reims", "/run/reims"):
            self.assertIn(expected, rw)

    def test_hardening_intact(self):
        fields = _unit_fields()
        self.assertEqual(fields.get("ProtectSystem"), "strict")
        self.assertEqual(fields.get("NoNewPrivileges"), "true")
        self.assertEqual(fields.get("ProtectHome"), "read-only")

    def test_exec_start_pre_sets_up_qemu_links(self):
        fields = _unit_fields()
        self.assertEqual(fields.get("ExecStartPre"), "-/usr/bin/reims-ctl-env-setup")


class TestReimsWebPostinst(unittest.TestCase):
    """postinst must create the dirs the unit requires before ExecStart."""

    def test_creates_required_directories(self):
        text = POSTINST_PATH.read_text(encoding="utf-8")
        for path in ("/var/lib/reims-ctl", "/usr/share/reims", "/var/log/reims"):
            self.assertIn(f'"{path}"', text, f"postinst does not create {path}")

    def test_is_syntax_valid(self):
        res = subprocess.run(["bash", "-n", str(POSTINST_PATH)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_creates_dirs_in_sandbox(self):
        """Runs the dir-creation block against a temp root."""
        script = POSTINST_PATH.read_text(encoding="utf-8")
        # Extrai o laço de criação de diretórios (independente de root/systemd).
        loop = re.search(
            r'for dir in "\$\{STATE_DIR\}" "\$\{SHARE_DIR\}" "\$\{LOG_DIR\}"; do\n.*?\ndone',
            script,
            re.DOTALL,
        )
        self.assertIsNotNone(loop, "dir-creation loop not found in postinst")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snippet = (
                "set -euo pipefail\n"
                f'STATE_DIR="{root}/var/lib/reims-ctl"\n'
                f'SHARE_DIR="{root}/usr/share/reims"\n'
                f'LOG_DIR="{root}/var/log/reims"\n'
                + loop.group(0) + "\n"
                + f'chmod 755 "$STATE_DIR" "$SHARE_DIR"\n'
                + f'chmod 750 "$LOG_DIR"\n'
            )
            res = subprocess.run(["bash", "-c", snippet], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            for sub in ("var/lib/reims-ctl", "usr/share/reims", "var/log/reims"):
                self.assertTrue((root / sub).is_dir(), f"{sub} not created")
            self.assertEqual(os.stat(root / "var/log/reims").st_mode & 0o777, 0o750)

    def test_duplicate_unit_copy_stays_in_sync(self):
        """reims-web/packaging/reims-web.service must mirror the packaged unit."""
        mirror = REPO_ROOT / "reims-web" / "packaging" / "reims-web.service"
        self.assertEqual(
            UNIT_PATH.read_text(encoding="utf-8"),
            mirror.read_text(encoding="utf-8"),
            "reims-web/packaging/reims-web.service diverged from the packaged unit",
        )


if __name__ == "__main__":
    unittest.main()

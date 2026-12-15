"""Tests for the ISO helpers that survive the Lubuntu-only pipeline.

The minimal debootstrap ISO was removed: `build_iso.sh` and
`apply_customization.sh` no longer exist. What remains is the Lubuntu remaster
(`remaster_iso.sh` + `slim_iso.sh`) plus the shared assets shipped by
`reims-core`, so these tests cover the audit stamp verifier and the boot assets
`reims-boot-theme-apply` / Calamares / LXQt rely on.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ISO_SCRIPTS = REPO_ROOT / "iso-builder" / "scripts"
CORE_TEMPLATE = REPO_ROOT / "packaging" / "templates" / "reims-core"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"


class TestRemovedMinimalPipeline(unittest.TestCase):
    """O build minimal (debootstrap) foi removido por completo."""

    def test_build_iso_script_is_gone(self):
        self.assertFalse((ISO_SCRIPTS / "build_iso.sh").exists())

    def test_apply_customization_script_is_gone(self):
        self.assertFalse((ISO_SCRIPTS / "apply_customization.sh").exists())

    def test_minimal_package_list_is_gone(self):
        self.assertFalse((REPO_ROOT / "iso-builder" / "config" / "packages.list").exists())

    def test_minimal_workflow_is_gone(self):
        self.assertFalse((WORKFLOWS / "build-iso.yml").exists())


class TestReimsCoreShipsBootAssets(unittest.TestCase):
    """reims-core must package what reims-boot-theme-apply / touchpad expect."""

    def test_boot_theme_apply_has_no_hardcoded_fallback(self):
        script = CORE_TEMPLATE / "usr" / "bin" / "reims-boot-theme-apply"
        self.assertTrue(script.exists())
        text = script.read_text(encoding="utf-8")
        self.assertNotIn("/home/joao", text)
        self.assertNotIn("CANDIDATE", text)
        self.assertIn('THEME_SRC="/usr/share/grub/themes/reims"', text)
        self.assertIn("set -euo pipefail", text)

    def test_build_core_packages_expected_assets(self):
        text = (REPO_ROOT / "packaging" / "scripts" / "build_core_deb.sh").read_text(encoding="utf-8")
        # Assets exigidos por reims-boot-theme-apply, reims-touchpad, Calamares e LXQt.
        self.assertIn("iso-builder/customization/grub/", text)
        self.assertIn("reims-touchpad.sh", text)
        self.assertIn("90-touchpad.conf", text)
        self.assertIn("reims-touchpad.desktop", text)
        self.assertIn("calamares/branding/reims", text)
        self.assertIn("lxqt.conf", text)

    def test_firstboot_setup_installs_reims_web(self):
        setup = CORE_TEMPLATE / "usr" / "bin" / "reims-firstboot-setup"
        text = setup.read_text(encoding="utf-8")
        install_lines = [l for l in text.splitlines() if "apt-get install" in l]
        self.assertTrue(
            any(all(p in l for p in ("reims-core", "reims-gui", "reims-web")) for l in install_lines),
            "firstboot setup must install reims-core, reims-gui and reims-web",
        )


class TestVerifyIsoCommit(unittest.TestCase):
    """verify_iso_commit.sh asserts which commit produced a given ISO tree."""

    @classmethod
    def setUpClass(cls):
        cls.script = ISO_SCRIPTS / "verify_iso_commit.sh"
        os.chmod(cls.script, 0o755)

    def _make_iso_dir(self, tmp: str, commit: str) -> Path:
        root = Path(tmp) / "iso"
        (root / ".disk").mkdir(parents=True)
        (root / ".disk" / "reims-commit").write_text(
            f"REIMS_COMMIT={commit}\nREIMS_VERSION=0.1.0\n", encoding="utf-8"
        )
        return root

    def test_matching_commit_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_iso_dir(tmp, "deadbeef1234")
            res = subprocess.run(
                [str(self.script), str(root), "--expect", "deadbeef1234"],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("commit esperado", res.stdout)

    def test_mismatched_commit_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_iso_dir(tmp, "deadbeef1234")
            res = subprocess.run(
                [str(self.script), str(root), "--expect", "cafebabe5678"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("difere do esperado", res.stderr)

    def test_missing_stamp_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "iso"
            (root / ".disk").mkdir(parents=True)
            res = subprocess.run(
                [str(self.script), str(root), "--expect", "x"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("não encontrado", res.stderr)

    def test_lubuntu_workflow_uses_verifier(self):
        text = (WORKFLOWS / "build-iso-lubuntu.yml").read_text(encoding="utf-8")
        self.assertIn("verify_iso_commit.sh", text)


class TestWebBundleWiring(unittest.TestCase):
    def test_build_web_rebuilds_frontend(self):
        text = (REPO_ROOT / "packaging" / "scripts" / "build_web_deb.sh").read_text(encoding="utf-8")
        self.assertIn("npm ci", text)
        self.assertIn("npm run build", text)
        self.assertIn("frontend_bundle.py", text)


if __name__ == "__main__":
    unittest.main()

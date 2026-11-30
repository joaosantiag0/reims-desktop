"""Guards the README documentation of the reims-vgpu Release-asset behaviour.

Issue #2 acceptance criterion: the behaviour of ``reims-vgpu`` (Release asset
vs. APT) must be documented in the README so it is not mistaken for a
packaging bug.
"""
from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
README = REPO_ROOT / "README.md"


class TestReadmeVgpuDocumentation(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.text = README.read_text(encoding="utf-8")

    def test_explains_vgpu_is_not_apt(self):
        self.assertIn("reims-vgpu-amd64.deb", self.text)
        self.assertIn("not an APT package", self.text)

    def test_mentions_pages_size_limit(self):
        self.assertIn("100 MB", self.text)

    def test_names_release_asset_and_firstboot(self):
        self.assertIn("release asset", self.text.lower())
        self.assertIn("reims-firstboot-setup", self.text)

    def test_lists_published_apt_packages(self):
        for package in ("reims-core", "reims-gui", "reims-web"):
            self.assertIn(package, self.text)

    def test_keeps_legal_disclaimer(self):
        self.assertIn("no affiliation", self.text.lower())
        self.assertIn("Apple", self.text)

    def test_apt_check_script_documented(self):
        self.assertIn("check_published_apt.py", self.text)


if __name__ == "__main__":
    unittest.main()

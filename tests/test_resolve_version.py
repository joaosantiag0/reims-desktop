from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import resolve_version as rv  # noqa: E402


class TestResolveVersion(unittest.TestCase):
    def test_parse_semver_tag(self):
        self.assertEqual(rv.parse_semver_tag("v0.6.0"), (0, 6, 0))
        self.assertEqual(rv.parse_semver_tag("1.2.3"), (1, 2, 3))
        self.assertIsNone(rv.parse_semver_tag("nightly"))
        self.assertIsNone(rv.parse_semver_tag("nightly-build"))
        self.assertIsNone(rv.parse_semver_tag("v0.5.0-sim"))

    def test_highest_semver_version_ignores_non_release_tags(self):
        tags = ["v0.1.0", "v0.10.0", "v0.6.0", "nightly-build", "v99.0.0-sim"]
        self.assertEqual(rv.highest_semver_version(tags), "0.10.0")
        self.assertEqual(rv.highest_semver_version(["nightly-build"]), "0.1.0")

    def test_resolve_version_with_temp_git_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.invalid"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            (repo / "README.md").write_text("demo\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

            # No tags yet -> fallback
            self.assertEqual(rv.resolve_base_version(repo), "0.1.0")

            subprocess.run(["git", "tag", "v0.1.3"], cwd=repo, check=True)
            subprocess.run(["git", "tag", "v0.6.0"], cwd=repo, check=True)
            subprocess.run(["git", "tag", "v0.6.0-sim"], cwd=repo, check=True)
            subprocess.run(["git", "tag", "nightly-build"], cwd=repo, check=True)

            self.assertEqual(rv.resolve_base_version(repo), "0.6.0")
            self.assertEqual(
                rv.resolve_version("build", repo, timestamp="20261231214500", commit="abcdef1234567890"),
                "0.6.0+build.20261231214500+abcdef123456",
            )
            self.assertEqual(
                rv.resolve_version("nightly", repo, timestamp="20261231214500", commit="abcdef1234567890"),
                "0.6.0+nightly.20261231214500+abcdef123456",
            )
            self.assertEqual(
                rv.resolve_version("upstream", repo, commit="deadbeef"),
                "0.6.0+upstream.deadbeef",
            )

    def test_cli_output(self):
        res = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "resolve_version.py"), "--channel", "build", "--timestamp", "20261231214500", "--commit", "abcdef123456"],
            capture_output=True,
            text=True,
            check=True,
        )
        output = res.stdout.strip()
        self.assertRegex(output, r"^\d+\.\d+\.\d+\+build\.20261231214500\+abcdef123456$")

    def test_invalid_channel_raises(self):
        with self.assertRaises(ValueError):
            rv.resolve_version("invalid")


if __name__ == "__main__":
    unittest.main()

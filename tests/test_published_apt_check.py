"""Tests for scripts/check_published_apt.py (published-vs-commit CI guard).

Protects issue #2 acceptance criterion: a CI check compares the version in the
published ``Packages`` entry against the current commit and fails when the
repository is stale.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_published_apt as chk  # noqa: E402

COMMIT = "abcdef123456"
OTHER_COMMIT = "0badc0ffee99"


def _packages_text(versions: dict[str, str], arch: str = "all") -> str:
    stanzas = []
    for package, version in versions.items():
        stanzas.append(
            f"Package: {package}\n"
            f"Version: {version}\n"
            f"Architecture: {arch}\n"
            f"Filename: pool/main/{package}_{version}_{arch}.deb\n"
        )
    return "\n".join(stanzas)


class TestVersionParsing(unittest.TestCase):

    def test_expected_build_version_format(self):
        version = chk.expected_build_version(COMMIT, "20261128184052")
        self.assertEqual(version, "0.1.0+build.20261128184052+abcdef123456")

    def test_expected_build_version_truncates_long_hash(self):
        version = chk.expected_build_version(COMMIT + "deadbeef", "20260101000000")
        self.assertEqual(version, "0.1.0+build.20260101000000+abcdef123456")

    def test_version_commit_extracts_suffix(self):
        self.assertEqual(chk.version_commit("0.1.0+build.20261128184052+abcdef123456"), COMMIT)
        self.assertEqual(chk.version_commit("0.6.0+build.20261231214500+abcdef123456"), COMMIT)
        self.assertEqual(chk.version_commit("0.6.0+nightly.20261231214500+abcdef123456"), COMMIT)

    def test_version_commit_none_for_legacy_format(self):
        # O pool publicado antes do audit não tinha o commit no sufixo.
        self.assertIsNone(chk.version_commit("0.1.0+build.20261128184052"))

    def test_version_commit_none_for_plain_version(self):
        self.assertIsNone(chk.version_commit("0.1.0"))

    def test_is_commit_match_prefixes_both_ways(self):
        self.assertTrue(chk.is_commit_match("abcdef1", "abcdef123456"))
        self.assertTrue(chk.is_commit_match("abcdef123456", "abcdef1"))
        self.assertFalse(chk.is_commit_match("abcdef1", OTHER_COMMIT))
        self.assertFalse(chk.is_commit_match("", COMMIT))


class TestPackagesParsing(unittest.TestCase):

    def test_parse_multiple_stanzas(self):
        text = _packages_text({"reims-core": "1.0", "reims-web": "2.0"})
        stanzas = chk.parse_packages(text)
        self.assertEqual(len(stanzas), 2)
        self.assertEqual(chk.published_versions(stanzas), {"reims-core": "1.0", "reims-web": "2.0"})

    def test_parse_continuation_lines(self):
        text = "Package: reims-core\nVersion: 1.0\nDescription: first\n second line\n"
        stanzas = chk.parse_packages(text)
        self.assertEqual(len(stanzas), 1)
        self.assertIn("second line", stanzas[0]["Description"])

    def test_parse_stamp(self):
        fields = chk.parse_stamp(f"REIMS_COMMIT={COMMIT}\nREIMS_VERSION=0.1.0+build.x\n")
        self.assertEqual(fields["REIMS_COMMIT"], COMMIT)
        self.assertEqual(fields["REIMS_VERSION"], "0.1.0+build.x")


class TestEvaluate(unittest.TestCase):

    def _fresh_versions(self) -> dict[str, str]:
        version = chk.expected_build_version(COMMIT, "20261128184052")
        return {name: version for name in chk.EXPECTED_PACKAGES}

    def test_fresh_repository_passes(self):
        ok, problems = chk.evaluate(
            self._fresh_versions(), COMMIT, {"REIMS_COMMIT": COMMIT}
        )
        self.assertTrue(ok, problems)
        self.assertEqual(problems, [])

    def test_stale_commit_fails(self):
        versions = {name: chk.expected_build_version(OTHER_COMMIT, "20261128184052")
                    for name in chk.EXPECTED_PACKAGES}
        ok, problems = chk.evaluate(versions, COMMIT, {"REIMS_COMMIT": OTHER_COMMIT})
        self.assertFalse(ok)
        self.assertTrue(any("reims-web" in p for p in problems))
        self.assertTrue(any("Stamp" in p for p in problems))

    def test_legacy_version_without_commit_fails(self):
        versions = {name: "0.1.0+build.20261128184052" for name in chk.EXPECTED_PACKAGES}
        ok, problems = chk.evaluate(versions, COMMIT, {"REIMS_COMMIT": COMMIT})
        self.assertFalse(ok)
        self.assertTrue(all("sem o commit" in p for p in problems))

    def test_missing_package_fails(self):
        versions = self._fresh_versions()
        del versions["reims-web"]
        ok, problems = chk.evaluate(versions, COMMIT, {"REIMS_COMMIT": COMMIT})
        self.assertFalse(ok)
        self.assertTrue(any("reims-web" in p and "ausente" in p for p in problems))

    def test_missing_stamp_fails(self):
        ok, problems = chk.evaluate(self._fresh_versions(), COMMIT, None)
        self.assertFalse(ok)
        self.assertTrue(any("Stamp" in p for p in problems))

    def test_empty_versions_fails(self):
        ok, problems = chk.evaluate({}, COMMIT, {"REIMS_COMMIT": COMMIT})
        self.assertFalse(ok)

    def test_real_debs_from_dist_when_present(self):
        """Integração: os .deb em dist/ (se existirem) têm versão auditável."""
        dist = REPO_ROOT / "dist"
        debs = list(dist.glob("reims-web_*.deb"))
        if not debs:
            self.skipTest("dist/ sem reims-web .deb (rode packaging/scripts/build_web_deb.sh)")
        # O formato do nome já carrega a versão; garante que ela é auditável
        # quando inclui o commit.
        version = debs[0].name[len("reims-web_"):-len("_all.deb")]
        commit = chk.version_commit(version)
        if commit is None:
            self.skipTest(f"{debs[0].name} é build local sem sufixo de commit")


class TestCli(unittest.TestCase):
    """End-to-end against local files (no network)."""

    def _run(self, args):
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "check_published_apt.py"), *args],
            capture_output=True,
            text=True,
        )

    def test_cli_passes_on_fresh_files(self):
        version = chk.expected_build_version(COMMIT, "20261128184052")
        with tempfile.TemporaryDirectory() as tmp:
            packages = Path(tmp) / "Packages"
            packages.write_text(
                _packages_text({name: version for name in chk.EXPECTED_PACKAGES}),
                encoding="utf-8",
            )
            stamp = Path(tmp) / "reims-commit"
            stamp.write_text(f"REIMS_COMMIT={COMMIT}\n", encoding="utf-8")

            res = self._run([
                "--packages-file", str(packages),
                "--stamp-file", str(stamp),
                "--commit", COMMIT,
            ])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("atualizado", res.stdout)

    def test_cli_fails_on_stale_files(self):
        version = chk.expected_build_version(OTHER_COMMIT, "20261128184052")
        with tempfile.TemporaryDirectory() as tmp:
            packages = Path(tmp) / "Packages"
            packages.write_text(
                _packages_text({name: version for name in chk.EXPECTED_PACKAGES}),
                encoding="utf-8",
            )
            stamp = Path(tmp) / "reims-commit"
            stamp.write_text(f"REIMS_COMMIT={OTHER_COMMIT}\n", encoding="utf-8")

            res = self._run([
                "--packages-file", str(packages),
                "--stamp-file", str(stamp),
                "--commit", COMMIT,
            ])
        self.assertEqual(res.returncode, 1)
        self.assertIn("DESATUALIZADO", res.stderr)

    def test_cli_accepts_gz_packages(self):
        import gzip

        version = chk.expected_build_version(COMMIT, "20261128184052")
        with tempfile.TemporaryDirectory() as tmp:
            packages = Path(tmp) / "Packages.gz"
            packages.write_bytes(gzip.compress(
                _packages_text({name: version for name in chk.EXPECTED_PACKAGES}).encode()
            ))
            stamp = Path(tmp) / "reims-commit"
            stamp.write_text(f"REIMS_COMMIT={COMMIT}\n", encoding="utf-8")

            res = self._run([
                "--packages-file", str(packages),
                "--stamp-file", str(stamp),
                "--commit", COMMIT,
            ])
        self.assertEqual(res.returncode, 0, res.stderr)


class TestAptWorkflowWiring(unittest.TestCase):
    """The workflow must trigger on reims-web/reims-flasher and run the check."""

    @classmethod
    def setUpClass(cls):
        cls.text = (REPO_ROOT / ".github" / "workflows" / "apt-repo.yml").read_text(encoding="utf-8")

    def test_paths_trigger_covers_published_packages(self):
        for pattern in ('"reims-web/**"', '"reims-flasher/**"', '"reims-gui/**"', '"packaging/**"'):
            self.assertIn(pattern, self.text, f"{pattern} missing from apt-repo.yml paths")

    def test_publish_version_records_commit(self):
        self.assertIn("scripts/resolve_version.py --channel", self.text)
        self.assertIn("fetch-depth: 0", self.text)
        self.assertIn("REIMS_VERSION=", self.text)

    def test_workflow_verifies_published_metadata(self):
        self.assertIn("check_published_apt.py", self.text)
        self.assertIn("verify-published", self.text)
        self.assertIn("repo/reims-commit", self.text)


if __name__ == "__main__":
    unittest.main()

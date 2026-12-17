"""Tests for scripts/generate_apt_repo.py.

Fixtures are tiny synthetic .debs built in a temporary directory with the
pure-Python packager from packaging/scripts/make_deb.py.

This suite used to call packaging/scripts/build_all.sh in setUpClass whenever
dist/ had no .deb, which meant a full repository build (npm + upstream QEMU
clone + a ~212 MB reims-vgpu deb) ran inside the unit-test job: ~14 minutes of
CI for fixtures that generate_apt_repo.py never needed to be real packages.
"""
from __future__ import annotations

import gzip
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(REPO_ROOT / "packaging" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from make_deb import build_deb_native  # noqa: E402

from generate_apt_repo import extract_control_info, generate_apt_repo  # noqa: E402

ARCH_ALL_DEB = "reims-web_0.1.0_all.deb"
ARCH_AMD64_DEB = "reims-vgpu_0.1.0_amd64.deb"


def _make_fixture_deb(workdir: Path, filename: str, arch: str, version: str = "0.1.0") -> Path:
    """Builds a minimal valid .deb without dpkg-deb or any network access."""
    package = filename.split("_", 1)[0]
    root = workdir / f"stage-{package}-{arch}"
    (root / "DEBIAN").mkdir(parents=True)
    (root / "DEBIAN" / "control").write_text(
        f"Package: {package}\n"
        f"Version: {version}\n"
        f"Architecture: {arch}\n"
        "Maintainer: Reims Desktop Tests <tests@example.invalid>\n"
        "Section: misc\n"
        "Priority: optional\n"
        "Description: Synthetic fixture package for the APT repository tests\n",
        encoding="utf-8",
    )

    bin_dir = root / "usr" / "bin"
    bin_dir.mkdir(parents=True)
    launcher = bin_dir / package
    launcher.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    launcher.chmod(0o755)

    return build_deb_native(root, workdir / filename)


class TestAptRepoGenerator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._workdir = tempfile.TemporaryDirectory()
        cls.deb_dir = Path(cls._workdir.name) / "dist"
        cls.deb_dir.mkdir()
        cls.deb_files = [
            _make_fixture_deb(cls.deb_dir, ARCH_AMD64_DEB, "amd64"),
            _make_fixture_deb(cls.deb_dir, ARCH_ALL_DEB, "all"),
        ]

    @classmethod
    def tearDownClass(cls):
        cls._workdir.cleanup()

    def test_extract_control_info(self):
        fields, size, sha256, md5 = extract_control_info(self.deb_dir / ARCH_ALL_DEB)
        self.assertEqual(fields["Package"], "reims-web")
        self.assertEqual(fields["Version"], "0.1.0")
        self.assertEqual(fields["Architecture"], "all")
        self.assertGreater(size, 0)
        self.assertEqual(len(sha256), 64)
        self.assertEqual(len(md5), 32)

    def test_generate_apt_repo(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "repo"
            generate_apt_repo(self.deb_dir, out_dir, suite="noble", component="main")

            # Check index.html
            index_file = out_dir / "index.html"
            self.assertTrue(index_file.exists())
            self.assertIn("Reims Desktop", index_file.read_text(encoding="utf-8"))

            # Check pool
            pool_dir = out_dir / "pool" / "main"
            self.assertTrue(pool_dir.exists())
            self.assertEqual(len(list(pool_dir.glob("*.deb"))), len(self.deb_files))

            # Check dists
            dists_dir = out_dir / "dists" / "noble"
            self.assertTrue((dists_dir / "Release").exists())
            release_text = (dists_dir / "Release").read_text(encoding="utf-8")
            self.assertIn("Codename: noble", release_text)
            self.assertIn("SHA256:", release_text)

            # Check Packages and Packages.gz
            for arch in ["binary-amd64", "binary-all"]:
                arch_dir = dists_dir / "main" / arch
                pkg_file = arch_dir / "Packages"
                pkg_gz = arch_dir / "Packages.gz"
                self.assertTrue(pkg_file.exists())
                self.assertTrue(pkg_gz.exists())

                pkg_content = pkg_file.read_text(encoding="utf-8")
                self.assertIn("Package:", pkg_content)
                self.assertIn("Filename: pool/main/", pkg_content)

                # Check gzip decompression
                with gzip.open(pkg_gz, "rt", encoding="utf-8") as gz:
                    decompressed = gz.read()
                self.assertEqual(decompressed, pkg_content)

    def test_packages_are_split_by_architecture(self):
        """amd64 recebe todas as packages; binary-all só as Architecture: all."""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "repo"
            generate_apt_repo(self.deb_dir, out_dir)

            dists_dir = out_dir / "dists" / "noble" / "main"
            pkg_all = (dists_dir / "binary-all" / "Packages").read_text(encoding="utf-8")
            pkg_amd64 = (dists_dir / "binary-amd64" / "Packages").read_text(encoding="utf-8")

            self.assertIn("Package: reims-web", pkg_all)
            self.assertNotIn("Package: reims-vgpu", pkg_all)
            self.assertIn("Package: reims-web", pkg_amd64)
            self.assertIn("Package: reims-vgpu", pkg_amd64)

    def test_version_and_size_come_from_the_package(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "repo"
            generate_apt_repo(self.deb_dir, out_dir)

            pkg_all = (out_dir / "dists" / "noble" / "main" / "binary-all" / "Packages").read_text(
                encoding="utf-8"
            )
            expected_size = (self.deb_dir / ARCH_ALL_DEB).stat().st_size
            self.assertIn("Version: 0.1.0", pkg_all)
            self.assertIn(f"Size: {expected_size}", pkg_all)

    def test_empty_deb_dir_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            empty = Path(tmpdir) / "empty"
            empty.mkdir()
            with self.assertRaises(FileNotFoundError):
                generate_apt_repo(empty, Path(tmpdir) / "repo")

    def test_native_packager_uses_gnu_longnames_and_skips_pycache(self):
        """The fallback .deb must install with dpkg on Linux hosts.

        PAX extended headers ('x') produced for long paths make dpkg reject the
        archive as a corrupted tarfile; bytecode caches from the dev venv were
        the source of those long paths and must not be shipped.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "stage"
            (root / "DEBIAN").mkdir(parents=True)
            (root / "DEBIAN" / "control").write_text(
                "Package: demo\nVersion: 0.1.0\nArchitecture: all\n"
                "Maintainer: Test <t@example.invalid>\nDescription: demo\n",
                encoding="utf-8",
            )
            deep = root / "usr" / "share" / ("longdirectoryname" * 6) / "deep"
            deep.mkdir(parents=True)
            (deep / "file.txt").write_text("ok", encoding="utf-8")
            cache = deep / "__pycache__"
            cache.mkdir()
            (cache / "x.cpython-312.pyc").write_bytes(b"bytecode")

            deb = build_deb_native(root, Path(tmpdir) / "demo.deb")
            raw_ar = deb.read_bytes()
            pos = 8
            data_tar = b""
            while pos + 60 <= len(raw_ar):
                hdr = raw_ar[pos : pos + 60]
                name = hdr[:16].decode("ascii").strip()
                size = int(hdr[48:58].decode("ascii").strip())
                pos += 60
                body = raw_ar[pos : pos + size]
                pos += size + (size % 2)
                if name.startswith("data.tar"):
                    data_tar = body
                    break

            self.assertTrue(data_tar)
            with tarfile.open(fileobj=io.BytesIO(data_tar), mode="r:gz") as tar:
                names = tar.getnames()
            self.assertTrue(any(n.endswith("deep/file.txt") for n in names))
            self.assertFalse(any("__pycache__" in n or n.endswith(".pyc") for n in names))
            self.assertNotIn(b"path=", gzip.decompress(data_tar))


if __name__ == "__main__":
    unittest.main()

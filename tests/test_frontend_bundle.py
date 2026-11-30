"""Guards that the shipped reims-web React bundle matches the frontend sources.

Fails when the committed ``static/assets/*`` bundle is older than the sources
under ``reims-web/frontend`` (issue #1, item 4).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from frontend_bundle import (  # noqa: E402
    FRONTEND_DIR,
    STATIC_DIR,
    check,
    compute_source_hash,
    read_hash,
    source_files,
)


class TestFrontendBundleFreshness(unittest.TestCase):

    def test_frontend_sources_exist(self):
        self.assertTrue((FRONTEND_DIR / "package.json").is_file())
        self.assertTrue((FRONTEND_DIR / "src" / "App.tsx").is_file())
        self.assertGreater(len(source_files()), 0)

    def test_fingerprint_file_present(self):
        self.assertTrue((STATIC_DIR / ".build-source-hash").is_file(),
                        "static/.build-source-hash missing; run frontend_bundle.py write")

    def test_bundle_is_not_stale(self):
        ok, message = check()
        self.assertTrue(ok, message)

    def test_fingerprint_detects_source_changes(self):
        """Mutating a source must change the computed fingerprint."""
        baseline = compute_source_hash()
        app = FRONTEND_DIR / "src" / "App.tsx"
        original = app.read_bytes()
        try:
            app.write_bytes(original + b"\n// freshness-probe\n")
            self.assertNotEqual(compute_source_hash(), baseline)
        finally:
            app.write_bytes(original)
        self.assertEqual(compute_source_hash(), baseline)

    def test_recorded_hash_matches_sources(self):
        self.assertEqual(read_hash(), compute_source_hash())


if __name__ == "__main__":
    unittest.main()

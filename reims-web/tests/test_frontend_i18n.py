"""Runs the frontend language-detection unit tests with Node's test runner.

The web console follows the host OS language (browser as fallback), so the
mapping from system/navigator tags to a shipped locale is covered on the
JavaScript side too. The suite lives in ``frontend/tests/language.test.mjs``
and relies on Node's built-in TypeScript type stripping (Node >= 22.6).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"
TEST_FILES = sorted((FRONTEND_DIR / "tests").glob("*.test.mjs"))


def _node() -> "str | None":
    return shutil.which("node")


def _node_supports_type_stripping(executable: str) -> bool:
    try:
        out = subprocess.run(
            [executable, "--version"], capture_output=True, text=True, timeout=30
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return False
    match = re.match(r"v(\d+)\.(\d+)", out)
    if not match:
        return False
    major, minor = int(match.group(1)), int(match.group(2))
    return (major, minor) >= (22, 6)


class TestFrontendLanguageDetection(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.node = _node()
        if not cls.node:
            raise unittest.SkipTest("node is not installed")
        if not _node_supports_type_stripping(cls.node):
            raise unittest.SkipTest("node >= 22.6 is required for --experimental-strip-types")

    def test_frontend_node_suites(self) -> None:
        self.assertTrue(TEST_FILES, "no frontend node tests found")
        for test_file in TEST_FILES:
            result = subprocess.run(
                [
                    self.node,
                    "--experimental-strip-types",
                    "--test",
                    str(test_file.relative_to(FRONTEND_DIR)),
                ],
                cwd=FRONTEND_DIR,
                capture_output=True,
                text=True,
                timeout=180,
            )
            self.assertEqual(
                result.returncode,
                0,
                f"node test failed ({test_file.name}):\n{result.stdout}\n{result.stderr}",
            )


if __name__ == "__main__":
    unittest.main()

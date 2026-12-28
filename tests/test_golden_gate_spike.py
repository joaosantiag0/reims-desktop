"""Guards the manual Golden Gate Linux build spike workflow.

The spike pins tqmane's Golden Gate forks at the commits published in
tqmane/reims-golden-gate's manifest/pins.json (release gg-engine-000f4824-335289fb-1).
It must stay build-only, upload the build log even on failure, and expose the
built binaries as an artifact so the runtime can be tested on real Linux hardware.
"""
from __future__ import annotations

import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "spike-golden-gate-linux.yml"

REIMS_PIN = "000f4824e0b0d02b5a286965df8892234c9fb89e"
QEMU_PIN = "335289fb4ab646198c869545cb97bc12e47f0ef2"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))


def _triggers(doc: dict) -> dict:
    # PyYAML reads the `on:` key as boolean True.
    return doc.get("on", doc.get(True, {}))


class TestGoldenGateSpikeWorkflow(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.doc = _workflow()
        cls.text = WORKFLOW_PATH.read_text(encoding="utf-8")
        cls.job = cls.doc["jobs"]["build-golden-gate"]
        cls.steps = cls.job["steps"]

    def _step(self, name: str) -> dict:
        return next(step for step in self.steps if step.get("name") == name)

    def test_triggers_include_manual_and_spike_branch_push(self):
        triggers = _triggers(self.doc)
        self.assertIn("workflow_dispatch", triggers)
        push = triggers["push"]
        self.assertIn("spike/golden-gate-linux-build", push["branches"])
        self.assertIn(
            ".github/workflows/spike-golden-gate-linux.yml",
            push["paths"],
        )

    def test_pins_match_upstream_manifest(self):
        self.assertIn(f"REIMS_PIN={REIMS_PIN}", self.text)
        self.assertIn(f"QEMU_PIN={QEMU_PIN}", self.text)
        self.assertIn("https://github.com/tqmane/reims-vgpu.git", self.text)
        self.assertIn("https://github.com/tqmane/qemu-reims-vgpu.git", self.text)
        self.assertIn("tqmane/reims-vgpu", self.text)
        self.assertIn("reims-vgpu/vendor/qemu", self.text)

    def test_build_is_linux_x86_64_only_and_uses_host_check_skip(self):
        self.assertEqual(self.job["runs-on"], "ubuntu-24.04")
        build = self._step("Build with install-ctl.sh")
        self.assertEqual(
            build["env"]["REIMS_INSTALL_SKIP_HOST_CHECKS"],
            "1",
        )
        self.assertIn("scripts/install-ctl.sh --yes", build["run"])

    def test_verification_checks_device_kvm_and_missing_libs(self):
        verify = self._step("Verify build outputs and print evidence")["run"]
        self.assertIn("reims-graphics-pci", verify)
        self.assertIn("-accel help", verify)
        self.assertIn('grep -F "not found" ldd-qemu.txt', verify)
        self.assertIn("reims-ctl", verify)
        self.assertIn("reims-util", verify)

    def test_uploads_binaries_and_log(self):
        package = self._step("Package build artifacts")
        self.assertIn("reims-ctl", package["run"])
        self.assertIn("reims-util", package["run"])
        self.assertIn("reims-qemu-linux-x64.tar.gz", package["run"])
        self.assertIn("SHA256SUMS", package["run"])

        artifacts = {
            step["with"]["name"]: step
            for step in self.steps
            if str(step.get("uses", "")).startswith("actions/upload-artifact")
        }
        self.assertIn("golden-gate-linux-x64", artifacts)
        self.assertEqual(artifacts["golden-gate-linux-x64"]["if"], "success()")
        self.assertEqual(
            artifacts["golden-gate-linux-x64"]["with"]["if-no-files-found"],
            "error",
        )
        self.assertIn("golden-gate-install-ctl-log", artifacts)
        self.assertEqual(artifacts["golden-gate-install-ctl-log"]["if"], "always()")


if __name__ == "__main__":
    unittest.main()

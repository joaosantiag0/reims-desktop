"""Guards the Golden Gate Linux/KVM test helpers under scripts/golden-gate."""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HELPERS = REPO_ROOT / "scripts" / "golden-gate"


class TestGoldenGateLinuxHelpers(unittest.TestCase):

    def test_required_files_exist_and_are_not_apple_binaries(self):
        for name in ("linux-kvm.patch", "prepare_opencore.py", "boot_golden_gate.sh", "qmp_client.py", "README.md", "reims_golden_gate.py"):
            self.assertTrue((HELPERS / name).is_file(), f"missing {name}")
        forbidden = (".ipsw", ".dmg", ".qcow2", ".tar.gz", ".zip")
        for path in HELPERS.rglob("*"):
            self.assertFalse(
                any(path.name.endswith(s) for s in forbidden),
                f"Apple/upstream binary asset must not be committed: {path}",
            )

    def test_linux_patch_is_a_valid_two_file_diff(self):
        patch = HELPERS / "linux-kvm.patch"
        text = patch.read_text(encoding="utf-8")
        self.assertIn("diff --git a/tools/ipsw_builder.py b/tools/ipsw_builder.py", text)
        self.assertIn("diff --git a/tools/guest_assemble_driver.py b/tools/guest_assemble_driver.py", text)
        self.assertIn("+def host_qemu_accel_cpu", text)
        self.assertIn("+        if expected_bytes is not None", text)
        self.assertIn("+def resolve_apfs_container", text)
        self.assertIn("Virtual: No", text)
        res = subprocess.run(
            ["git", "apply", "--stat", str(patch)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_boot_script_syntax_and_devices(self):
        script = HELPERS / "boot_golden_gate.sh"
        res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        text = script.read_text(encoding="utf-8")
        self.assertIn("-accel kvm", text)
        self.assertIn("reims-graphics-pci", text)
        self.assertIn("memory-backend-memfd", text)
        self.assertIn("REIMS_VGPU_WINDOW:-0", text)
        self.assertIn("speed=16,width=32", text)
        self.assertIn("OVMF_VARS_4M.fd", text)

    def test_prepare_opencore_cli_and_qmp_client_compile(self):
        res = subprocess.run(
            [sys.executable, str(HELPERS / "prepare_opencore.py"), "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--gg-oc", res.stdout)
        prepare_text = (HELPERS / "prepare_opencore.py").read_text(encoding="utf-8")
        self.assertIn('setdefault("HideVerbose", False)', prepare_text)
        self.assertIn("0xEF", prepare_text)
        self.assertIn('f.write(b"\\xef")', prepare_text)
        res = subprocess.run(
            [sys.executable, "-m", "py_compile", str(HELPERS / "qmp_client.py")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        cli = HELPERS / "reims_golden_gate.py"
        res = subprocess.run(
            [sys.executable, str(cli), "build", "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--ipsw", res.stdout)
        self.assertIn("--start", res.stdout)
        res = subprocess.run(
            [sys.executable, str(cli), "register", "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--opencore", res.stdout)
        cli_text = cli.read_text(encoding="utf-8")
        self.assertIn("5821cb106200de169bd72c8fe6247679fcfeeb55", cli_text)
        self.assertIn("--disk-mode", cli_text)
        self.assertIn("in-place", cli_text)
        self.assertIn("979f1be555fe85601806f0dd046b076a791982608882e0710fa876052893aa14", cli_text)


if __name__ == "__main__":
    unittest.main()

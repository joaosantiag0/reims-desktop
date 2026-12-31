"""Guards the Golden Gate Linux/KVM test helpers under scripts/golden-gate."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
HELPERS = REPO_ROOT / "scripts" / "golden-gate"
if str(HELPERS) not in sys.path:
    sys.path.insert(0, str(HELPERS))

import liberator_system  # noqa: E402


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestGoldenGateLinuxHelpers(unittest.TestCase):

    def test_required_files_exist_and_are_not_apple_binaries(self):
        for name in (
            "linux-kvm.patch",
            "liberator-kvm.patch",
            "liberator_system.py",
            "prepare_opencore.py",
            "boot_golden_gate.sh",
            "qmp_client.py",
            "README.md",
            "reims_golden_gate.py",
        ):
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

    def test_liberator_patch_adds_a2x_installer_and_bridge_routes(self):
        patch = HELPERS / "liberator-kvm.patch"
        text = patch.read_text(encoding="utf-8")
        self.assertIn("diff --git a/tools/ipsw_builder.py b/tools/ipsw_builder.py", text)
        self.assertIn("diff --git a/tools/guest_assemble_driver.py b/tools/guest_assemble_driver.py", text)
        self.assertIn("diff --git a/tools/liberator_system.py b/tools/liberator_system.py", text)
        self.assertIn("--liberator-kit", text)
        self.assertIn("/liberator-kit.tar.gz", text)
        self.assertIn("/liberator_system.py", text)
        self.assertIn("install_liberator_target", text)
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
        self.assertIn("--a2x-hook-kext", res.stdout)
        prepare_text = (HELPERS / "prepare_opencore.py").read_text(encoding="utf-8")
        self.assertIn('setdefault("HideVerbose", False)', prepare_text)
        self.assertIn("0xEF", prepare_text)
        self.assertIn('f.write(b"\\xef")', prepare_text)
        self.assertIn("def apply_a2x_hook", prepare_text)
        self.assertIn("def apply_auto_boot", prepare_text)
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
        self.assertIn("--translator", res.stdout)
        self.assertIn("--liberator-kit", res.stdout)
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
        self.assertIn("ensure_liberator_kit", cli_text)
        self.assertIn("ensure_a2x_hook", cli_text)
        self.assertIn('"liberator"', cli_text)

    def test_prepare_opencore_swaps_haoexec_for_a2x_and_adds_boot_args(self):
        module = _load_module("prepare_opencore_tested", HELPERS / "prepare_opencore.py")
        cfg = {
            "Kernel": {
                "Add": [
                    {"BundlePath": "Lilu.kext", "Enabled": True},
                    {
                        "BundlePath": "HaoExec.kext",
                        "ExecutablePath": "Contents/MacOS/HaoExec",
                        "Comment": "HaoExec Golden Gate support",
                        "Enabled": True,
                        "MinKernel": "27.0.0",
                        "MaxKernel": "27.99.99",
                    },
                ]
            },
            "NVRAM": {
                "Add": {
                    "7C436110-AB2A-4BBB-A880-FE41995C9F82": {
                        "boot-args": "-v keepsyms=1 a2xbootarm=1"
                    }
                }
            },
        }
        module.apply_a2x_hook(cfg)
        bundles = [entry["BundlePath"] for entry in cfg["Kernel"]["Add"]]
        self.assertNotIn("HaoExec.kext", bundles)
        self.assertIn("a2x_exec_hook.kext", bundles)
        hook_entry = next(e for e in cfg["Kernel"]["Add"] if e["BundlePath"] == "a2x_exec_hook.kext")
        self.assertEqual(hook_entry["ExecutablePath"], "Contents/MacOS/a2x_exec_hook")
        args = cfg["NVRAM"]["Add"]["7C436110-AB2A-4BBB-A880-FE41995C9F82"]["boot-args"].split()
        self.assertEqual(args.count("a2xbootarm=1"), 1)
        self.assertIn("a2x_conlive=1", args)
        self.assertIn("amfi=0x80", args)

        empty = {"Kernel": {"Add": [{"BundlePath": "Lilu.kext"}]}, "NVRAM": {"Add": {}}}
        module.apply_a2x_hook(empty)
        added = [e for e in empty["Kernel"]["Add"] if e["BundlePath"] == "a2x_exec_hook.kext"]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]["MinKernel"], "27.0.0")
        self.assertIn("a2xbootarm=1", empty["NVRAM"]["Add"]["7C436110-AB2A-4BBB-A880-FE41995C9F82"]["boot-args"])

    def test_prepare_opencore_disables_text_picker_and_auto_boots(self):
        module = _load_module("prepare_opencore_boot_tested", HELPERS / "prepare_opencore.py")
        cfg = {"Misc": {"Boot": {"ShowPicker": True, "Timeout": 0, "PickerMode": "Builtin"}}}
        module.apply_auto_boot(cfg)
        self.assertIs(cfg["Misc"]["Boot"]["ShowPicker"], False)
        self.assertEqual(cfg["Misc"]["Boot"]["Timeout"], module.AUTO_BOOT_TIMEOUT)
        self.assertGreater(module.AUTO_BOOT_TIMEOUT, 0)
        self.assertEqual(cfg["Misc"]["Boot"]["PickerMode"], "Builtin")

    def test_liberator_versions_and_pin(self):
        self.assertEqual(liberator_system.LIBERATOR_TAG, "v3.0.0-beta.12")
        self.assertEqual(
            liberator_system.LIBERATOR_KIT_SHA256,
            "252f94b17d1fb63524f6e05964eb9ff46573767afa5f0a79b8524b370b2ced62",
        )
        self.assertEqual(liberator_system.REIMS_BUILD, "26B131")
        self.assertIn("nullmoth/liberator/releases/download/v3.0.0-beta.12", liberator_system.LIBERATOR_KIT_URL)

    def test_extract_helpers_take_only_needed_tar_members(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tar = root / "kit.tar.gz"
            with tarfile.open(tar, "w:gz") as tf:
                def add(name: str, data: bytes) -> None:
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    tf.addfile(info, io.BytesIO(data))

                add("v3-kit/system/install-system.sh", b"#!/bin/bash\necho hi\n")
                add("v3-kit/system/MD5SUMS", b"")
                add("v3-kit/Kexts/a2x_exec_hook.kext/Contents/Info.plist", b"plist")
                add("v3-kit/Kexts/a2x_exec_hook.kext/Contents/MacOS/a2x_exec_hook", b"bin")
                add("v3-kit/Kexts/Lilu.kext/Contents/Info.plist", b"other")
            system_dir = liberator_system.extract_system_package(tar, root / "system")
            self.assertTrue((system_dir / "install-system.sh").is_file())
            self.assertFalse((system_dir / "Kexts").exists())
            kext = liberator_system.extract_a2x_kext(tar, root / "hook")
            self.assertTrue((kext / "Contents/Info.plist").is_file())
            self.assertFalse((root / "hook/Lilu.kext").exists())

    def test_liberator_cli_verifies_kit_pin_and_extracts_a2x_hook(self):
        cli = _load_module("reims_gg_cli_tested", HELPERS / "reims_golden_gate.py")
        old = os.environ.get("REIMS_GOLDEN_GATE_DIR")
        os.environ["REIMS_GOLDEN_GATE_DIR"] = str(HELPERS)
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                bad = root / "wrong.tar.gz"
                bad.write_bytes(b"not the liberator kit")
                with self.assertRaises(SystemExit):
                    cli.ensure_liberator_kit(bad, root / "cache")
                kit = root / "kit.tar.gz"
                with tarfile.open(kit, "w:gz") as tf:
                    def add(name: str, data: bytes) -> None:
                        info = tarfile.TarInfo(name)
                        info.size = len(data)
                        tf.addfile(info, io.BytesIO(data))
                    add("v3-kit/Kexts/a2x_exec_hook.kext/Contents/Info.plist", b"plist")
                    add("v3-kit/Kexts/a2x_exec_hook.kext/Contents/MacOS/a2x_exec_hook", b"bin")
                hook = cli.ensure_a2x_hook(kit, root / "cache")
                self.assertEqual(hook.name, liberator_system.LIBERATOR_A2X_KEXT)
                self.assertTrue((hook / "Contents/MacOS/a2x_exec_hook").is_file())
        finally:
            if old is None:
                os.environ.pop("REIMS_GOLDEN_GATE_DIR", None)
            else:
                os.environ["REIMS_GOLDEN_GATE_DIR"] = old

    def test_patch_system_package_rewrites_build_gates_tools_and_md5(self):
        with tempfile.TemporaryDirectory() as td:
            sysdir = Path(td) / "system"
            (sysdir / "a2x").mkdir(parents=True)
            (sysdir / "BUILT-ON.txt").write_text(
                "ProductName:\t\tmacOS\nProductVersion:\t\t27.2\nBuildVersion:\t\t26B123\n",
                encoding="utf-8",
            )
            installer_text = (
                "#!/bin/bash\n"
                'MODE=dry; SYS=""; DATA=""\n'
                'x=$(/usr/bin/shasum -a 256 a)\n'
                'if cmp -s a b; then true; fi\n'
                '/usr/bin/file -b a\n'
                'if true; then true\n'
                'else\n'
                '  die "the DriverKit cache is missing: it is made from Apple\'s own file in the macOS 27 restore image when macOS 27 is laid down, and this system has none that matches the recipe"\n'
                'fi\n'
                'gate_job /System/Library/LaunchDaemons/com.apple.WindowServer.plist /System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer /Library/NullMoth/bringup/ws-gate.sh ws\n'
                'gate_job /System/Library/LaunchDaemons/com.apple.loginwindow.plist /System/Library/CoreServices/loginwindow.app/Contents/MacOS/loginwindow /Library/NullMoth/bringup/lw-gate.sh lw\n'
            )
            (sysdir / "install-system.sh").write_text(installer_text, encoding="utf-8")
            (sysdir / "a2x/mkroute.sh").write_text(
                "#!/bin/bash\nset -u\nwant=$(/usr/bin/shasum -a 256 x)\n", encoding="utf-8"
            )
            rows = []
            for rel in ("BUILT-ON.txt", "install-system.sh", "a2x/mkroute.sh"):
                digest = hashlib.md5((sysdir / rel).read_bytes()).hexdigest()
                rows.append(f"{digest}  ./{rel}")
            (sysdir / "MD5SUMS").write_text("\n".join(rows) + "\n", encoding="utf-8")

            liberator_system.patch_system_package(sysdir, "26B131")

            self.assertIn("BuildVersion:\t\t26B131", (sysdir / "BUILT-ON.txt").read_text())
            install = (sysdir / "install-system.sh").read_text()
            self.assertIn("NOTE Reims: no /System/DriverKit cache", install)
            self.assertIn("WindowServer and loginwindow gates are not installed", install)
            self.assertNotIn("gate_job /System/Library/LaunchDaemons", install)
            self.assertIn("SHASUM=${SHASUM:-/usr/bin/shasum}", install)
            self.assertIn("$SHASUM -a 256 a", install)
            self.assertIn("$CMP -s a b", install)
            self.assertIn("$FILE -b a", install)
            route = (sysdir / "a2x/mkroute.sh").read_text()
            self.assertIn("SHASUM=${SHASUM:-/usr/bin/shasum}", route)
            self.assertIn("$SHASUM -a 256 x", route)
            md5_lines = (sysdir / "MD5SUMS").read_text().splitlines()
            self.assertEqual(len(md5_lines), 3)
            for line in md5_lines:
                digest, rel = line.split("  ", 1)
                target = sysdir / rel[2:]
                self.assertEqual(digest, hashlib.md5(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()

"""Tests for reims-install-nvidia (proprietary NVIDIA driver at firstboot).

The nouveau/NVK driver on kernel 7.3.x kills QEMU's GPU channel with
``gsp: mmu fault queued`` and the reims-vgpu display freezes. The first-boot
setup installs the proprietary NVIDIA driver only when an NVIDIA GPU is
present, so these tests lock detection, dry-run safety and the wiring into
firstboot / the setup assistant — without touching the host.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_TEMPLATE = REPO_ROOT / "packaging" / "templates" / "reims-core"
SCRIPT = CORE_TEMPLATE / "usr" / "bin" / "reims-install-nvidia"
FIRSTBOOT = CORE_TEMPLATE / "usr" / "bin" / "reims-firstboot-setup"


def _read(path: Path = SCRIPT) -> str:
    return path.read_text(encoding="utf-8")


def _fake_pci_device(root: Path, name: str, vendor: str, device_class: str) -> None:
    dev = root / name
    dev.mkdir(parents=True)
    (dev / "vendor").write_text(vendor + "\n", encoding="utf-8")
    (dev / "class").write_text(device_class + "\n", encoding="utf-8")


class TestNvidiaInstallerScript(unittest.TestCase):
    def test_is_strict_bash_and_syntax_valid(self) -> None:
        text = _read()
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", text)
        res = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_is_executable(self) -> None:
        self.assertTrue(SCRIPT.stat().st_mode & 0o111)

    def test_detects_an_nvidia_gpu_in_dry_run_without_modifying_the_host(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pci = Path(tmp)
            _fake_pci_device(pci, "0000:00:02.0", "0x8086", "0x030000")
            _fake_pci_device(pci, "0000:01:00.0", "0x10de", "0x030000")
            env = dict(
                os.environ,
                REIMS_NVIDIA_SYSFS_DIR=str(pci),
                REIMS_NVIDIA_DRY_RUN="1",
            )
            res = subprocess.run(
                ["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=30
            )
        self.assertEqual(res.returncode, 0, res.stderr)
        out = res.stdout + res.stderr
        self.assertIn("GPU NVIDIA detectada", out)
        self.assertIn("nvidia-driver", out)
        self.assertNotIn("apt-get install", out)
        self.assertNotIn("dpkg -i", out)

    def test_accepts_3d_controller_class_and_case_insensitive_vendor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pci = Path(tmp)
            _fake_pci_device(pci, "0000:01:00.0", "0X10DE", "0x030200")
            env = dict(
                os.environ,
                REIMS_NVIDIA_SYSFS_DIR=str(pci),
                REIMS_NVIDIA_DRY_RUN="1",
            )
            res = subprocess.run(
                ["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=30
            )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("GPU NVIDIA detectada", res.stdout)

    def test_skips_machines_without_nvidia_gpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pci = Path(tmp)
            _fake_pci_device(pci, "0000:00:02.0", "0x8086", "0x030000")
            env = dict(
                os.environ,
                REIMS_NVIDIA_SYSFS_DIR=str(pci),
                REIMS_NVIDIA_DRY_RUN="1",
            )
            res = subprocess.run(
                ["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=30
            )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Nenhuma GPU NVIDIA", res.stdout)
        self.assertNotIn("GPU NVIDIA detectada", res.stdout)

    def test_installs_headers_without_breaking_apt(self) -> None:
        """Mainline 7.3.x headers depend on libssl4; extract instead of dpkg -i."""
        text = _read()
        self.assertIn("dpkg-deb -x", text)
        self.assertNotIn("dpkg -i", text)
        self.assertIn("kernel.ubuntu.com/mainline", text)

    def test_ensures_gcc_supports_kernel_flag(self) -> None:
        text = _read()
        self.assertIn("-fmin-function-alignment=16", text)
        self.assertIn("gcc-14", text)
        self.assertIn("update-alternatives", text)

    def test_installs_gcc_meta_before_switching_cc(self) -> None:
        """O gcc-13 chega como dependência do driver e recria /usr/bin/cc.

        No firstboot, instalar só o gcc-14 e depois o nvidia-driver fazia o
        postinst do gcc-13 apontar /usr/bin/cc para o gcc-13 no meio do build
        do DKMS, que falhava com -fmin-function-alignment=16. O gcc meta precisa
        entrar na mesma transação antes do update-alternatives.
        """
        text = _read()
        self.assertIn("apt_install gcc gcc-14", text)
        self.assertLess(
            text.index("apt_install gcc gcc-14"),
            text.index("update-alternatives --install /usr/bin/cc cc /usr/bin/gcc-14"),
        )
        self.assertIn("dpkg --configure -a", text)

    def test_already_installed_requires_the_target_kernel_module(self) -> None:
        text = _read()
        self.assertIn('grep -qE "^nvidia/.*, ${rel}, .*installed"', text)

    def test_uses_proprietary_vulkan_icd_and_requires_reboot_message(self) -> None:
        text = _read()
        self.assertIn("nvidia_icd.json", text)
        self.assertIn("Reinicie o sistema", text)
        self.assertIn("nvidia-driver", text)

    def test_requires_root_for_real_install(self) -> None:
        self.assertIn('[[ "$(id -u)" -eq 0 ]]', _read())


class TestNvidiaWiredIntoFirstbootAndControl(unittest.TestCase):
    def test_firstboot_calls_nvidia_installer(self) -> None:
        text = _read(FIRSTBOOT)
        self.assertIn("/usr/bin/reims-install-nvidia", text)
        # Best-effort: a falha do driver não pode abortar o setup inteiro.
        self.assertIn('if /usr/bin/reims-install-nvidia; then', text)
        self.assertIn("Verificando driver NVIDIA", text)
        self.assertNotRegex(text, r"\n\s*/usr/bin/reims-install-nvidia\s*\n\s*apt-get")

    def test_firstboot_runs_nvidia_after_kernel_requirement(self) -> None:
        text = _read(FIRSTBOOT)
        kernel_idx = text.index("/usr/bin/reims-install-kernel")
        nvidia_idx = text.index("/usr/bin/reims-install-nvidia")
        self.assertLess(kernel_idx, nvidia_idx)

    def test_setup_progress_has_nvidia_phase(self) -> None:
        from reims_gui.core import setup_assistant

        needles = [needle for needle, _ in setup_assistant.SETUP_PHASES]
        self.assertIn("Verificando driver NVIDIA", needles)
        self.assertIsNotNone(setup_assistant.progress_for_line("Verificando driver NVIDIA ..."))
        pcts = [pct for _, pct in setup_assistant.SETUP_PHASES]
        self.assertEqual(pcts, sorted(pcts))

    def test_doctor_repair_tries_nvidia_installer_for_vulkan(self) -> None:
        from reims_gui.core.doctor_repair import build_repair_script
        from reims_gui.core.models import DoctorHealth

        health = DoctorHealth(
            kvm_ok=True, udmabuf_ok=True, vulkan_ok=False, qemu_ok=True, kernel_ok=True
        )
        script = build_repair_script(health)
        self.assertIn("/usr/bin/reims-install-nvidia", script)

    def test_core_package_build_includes_the_script(self) -> None:
        build = (REPO_ROOT / "packaging" / "scripts" / "build_core_deb.sh").read_text(encoding="utf-8")
        # O script mora no template, então o cp -r do template já o empacota.
        self.assertIn('cp -r "${REPO_ROOT}/packaging/templates/reims-core/"*', build)
        self.assertTrue(SCRIPT.is_file())


if __name__ == "__main__":
    unittest.main()

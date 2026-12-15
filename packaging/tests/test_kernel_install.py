"""Tests for reims-install-kernel (the kernel >= 7.2 installer).

The vGPU refuses to start on kernels older than 7.2, and Ubuntu 24.04's apt
only offers 6.14/7.0, so this script has to fall back to the upstream mainline
while working around two 24.04 incompatibilities. These tests lock both the
version gate and the workarounds without touching the host.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "packaging" / "templates" / "reims-core" / "usr" / "bin" / "reims-install-kernel"


def _read() -> str:
    return SCRIPT.read_text(encoding="utf-8")


class TestKernelVersionGate(unittest.TestCase):
    """A lógica de versão é o coração do script: extrai e testa isoladamente."""

    @classmethod
    def setUpClass(cls) -> None:
        text = _read()
        match = re.search(r"^kernel_ok\(\) \{.*?^\}", text, re.S | re.M)
        assert match, "kernel_ok() não encontrada em reims-install-kernel"
        cls.func = match.group(0)

    def _ok(self, version: str) -> bool:
        script = (
            "set -e\nMIN_MAJOR=7\nMIN_MINOR=2\n"
            + self.func
            + f'\nkernel_ok "{version}"\n'
        )
        res = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        return res.returncode == 0

    def test_rejects_kernels_older_than_7_2(self) -> None:
        for version in ("6.14.0-27-generic", "7.0.0-44-generic", "7.1.5-1-generic", "5.15.0-1-generic"):
            with self.subTest(version=version):
                self.assertFalse(self._ok(version), f"{version} deveria ser recusado")

    def test_accepts_kernels_7_2_or_newer(self) -> None:
        for version in ("7.2.0-1-generic", "7.3.7-070307-generic", "7.4.0-1-generic", "8.0.1-1-generic"):
            with self.subTest(version=version):
                self.assertTrue(self._ok(version), f"{version} deveria ser aceito")

    def test_rejects_garbage(self) -> None:
        self.assertFalse(self._ok("abc"))
        self.assertFalse(self._ok(""))


class TestKernelInstallerScript(unittest.TestCase):
    def test_is_strict_bash(self) -> None:
        text = _read()
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", text)

    def test_syntax_is_valid(self) -> None:
        res = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_prefers_signed_apt_packages_when_new_enough(self) -> None:
        """Se o apt já tem >= 7.2, usa o pacote assinado em vez do mainline."""
        text = _read()
        self.assertIn("apt-cache search", text)
        # Compara onde cada caminho é *executado*, não onde a constante é declarada.
        self.assertLess(
            text.index("apt-cache search"),
            text.index('BASE_URL="${MAINLINE_BASE}'),
            "deve tentar o apt antes de cair para o mainline",
        )

    def test_falls_back_to_ubuntu_mainline(self) -> None:
        text = _read()
        self.assertIn("kernel.ubuntu.com/mainline", text)

    def test_works_around_run_parts_single_directory(self) -> None:
        """run-parts do 24.04 aceita 1 diretório; os scripts do kernel passam 2."""
        text = _read()
        self.assertIn("run-parts.reims-real", text)
        # O binário original precisa ser restaurado.
        self.assertIn("restore_run_parts", text)
        self.assertIn("trap restore_run_parts EXIT", text)

    def test_headers_failure_is_not_fatal(self) -> None:
        """linux-headers depende de libssl4 (ausente no 24.04)."""
        text = _read()
        self.assertIn("libssl4", text)

    def test_requires_root(self) -> None:
        self.assertIn('[[ "$(id -u)" -eq 0 ]]', _read())

    def test_supports_dry_run(self) -> None:
        text = _read()
        self.assertIn("REIMS_KERNEL_DRY_RUN", text)
        self.assertIn("REIMS_KERNEL_VERSION", text)

    def test_dry_run_does_not_modify_the_host(self) -> None:
        """REIMS_KERNEL_DRY_RUN=1 num host com kernel 6.14 não deve instalar nada."""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, REIMS_KERNEL_DRY_RUN="1", REIMS_KERNEL_WORK_DIR=tmp)
            res = subprocess.run(
                ["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=120,
            )
        # Ou pula (apt já basta / kernel em execução já é >= 7.2), ou faz dry-run.
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("dpkg -i", res.stdout)

    def test_dry_run_works_without_root(self) -> None:
        """Dry-run deve rodar como usuário comum, sem tentar escrever em /var.

        Regressão: o script fazia `mkdir -p /var/cache/reims-kernel` antes de
        qualquer guarda, então o dry-run morria com "Permission denied" para
        quem não é root — justamente o caso de testar antes de instalar.
        """
        res = subprocess.run(
            ["bash", str(SCRIPT)],
            capture_output=True,
            text=True,
            env=dict(os.environ, REIMS_KERNEL_DRY_RUN="1", REIMS_KERNEL_VERSION="7.2.0"),
            timeout=180,
        )
        self.assertNotIn("Permission denied", res.stderr)
        self.assertNotIn("Permission denied", res.stdout)

    def test_reports_when_installed_kernel_is_still_too_old(self) -> None:
        text = _read()
        self.assertIn('kernel_ok "${FULL_REL}"', text)
        self.assertIn("die", text)

    def test_is_idempotent_when_already_running_target(self) -> None:
        text = _read()
        self.assertIn('uname -r | grep -q "^${TARGET}"', text)

    def test_resolves_mainline_directory_when_exact_version_missing(self) -> None:
        """O mainline publica "v7.2" e "v7.2.15", mas não "v7.2.0".

        Regressão: pedir 7.2.0 dava 404 em .../v7.2.0/amd64 e o script abortava.
        """
        text = _read()
        self.assertIn("resolve_mainline_dir", text)
        self.assertIn('local series="${TARGET%.*}"', text)

    def test_resolution_falls_back_to_newest_published_series(self) -> None:
        text = _read()
        # Deve listar a raiz e escolher a série >= 7.2 mais nova.
        self.assertIn("kernel.ubuntu.com/mainline", text)
        self.assertIn('kernel_ok "${s}.0" && echo "${s}"', text)


class TestKernelWiredIntoFirstbootAndIso(unittest.TestCase):
    def test_firstboot_calls_kernel_installer(self) -> None:
        fb = (REPO_ROOT / "packaging" / "templates" / "reims-core" / "usr" / "bin"
              / "reims-firstboot-setup").read_text(encoding="utf-8")
        self.assertIn("reims-install-kernel", fb)
        # Best-effort: falhar o kernel não pode abortar o setup inteiro.
        self.assertNotRegex(fb, r"\n\s*/usr/bin/reims-install-kernel\s*\n\s*apt-get")

    def test_firstboot_and_kernel_wait_for_the_dpkg_lock(self) -> None:
        """O primeiro boot real falhou com o lock do dpkg na mão do apt-get.

        O unattended-upgrades estava rodando às 06:29 e o `dpkg -i` morreu com
        "lock-frontend is held by process 8473 (apt-get)": o usuário viu "erro
        ao instalar" e ficou sem o stack. O apt sabe esperar; o dpkg precisa de
        retry.
        """
        fb = (REPO_ROOT / "packaging" / "templates" / "reims-core" / "usr" / "bin"
              / "reims-firstboot-setup").read_text(encoding="utf-8")
        self.assertIn("DPkg::Lock::Timeout=", fb)
        # O dpkg puro continua como queda, mas o caminho principal espera.
        install_line = next(l for l in fb.splitlines() if "apt-get install" in l and "TMP_DEB" in l)
        self.assertIn("DPkg::Lock::Timeout=", install_line)

        kernel = (REPO_ROOT / "packaging" / "templates" / "reims-core" / "usr" / "bin"
                  / "reims-install-kernel").read_text(encoding="utf-8")
        self.assertIn("install_deb_waiting()", kernel)
        self.assertIn('install_deb_waiting "${WORK_DIR}/${MODULES}"', kernel)
        self.assertIn('install_deb_waiting "${WORK_DIR}/${IMAGE}"', kernel)
        self.assertIn("DPkg::Lock::Timeout=", kernel)

    def test_firstboot_only_marks_done_with_the_upstream_ctl(self) -> None:
        """A flag não pode ser gravada quando o stack real não está instalado.

        O ISO é empacotado com o reims-vgpu simulado (um script bash) e o
        firstboot baixa o binário Rust. Se o download/`dpkg -i` falhasse, o
        script antigo marcava /var/lib/reims/firstboot-done do mesmo jeito e a
        máquina ficava com o fallback para sempre: `reims-ctl` respondia com o
        nosso programa e nunca baixava a recuperação do macOS.
        """
        fb = (REPO_ROOT / "packaging" / "templates" / "reims-core" / "usr" / "bin"
              / "reims-firstboot-setup").read_text(encoding="utf-8")
        self.assertIn("upstream_installed()", fb)
        self.assertIn('grep -q "reims-vgpu"', fb)
        touch_idx = fb.index('touch "${FLAG_FILE}"')
        check_idx = fb.index("if ! upstream_installed")
        self.assertLess(check_idx, touch_idx, "a checagem precisa vir antes do touch")

    def test_iso_installs_kernel_before_initramfs(self) -> None:
        remaster = (REPO_ROOT / "iso-builder" / "scripts" / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn("reims-install-kernel", remaster)
        kernel_idx = remaster.index("/usr/bin/reims-install-kernel")
        initramfs_idx = remaster.index("update-initramfs", kernel_idx)
        self.assertLess(kernel_idx, initramfs_idx, "kernel deve ser instalado antes do initramfs")

    def test_iso_warns_when_kernel_cannot_be_installed(self) -> None:
        remaster = (REPO_ROOT / "iso-builder" / "scripts" / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn("AVISO: kernel >= 7.2", remaster)


class TestHeadersMustNotBreakDpkg(unittest.TestCase):
    """Headers mainline não podem deixar o dpkg quebrado no rootfs do ISO.

    `linux-headers-7.3.7-070307-generic` depende de `linux-headers-7.3.7-070307`
    e de `libssl4` (ausente no 24.04). Instalar os headers sem satisfazer isso
    deixava o apt do rootfs inutilizável ("You might want to run 'apt
    --fix-broken install'"), e era por isso que `apt-get install
    grub-efi-amd64-bin` falhava e o ISO era publicado sem os módulos do GRUB —
    a instalação só terminava com internet.
    """

    def test_headers_are_skipped_without_libssl4(self) -> None:
        text = _read()
        self.assertIn("libssl4 ausente", text)
        # A instalação dos headers precisa estar atrás de uma checagem.
        self.assertIn("/usr/lib/x86_64-linux-gnu/libssl.so.4", text)

    def test_leftover_broken_headers_are_purged(self) -> None:
        text = _read()
        self.assertIn("dpkg --purge --force-depends", text)
        self.assertIn("dpkg --configure -a", text)

    def test_headers_are_not_installed_unconditionally(self) -> None:
        text = _read()
        # Garante que o loop de headers não fica solto fora do `if`.
        idx_check = text.index("libssl.so.4")
        idx_loop = text.index('grep -oE "href=\\"[^\\"]*linux-headers-')
        self.assertLess(idx_check, idx_loop, "o loop de headers deve vir depois da checagem de libssl4")


if __name__ == "__main__":
    unittest.main()

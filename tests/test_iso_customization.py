"""Tests for the ISO customization pipeline (branding actually reaches the image).

These tests protect the audit fixes from reims-os issue #1:
  * build_iso.sh must apply iso-builder/customization/** before mksquashfs;
  * the REIMS_COMMIT audit stamp must be embedded in the image;
  * build_iso.sh must not hardcode package versions;
  * reims-boot-theme-apply must not fall back to developer home paths.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ISO_SCRIPTS = REPO_ROOT / "iso-builder" / "scripts"
CUSTOM_DIR = REPO_ROOT / "iso-builder" / "customization"
CORE_TEMPLATE = REPO_ROOT / "packaging" / "templates" / "reims-core"


class TestBuildIsoCustomization(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        for script in ISO_SCRIPTS.glob("*.sh"):
            os.chmod(script, 0o755)

    def test_apply_customization_script_exists_and_strict(self):
        script = ISO_SCRIPTS / "apply_customization.sh"
        self.assertTrue(script.exists(), "apply_customization.sh not found")
        self.assertTrue(script.stat().st_mode & 0o111, "apply_customization.sh must be executable")
        text = script.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))
        self.assertIn("set -euo pipefail", text)

    def test_apply_customization_has_no_developer_home_paths(self):
        text = (ISO_SCRIPTS / "apply_customization.sh").read_text(encoding="utf-8")
        self.assertNotIn("/home/joao", text)
        self.assertNotIn("/Users/", text)

    def test_apply_customization_dry_run(self):
        script = ISO_SCRIPTS / "apply_customization.sh"
        res = subprocess.run([str(script), "--dry-run"], capture_output=True, text=True)
        self.assertEqual(
            res.returncode,
            0,
            f"apply_customization.sh --dry-run failed:\n{res.stdout}\n{res.stderr}",
        )
        self.assertIn("dry-run", res.stdout)

    def test_build_iso_applies_customization(self):
        text = (ISO_SCRIPTS / "build_iso.sh").read_text(encoding="utf-8")
        # A customização precisa ser aplicada ao rootfs e à árvore da ISO.
        self.assertIn('apply_customization.sh" "${BUILD_DIR}/chroot"', text)
        self.assertIn('apply_customization.sh" "${BUILD_DIR}/chroot" "${BUILD_DIR}/image"', text)
        # E deve ocorrer ANTES do mksquashfs que congela o rootfs.
        apply_pos = text.index('apply_customization.sh" "${BUILD_DIR}/chroot"')
        squash_pos = text.index("mksquashfs \"${BUILD_DIR}/chroot\"")
        self.assertLess(apply_pos, squash_pos, "customization must be applied before mksquashfs")

    def test_apply_customization_removes_bloatware(self):
        """remove-packages.list precisa ser APLICADA, não só validada.

        A issue #1 apontou que o build nunca removia os pacotes da lista.
        """
        text = (ISO_SCRIPTS / "apply_customization.sh").read_text(encoding="utf-8")
        self.assertIn("remove-packages.list", text)
        self.assertIn("dpkg --purge", text)
        # A remoção tem de acontecer dentro do chroot e antes do mksquashfs.
        purge_pos = text.index("dpkg --purge")
        self.assertGreater(purge_pos, 0)
        build_text = (ISO_SCRIPTS / "build_iso.sh").read_text(encoding="utf-8")
        apply_pos = build_text.index('apply_customization.sh" "${BUILD_DIR}/chroot"')
        squash_pos = build_text.index('mksquashfs "${BUILD_DIR}/chroot"')
        self.assertLess(apply_pos, squash_pos)

    def test_apply_customization_bloatware_survives_missing_dpkg(self):
        """Um rootfs sem dpkg não pode quebrar a aplicação do branding."""
        script = ISO_SCRIPTS / "apply_customization.sh"
        with tempfile.TemporaryDirectory() as tmp:
            rootfs = Path(tmp) / "chroot"
            rootfs.mkdir()
            res = subprocess.run(
                [str(script), str(rootfs)], capture_output=True, text=True
            )
        self.assertEqual(res.returncode, 0, res.stderr[-1200:])

    def test_build_iso_embeds_reims_commit_stamp(self):
        text = (ISO_SCRIPTS / "build_iso.sh").read_text(encoding="utf-8")
        self.assertIn("REIMS_COMMIT", text)
        self.assertIn("/etc/reims-commit", text)
        self.assertIn(".disk/reims-commit", text)

    def test_disk_stamp_is_written_after_mkdir(self):
        """O stamp .disk/reims-commit não pode ser escrito antes de criar .disk.

        O CI falhou com "image/.disk/reims-commit: No such file or directory"
        quando o printf vinha antes do mkdir -p .../.disk.
        """
        text = (ISO_SCRIPTS / "build_iso.sh").read_text(encoding="utf-8")
        mkdir_pos = text.index('mkdir -p "${BUILD_DIR}/image/isolinux" "${BUILD_DIR}/image/boot/grub" "${BUILD_DIR}/image/.disk"')
        stamp_pos = text.index('> "${BUILD_DIR}/image/.disk/reims-commit"')
        self.assertLess(mkdir_pos, stamp_pos, ".disk must exist before the stamp is written")

    def test_build_iso_does_not_hardcode_package_version(self):
        text = (ISO_SCRIPTS / "build_iso.sh").read_text(encoding="utf-8")
        self.assertNotIn("reims-core_0.1.0_all.deb", text)
        self.assertNotIn("reims-gui_0.1.0_all.deb", text)
        self.assertIn('compgen -G "${DIST_DIR}/${pkg}_*.deb"', text)

    def test_build_iso_dry_run_reports_stamp_and_customization(self):
        # REIMS_STABLE=1 é rede de segurança: se o dry-run voltar a compilar
        # pacotes, não pode ser o build upstream do reims-vgpu (~15 min).
        env = dict(os.environ, REIMS_STABLE="1")
        res = subprocess.run(
            [str(ISO_SCRIPTS / "build_iso.sh"), "--dry-run"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(res.returncode, 0, f"dry-run failed:\n{res.stdout}\n{res.stderr}")
        self.assertIn("REIMS_COMMIT", res.stdout)
        self.assertIn("apply_customization.sh validado (dry-run)", res.stdout)
        self.assertIn("Validação do pipeline de ISO concluída com 100% de sucesso!", res.stdout)
        # Dry-run valida, não compila: com dist/ vazio isto disparava um build
        # upstream completo só para imprimir a lista de pacotes.
        self.assertNotIn("Compilando pacotes Debian", res.stdout)

    def test_dry_run_exits_before_any_package_build(self):
        text = (ISO_SCRIPTS / "build_iso.sh").read_text(encoding="utf-8")
        dry_run_pos = text.index('if [[ "${DRY_RUN}" == "true" ]]')
        build_pos = text.index('"${REPO_ROOT}/packaging/scripts/build_all.sh"')
        self.assertLess(
            dry_run_pos,
            build_pos,
            "o bloco de --dry-run precisa sair antes de qualquer build_all.sh",
        )

    def test_apply_customization_populates_temp_rootfs(self):
        """Runs apply_customization.sh for real against a throwaway rootfs."""
        import tempfile

        script = ISO_SCRIPTS / "apply_customization.sh"
        with tempfile.TemporaryDirectory() as tmp:
            rootfs = Path(tmp) / "rootfs"
            iso_stage = Path(tmp) / "iso"
            (rootfs / "etc/default").mkdir(parents=True)
            (rootfs / "etc/default/grub").write_text(
                'GRUB_DISTRIBUTOR="Ubuntu"\nGRUB_THEME="/boot/grub/themes/ubuntu/theme.txt"\n',
                encoding="utf-8",
            )
            (iso_stage / "boot/grub").mkdir(parents=True)
            (iso_stage / "boot/grub/grub.cfg").write_text(
                'menuentry "Try or Install Lubuntu" { linux /casper/vmlinuz }\n',
                encoding="utf-8",
            )

            res = subprocess.run(
                [str(script), str(rootfs), str(iso_stage)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, f"apply failed:\n{res.stdout}\n{res.stderr}")

            # GRUB theme, wallpaper, touchpad, LXQt, Calamares, prompt
            self.assertTrue((rootfs / "usr/share/grub/themes/reims/theme.txt").is_file())
            self.assertTrue((rootfs / "usr/share/backgrounds/reims-wallpaper.png").is_file())
            self.assertTrue((rootfs / "etc/X11/xorg.conf.d/90-touchpad.conf").is_file())
            self.assertTrue((rootfs / "usr/bin/reims-touchpad").stat().st_mode & 0o111)
            self.assertTrue((rootfs / "etc/xdg/lxqt/lxqt.conf").is_file())
            self.assertTrue((rootfs / "etc/calamares/branding/reims/branding.desc").is_file())
            self.assertTrue((rootfs / "usr/bin/reims-installer-prompt").is_file())

            grub = (rootfs / "etc/default/grub").read_text(encoding="utf-8")
            self.assertIn('GRUB_DISTRIBUTOR="Reims Desktop"', grub)
            self.assertIn('GRUB_THEME="/usr/share/grub/themes/reims/theme.txt"', grub)

            # ISO boot tree got the themed GRUB config + entry rewrite
            boot_cfg = (iso_stage / "boot/grub/grub.cfg").read_text(encoding="utf-8")
            self.assertIn("Experimentar ou Instalar o Reims Desktop", boot_cfg)
            self.assertIn("themes/reims/theme.txt", boot_cfg)
            self.assertTrue((iso_stage / ".disk/info").is_file())


class TestReimsCoreShipsBootAssets(unittest.TestCase):
    """reims-core must package what reims-boot-theme-apply / touchpad expect."""

    def test_boot_theme_apply_has_no_hardcoded_fallback(self):
        script = CORE_TEMPLATE / "usr" / "bin" / "reims-boot-theme-apply"
        self.assertTrue(script.exists())
        text = script.read_text(encoding="utf-8")
        self.assertNotIn("/home/joao", text)
        self.assertNotIn("CANDIDATE", text)
        self.assertIn('THEME_SRC="/usr/share/grub/themes/reims"', text)
        self.assertIn("set -euo pipefail", text)

    def test_build_core_packages_expected_assets(self):
        text = (REPO_ROOT / "packaging" / "scripts" / "build_core_deb.sh").read_text(encoding="utf-8")
        # Assets exigidos por reims-boot-theme-apply, reims-touchpad, Calamares e LXQt.
        self.assertIn("iso-builder/customization/grub/", text)
        self.assertIn("reims-touchpad.sh", text)
        self.assertIn("90-touchpad.conf", text)
        self.assertIn("reims-touchpad.desktop", text)
        self.assertIn("calamares/branding/reims", text)
        self.assertIn("lxqt.conf", text)

    def test_firstboot_setup_installs_reims_web(self):
        setup = CORE_TEMPLATE / "usr" / "bin" / "reims-firstboot-setup"
        text = setup.read_text(encoding="utf-8")
        self.assertIn("apt-get install -y reims-core reims-gui reims-web", text)


class TestVerifyIsoCommit(unittest.TestCase):
    """verify_iso_commit.sh asserts which commit produced a given ISO tree."""

    @classmethod
    def setUpClass(cls):
        cls.script = ISO_SCRIPTS / "verify_iso_commit.sh"
        os.chmod(cls.script, 0o755)

    def _make_iso_dir(self, tmp: str, commit: str) -> Path:
        root = Path(tmp) / "iso"
        (root / ".disk").mkdir(parents=True)
        (root / ".disk" / "reims-commit").write_text(
            f"REIMS_COMMIT={commit}\nREIMS_VERSION=0.1.0\n", encoding="utf-8"
        )
        return root

    def test_matching_commit_passes(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_iso_dir(tmp, "deadbeef1234")
            res = subprocess.run(
                [str(self.script), str(root), "--expect", "deadbeef1234"],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("commit esperado", res.stdout)

    def test_mismatched_commit_fails(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = self._make_iso_dir(tmp, "deadbeef1234")
            res = subprocess.run(
                [str(self.script), str(root), "--expect", "cafebabe5678"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("difere do esperado", res.stderr)

    def test_missing_stamp_fails(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "iso"
            (root / ".disk").mkdir(parents=True)
            res = subprocess.run(
                [str(self.script), str(root), "--expect", "x"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("não encontrado", res.stderr)

    def test_iso_workflow_uses_verifier(self):
        text = (REPO_ROOT / ".github" / "workflows" / "build-iso.yml").read_text(encoding="utf-8")
        self.assertIn("verify_iso_commit.sh", text)


class TestWebBundleWiring(unittest.TestCase):
    def test_build_web_rebuilds_frontend(self):
        text = (REPO_ROOT / "packaging" / "scripts" / "build_web_deb.sh").read_text(encoding="utf-8")
        self.assertIn("npm ci", text)
        self.assertIn("npm run build", text)
        self.assertIn("frontend_bundle.py", text)


if __name__ == "__main__":
    unittest.main()

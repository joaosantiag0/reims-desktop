from __future__ import annotations
import os
import subprocess
import unittest
from pathlib import Path


class TestIsoBuilder(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.repo_root = Path(__file__).resolve().parent.parent.parent
        cls.config_dir = cls.repo_root / "iso-builder" / "config"
        cls.scripts_dir = cls.repo_root / "iso-builder" / "scripts"

        # Make script executable
        build_script = cls.scripts_dir / "build_iso.sh"
        if build_script.exists():
            os.chmod(build_script, 0o755)

    def test_packages_list_no_bloatware(self):
        pkg_file = self.config_dir / "packages.list"
        self.assertTrue(pkg_file.exists())

        bloat_candidates = [
            "libreoffice",
            "thunderbird",
            "vlc",
            "totem",
            "rhythmbox",
            "gnome-games",
            "aisleriot",
            "snapd",
        ]

        with open(pkg_file, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]

        for bloat in bloat_candidates:
            self.assertFalse(
                any(bloat in pkg for pkg in lines),
                f"Bloatware package '{bloat}' found in minimal packages.list",
            )

    def test_packages_list_essential_components(self):
        pkg_file = self.config_dir / "packages.list"
        with open(pkg_file, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]

        essential = [
            "linux-firmware",
            "libvulkan1",
            "mesa-vulkan-drivers",
            "network-manager",
            "bluez",
            "blueman",
            "pipewire",
            "wireplumber",
            "lxqt-core",
            "calamares",
            "qemu-system-x86",
        ]

        for pkg in essential:
            self.assertIn(
                pkg,
                lines,
                f"Essential package '{pkg}' missing from packages.list",
            )

    def test_calamares_settings_validity(self):
        settings_file = self.config_dir / "calamares" / "settings.conf"
        self.assertTrue(settings_file.exists())
        content = settings_file.read_text(encoding="utf-8")

        self.assertIn("branding: reims", content)
        self.assertIn("welcome", content)
        self.assertIn("locale", content)
        self.assertIn("keyboard", content)
        self.assertIn("partition", content)
        self.assertIn("contextualprocess", content)
        self.assertNotIn("pkgselect", content, "pkgselect screen should be removed from Calamares settings")

    def test_calamares_post_install_groups(self):
        settings = (self.config_dir / "calamares" / "settings.conf").read_text(encoding="utf-8")
        self.assertIn("shellprocess@post_install_cleanup", settings)
        self.assertIn("shellprocess_post_install.conf", settings)

        post_file = self.config_dir / "calamares" / "modules" / "shellprocess_post_install.conf"
        self.assertTrue(post_file.exists())
        content = post_file.read_text(encoding="utf-8")

        self.assertIn("script:", content)
        self.assertIn("kvm", content)
        self.assertIn("render", content)
        self.assertNotIn("${USER}", content, "Calamares chroot must not rely on ${USER} for usermod")
        self.assertIn("for g in kvm render video", content)
        self.assertNotIn(
            "usermod -aG kvm,render,video",
            content,
            "one usermod per group: a missing group must not abort the others",
        )
        self.assertNotIn(
            "{Desktop",
            content,
            "brace expansion is not supported by /bin/sh (Calamares shellprocess)",
        )
        self.assertIn("Área\\\\ de\\\\ Trabalho", content)

    def test_calamares_bootloader_context_does_not_need_a_cd_pool(self):
        """O ISO é montado por debootstrap: não existe pool/ + dists/ para o apt-cdrom."""
        modules = self.config_dir / "calamares" / "modules"
        before = modules / "before_bootloader_context.conf"
        mkdirs = modules / "before_bootloader_mkdirs_context.conf"

        self.assertTrue(before.exists(), "contexto before_bootloader ausente")
        self.assertTrue(mkdirs.exists(), "contexto before_bootloader_mkdirs ausente")

        for path in (before, mkdirs):
            content = path.read_text(encoding="utf-8")
            self.assertIn("firmwareType:", content)
            commands = [
                line.strip()
                for line in content.splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
            for line in commands:
                self.assertNotIn(
                    "apt-cdrom",
                    line,
                    f"{path.name} não pode rodar apt-cdrom: o ISO não tem pool/dists",
                )

    def test_calamares_settings_uses_bundled_bootloader_contexts(self):
        settings = (self.config_dir / "calamares" / "settings.conf").read_text(encoding="utf-8")
        self.assertIn("before_bootloader_context.conf", settings)
        self.assertIn("before_bootloader_mkdirs_context.conf", settings)

    def test_packages_include_bootloader_tools(self):
        pkg_file = self.config_dir / "packages.list"
        with open(pkg_file, "r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]

        for pkg in ("grub-efi-amd64-bin", "grub-pc-bin", "efibootmgr"):
            self.assertIn(pkg, lines, f"pacote de boot '{pkg}' ausente do ISO")

    def test_grub_finds_the_iso_by_its_own_marker(self):
        """Um disco interno com outro /casper não pode roubar o boot do USB."""
        script = (self.scripts_dir / "build_iso.sh").read_text(encoding="utf-8")
        self.assertIn("--file /.disk/reims-iso.marker", script)
        self.assertNotIn(
            "--file /casper/vmlinuz",
            script,
            "search por /casper/vmlinuz escolhe o disco interno quando ele também tem casper",
        )
        self.assertIn("reims-iso.marker", script)

    def test_calamares_branding_slideshow_exists(self):
        """Sem o show.qml o Calamares aborta: 'Slideshow file ... does not exist'."""
        branding = self.config_dir / "calamares" / "branding" / "reims"
        desc = (branding / "branding.desc").read_text(encoding="utf-8")
        self.assertIn("slideshow:", desc)
        self.assertIn("slideshowAPI:", desc)

        qml = branding / "show.qml"
        self.assertTrue(qml.exists(), "branding declara slideshow mas show.qml não existe")
        content = qml.read_text(encoding="utf-8")
        self.assertIn("calamares.slideshow", content)
        self.assertIn("Presentation", content)

    def test_live_session_autologin_and_install_prompt(self):
        """O live deve entrar sozinho e abrir o prompt de instalação."""
        autologin = self.repo_root / "iso-builder" / "customization" / "reims-live-autologin.conf"
        prompt = self.repo_root / "iso-builder" / "customization" / "reims-install-prompt.desktop"

        self.assertTrue(autologin.exists())
        autologin_text = autologin.read_text(encoding="utf-8")
        self.assertIn("User=reims", autologin_text)
        self.assertIn("Session=lxqt", autologin_text)

        self.assertTrue(prompt.exists())
        prompt_text = prompt.read_text(encoding="utf-8")
        self.assertIn("/usr/bin/reims-installer-prompt", prompt_text)
        # guarda: o prompt não pode aparecer no sistema instalado
        self.assertIn("/cdrom/.disk/info", prompt_text)

        modules = self.config_dir / "calamares" / "modules"
        cleanup = modules / "reims_live_cleanup.conf"
        self.assertTrue(cleanup.exists())
        self.assertIn("10-reims-live-autologin.conf", cleanup.read_text(encoding="utf-8"))

        settings = (self.config_dir / "calamares" / "settings.conf").read_text(encoding="utf-8")
        self.assertIn("shellprocess@reims_live_cleanup", settings)

    def test_slim_iso_script_and_workflow(self):
        """O ISO do Lubuntu precisa caber nos 2 GiB do GitHub (slim + workflow)."""
        slim = self.scripts_dir / "slim_iso.sh"
        self.assertTrue(slim.exists(), "slim_iso.sh ausente")
        content = slim.read_text(encoding="utf-8")
        for expected in (
            "-comp xz",
            "boot/grub/efi.img",
            "boot=casper",
            "/.disk/reims-iso.marker",
            ".disk/reims-commit",
            "/etc/reims-commit",
        ):
            self.assertIn(expected, content, f"slim_iso.sh sem '{expected}'")

        workflow = self.repo_root / ".github" / "workflows" / "build-iso-lubuntu.yml"
        self.assertTrue(workflow.exists(), "workflow do ISO Lubuntu ausente")
        wf = workflow.read_text(encoding="utf-8")
        self.assertIn('"v*"', wf)
        self.assertIn("remaster_iso.sh", wf)
        self.assertIn("slim_iso.sh", wf)
        self.assertIn("softprops/action-gh-release", wf)

    def test_bootloader_uses_its_own_efi_id(self):
        """efiBootloaderId próprio evita reaproveitar o stub /EFI/ubuntu antigo."""
        bootloader = self.config_dir / "calamares" / "modules" / "bootloader.conf"
        self.assertTrue(bootloader.exists())
        content = bootloader.read_text(encoding="utf-8")
        self.assertIn('efiBootloaderId: "reims"', content)
        self.assertNotIn('efiBootloaderId: "ubuntu"', content)

    def test_iso_workflows_refuse_tags_outside_main(self):
        """Produção só pode ser publicada a partir de tag alcançável da main."""
        for name in ("build-iso.yml", "build-iso-lubuntu.yml"):
            wf_path = self.repo_root / ".github" / "workflows" / name
            self.assertTrue(wf_path.exists(), f"{name} ausente")
            content = wf_path.read_text(encoding="utf-8")
            self.assertIn("merge-base --is-ancestor", content, f"{name} sem guarda de tag")
            self.assertIn("refs/tags/", content)

    def test_iso_builder_dry_run(self):
        script = self.scripts_dir / "build_iso.sh"
        # REIMS_STABLE=1 é rede de segurança: se o dry-run voltar a compilar
        # pacotes, não pode ser o build upstream do reims-vgpu (~15 min).
        env = dict(os.environ, REIMS_STABLE="1")
        res = subprocess.run([str(script), "--dry-run"], capture_output=True, text=True, env=env)
        self.assertEqual(
            res.returncode,
            0,
            f"build_iso.sh --dry-run failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        self.assertIn("Validação do pipeline de ISO concluída com 100% de sucesso!", res.stdout)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations
import os
import subprocess
import unittest
from pathlib import Path


class TestIsoRemastering(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.repo_root = Path(__file__).resolve().parent.parent.parent
        cls.custom_dir = cls.repo_root / "iso-builder" / "customization"
        cls.scripts_dir = cls.repo_root / "iso-builder" / "scripts"

        script = cls.scripts_dir / "remaster_iso.sh"
        if script.exists():
            os.chmod(script, 0o755)

    def test_wallpaper_exists_and_valid_svg(self):
        wp = self.custom_dir / "wallpaper.svg"
        wp_png = self.custom_dir / "reims-wallpaper.png"
        self.assertTrue(wp.exists(), "wallpaper.svg not found")
        self.assertTrue(wp_png.exists(), "reims-wallpaper.png not found")
        content = wp.read_text(encoding="utf-8")
        self.assertIn("<svg", content)
        self.assertIn("REIMS OS", content)

    def test_remove_packages_list(self):
        pkg_file = self.custom_dir / "remove-packages.list"
        self.assertTrue(pkg_file.exists(), "remove-packages.list not found")
        content = pkg_file.read_text(encoding="utf-8")
        self.assertIn("libreoffice", content)
        self.assertIn("transmission", content)
        self.assertIn("vlc", content)
        self.assertIn("firefox", content)

    def test_desktop_conf_reims_branding(self):
        pcmanfm = self.custom_dir / "pcmanfm-qt-desktop.conf"
        lxqt_conf = self.custom_dir / "lxqt.conf"

        self.assertTrue(pcmanfm.exists())
        self.assertTrue(lxqt_conf.exists())

        self.assertIn("reims-wallpaper.svg", pcmanfm.read_text(encoding="utf-8"))
        self.assertIn("reims", lxqt_conf.read_text(encoding="utf-8"))

    def test_installer_prompt_and_boot_logo_exist(self):
        prompt_py = self.custom_dir / "reims-installer-prompt.py"
        logo_png = self.custom_dir / "reims-logo.png"

        self.assertTrue(prompt_py.exists(), "reims-installer-prompt.py not found")
        self.assertTrue(logo_png.exists(), "reims-logo.png not found")
        self.assertGreater(logo_png.stat().st_size, 1000)

        content = prompt_py.read_text(encoding="utf-8")
        self.assertIn("#!/usr/bin/env python3", content)
        self.assertIn("ReimsInstallerPromptWindow", content)
        self.assertIn("Experimentar Reims Desktop (Live CD)", content)
        self.assertIn("Instalar o Reims Desktop", content)

    def test_touchpad_config_exists(self):
        conf = self.custom_dir / "90-touchpad.conf"
        sh = self.custom_dir / "reims-touchpad.sh"
        desktop = self.custom_dir / "reims-touchpad.desktop"

        self.assertTrue(conf.exists(), "90-touchpad.conf not found")
        self.assertTrue(sh.exists(), "reims-touchpad.sh not found")
        self.assertTrue(desktop.exists(), "reims-touchpad.desktop not found")

        conf_content = conf.read_text(encoding="utf-8")
        self.assertIn('Option "Tapping" "True"', conf_content)
        self.assertIn('Option "ClickMethod" "clickfinger"', conf_content)

        sh_content = sh.read_text(encoding="utf-8")
        self.assertIn("xinput set-prop", sh_content)
        self.assertIn("libinput Tapping Enabled", sh_content)

    def test_calamares_reims_branding_and_desktop_installer(self):
        calamares_desc = self.repo_root / "iso-builder" / "config" / "calamares" / "branding" / "reims" / "branding.desc"
        self.assertTrue(calamares_desc.exists(), "branding.desc for reims not found")
        content = calamares_desc.read_text(encoding="utf-8")
        self.assertIn('slideshow:', content)
        self.assertIn('"show.qml"', content)
        self.assertIn("slideshowAPI:", content)
        self.assertIn("productName:", content)
        self.assertIn("Reims Desktop", content)

        script = self.scripts_dir / "remaster_iso.sh"
        script_content = script.read_text(encoding="utf-8")
        self.assertIn("lubuntu-calamares.desktop", script_content)
        self.assertIn("Install Reims Desktop", script_content)
        self.assertIn("rm -f \"${SKEL_DIR}/Desktop/install-reims.desktop\"", script_content)
        self.assertIn("pkgselect", script_content)
        self.assertIn('cp -v "${CONFIG_DIR}/calamares/settings.conf"', script_content)

    def test_remaster_script_dry_run(self):
        script = self.scripts_dir / "remaster_iso.sh"
        res = subprocess.run([str(script), "--dry-run"], capture_output=True, text=True)
        self.assertEqual(
            res.returncode,
            0,
            f"remaster_iso.sh --dry-run failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        self.assertIn("Script de remasterização testado com 100% de sucesso!", res.stdout)
        self.assertIn("✓ Tema do seletor de boot GRUB do Reims Desktop validado.", res.stdout)

    def test_grub_theme_files_exist_and_valid(self):
        grub_dir = self.custom_dir / "grub"
        self.assertTrue(grub_dir.is_dir(), "grub directory not found")

        theme_txt = grub_dir / "theme.txt"
        self.assertTrue(theme_txt.exists(), "theme.txt not found")
        content = theme_txt.read_text(encoding="utf-8")
        self.assertIn('desktop-image: "background.png"', content)
        self.assertIn("Reims Desktop", content)
        self.assertIn("+ boot_menu", content)
        self.assertIn('selected_item_pixmap_style = "select_*.png"', content)
        # O menu de boot deve ser em inglês por padrão.
        self.assertIn("Starting in %d seconds...", content)
        self.assertNotIn("Iniciando", content)
        self.assertNotIn("Pressione Enter", content)

        cfg = grub_dir / "50_reims_theme.cfg"
        self.assertTrue(cfg.exists(), "50_reims_theme.cfg not found")
        cfg_content = cfg.read_text(encoding="utf-8")
        self.assertIn('GRUB_DISTRIBUTOR="Reims Desktop"', cfg_content)
        self.assertIn('GRUB_THEME="/usr/share/grub/themes/reims/theme.txt"', cfg_content)

        bg = grub_dir / "background.png"
        self.assertTrue(bg.exists(), "background.png not found")
        self.assertGreater(bg.stat().st_size, 50000, "background.png is too small")

        logo = grub_dir / "logo.png"
        self.assertTrue(logo.exists(), "logo.png not found")
        self.assertGreater(logo.stat().st_size, 1000, "logo.png is too small")

        # Verifica todos os 9 arquivos do 9-slice pixmap
        slice_names = ["select_c", "select_e", "select_n", "select_ne", "select_nw", "select_s", "select_se", "select_sw", "select_w"]
        for sname in slice_names:
            sfile = grub_dir / f"{sname}.png"
            self.assertTrue(sfile.exists(), f"9-slice component {sname}.png not found")
            self.assertGreater(sfile.stat().st_size, 0)

    def test_remaster_script_contains_grub_injection(self):
        script = self.scripts_dir / "remaster_iso.sh"
        content = script.read_text(encoding="utf-8")
        self.assertIn("themes/reims", content)
        self.assertIn("50_reims_theme.cfg", content)
        self.assertIn("update-grub", content)
        self.assertIn("Try or Install Reims Desktop", content)

    def test_plymouth_frames_stay_small(self):
        """O logo 1024x1024 não pode ir para cada frame do Plymouth.

        Fazer isso gravava ~460 PNGs de ~1 MB no initrd (~485 MB no total), o
        que estoura a RAM de VMs simples e trava o boot na splash (visto no
        Hyper-V). A splash usa UM frame de 256x256 (~76 KB).
        """
        content = (self.scripts_dir / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn('rm -f "${spinner_dst}/animation-"*.png', content)
        self.assertIn('cp -f "${splash_logo}" "${spinner_dst}/throbber-0001.png"', content)
        self.assertIn("reims-logo-256.png", content)

    def test_plymouth_does_not_use_the_firmware_logo(self):
        """O splash não pode mostrar o logo do firmware no lugar do Reims.

        O tema vinha como `two-step` + `UseFirmwareBackground=true`: em UEFI o
        Plymouth pintava a imagem BGRT do firmware (a marca do notebook) como
        fundo da splash. O módulo segue `two-step` (o caminho que o Lubuntu
        testa); o firmware background é que sai.
        """
        content = (self.scripts_dir / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn("s/^UseFirmwareBackground=true/UseFirmwareBackground=false/", content)

    def test_plymouth_shows_the_logo_frame(self):
        """O que a splash desenha é o frame do ImageDir, não o watermark.

        Com os 32x32 do tema spinner o boot mostrava uma bolinha genérica e o
        logo não aparecia em lugar nenhum. O frame central tem de ser o logo.
        """
        content = (self.scripts_dir / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn('cp -f "${splash_logo}" "${spinner_dst}/animation-0001.png"', content)
        self.assertNotIn('spinner_src="${ROOTFS}/usr/share/plymouth/themes/spinner"', content)

    def test_boot_does_not_dump_systemd_status_on_the_console(self):
        """`systemd.show_status=1` imprimia os serviços na tela do usuário.

        O `console=ttyS0` que o CI usa fazia o systemd despejar a lista de
        serviços no console gráfico a cada boot e desligamento, escondendo a
        splash. O serial continua ligado; o status verboso, não.
        """
        slim = (self.scripts_dir / "slim_iso.sh").read_text(encoding="utf-8")
        self.assertIn("systemd.show_status=0", slim)
        # A linha que injeta tokens no GRUB não pode carregar console=ttyS0
        # (comentários podem citar por quê).
        line = next(
            ln for ln in slim.splitlines() if ln.startswith("SERIAL_CONSOLE=")
        )
        self.assertNotIn("console=", line)

        autoinstall = (
            self.repo_root / "iso-builder" / "live" / "autoinstall" / "reims-autoinstall.sh"
        ).read_text(encoding="utf-8")
        self.assertIn("systemd.show_status=0", autoinstall)
        # O valor que vai para o cmdline, não a menção em comentário.
        self.assertNotIn('systemd.show_status=1"', autoinstall)

    def test_plymouth_logo_is_sized_for_the_splash(self):
        """O logo do splash não pode ser o PNG de marca 1024x1024.

        O módulo `script` desenha a imagem em tamanho natural; 1024x1024 fica
        maior que a tela. O remaster deve preferir a versão 256x256.
        """
        content = (self.scripts_dir / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn("plymouth/reims-logo-256.png", content)
        asset = (
            self.repo_root / "iso-builder" / "customization" / "plymouth"
            / "reims-logo-256.png"
        )
        self.assertTrue(asset.is_file(), f"asset ausente: {asset}")

    def test_slim_iso_rejects_oversized_initrd(self):
        """O slim deve falhar antes de publicar um ISO com initrd gigante."""
        content = (self.scripts_dir / "slim_iso.sh").read_text(encoding="utf-8")
        self.assertIn("MAX_INITRD_BYTES", content)
        self.assertIn('"${TREE}/casper/initrd"', content)
        self.assertIn("initrd_size", content)

    def test_calamares_commands_have_no_undefined_variables(self):
        """O Calamares (CommandList) recusa `$var` em comandos do shellprocess.

        Era a causa de "The commands use variables that are not defined.
        Missing variables are: g,g,3,3,1,g,u." durante a instalação.
        """
        conf = (
            self.repo_root
            / "iso-builder"
            / "config"
            / "calamares"
            / "modules"
            / "shellprocess_post_install.conf"
        )
        content = conf.read_text(encoding="utf-8")
        commands = [line.strip()[1:].strip() for line in content.splitlines() if line.strip().startswith("- ")]
        self.assertTrue(commands, "shellprocess_post_install.conf sem comandos")
        for command in commands:
            self.assertNotIn("$", command, f"comando com variável não declarada: {command}")
        self.assertIn("/usr/local/sbin/reims-post-install", content)

    def test_post_install_hook_script_is_shipped(self):
        hook = (
            self.repo_root
            / "iso-builder"
            / "config"
            / "calamares"
            / "scripts"
            / "reims-post-install.sh"
        )
        self.assertTrue(hook.exists(), "reims-post-install.sh não encontrado")
        text = hook.read_text(encoding="utf-8")
        self.assertIn("set -euo pipefail", text)
        self.assertIn("usermod -aG", text)
        self.assertIn("reims-boot-theme-apply", text)

        remaster = (self.scripts_dir / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn("calamares/scripts", remaster)
        self.assertIn("/usr/local/sbin", remaster)
        slim = (self.scripts_dir / "slim_iso.sh").read_text(encoding="utf-8")
        self.assertIn("SCRIPTS_DIR", slim)

    def test_post_install_hook_script_is_valid_bash(self):
        hook = (
            self.repo_root
            / "iso-builder"
            / "config"
            / "calamares"
            / "scripts"
            / "reims-post-install.sh"
        )
        res = subprocess.run(["bash", "-n", str(hook)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    # --- Instalação precisa funcionar SEM internet ---------------------------
    #
    # A instalação falhava num notebook offline com "Installation Failed" e
    # `apt-get update && apt-get install -y grub-efi-amd64-bin efibootmgr`
    # terminando em 100 ("Temporary failure resolving 'archive.ubuntu.com'").
    # A causa: o rootfs era publicado sem /usr/lib/grub/x86_64-efi porque o
    # `apt-get install` do remaster abortava — o kernel mainline do passo 5
    # deixa o dpkg com dependências quebradas (headers dependem de libssl4).

    def test_remaster_ships_grub_efi_modules_for_offline_install(self):
        """O rootfs precisa trazer /usr/lib/grub/x86_64-efi para o grub-install."""
        content = (self.scripts_dir / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn("/usr/lib/grub/x86_64-efi", content)
        # Conserta o dpkg antes de recorrer ao apt...
        self.assertIn("dpkg --configure -a", content)
        self.assertIn("apt-get -f install", content)
        # ...e ainda tem o host de build como rede de segurança.
        self.assertIn("cp -a /usr/lib/grub/x86_64-efi", content)
        self.assertIn("efibootmgr", content)

    def test_remaster_fails_loudly_without_grub_efi_modules(self):
        """Publicar sem os módulos do GRUB deve avisar, não passar em silêncio."""
        content = (self.scripts_dir / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn("instalação offline de UEFI vai falhar", content)

    def test_calamares_bootloader_step_skips_apt_when_modules_exist(self):
        """Sem rede, o passo do bootloader não pode rodar apt se já há módulos."""
        conf = (
            self.repo_root
            / "iso-builder"
            / "config"
            / "calamares"
            / "modules"
            / "before_bootloader_context.conf"
        )
        content = conf.read_text(encoding="utf-8")
        commands = [
            line.strip()[1:].strip()
            for line in content.splitlines()
            if line.strip().startswith("- command:")
        ]
        self.assertTrue(commands, "before_bootloader_context.conf sem comandos")
        command = commands[0]
        # Sai cedo quando os módulos já existem: nada de apt na instalação normal.
        self.assertIn("/usr/lib/grub/x86_64-efi", command)
        self.assertIn("exit 0", command)
        # O apt só aparece como último recurso, e não pode ser o primeiro passo.
        self.assertLess(
            command.index("/usr/lib/grub/x86_64-efi"),
            command.index("apt-get"),
            "o apt precisa vir depois da checagem dos módulos",
        )

    def test_calamares_bootloader_step_does_not_abort_the_install(self):
        """Faltando os módulos e sem rede, o passo não deve derrubar a instalação.

        O contexto anterior rodava `apt-get update && apt-get install ...` como
        único comando: sem rede o exit 100 abortava o Calamares no fim do
        processo, depois de particionar e copiar o sistema.
        """
        conf = (
            self.repo_root
            / "iso-builder"
            / "config"
            / "calamares"
            / "modules"
            / "before_bootloader_context.conf"
        )
        content = conf.read_text(encoding="utf-8")
        self.assertNotIn('if [ ! -d /usr/lib/grub/x86_64-efi ]; then apt-get update', content)
        # O comando precisa terminar em `exit 0` mesmo quando o apt falha.
        self.assertIn("exit 0", content)
        self.assertIn("nao foi possivel instalar", content)

    def test_calamares_welcome_does_not_require_internet(self):
        """`internet` não pode estar em `required`: o ISO é instalável offline."""
        conf = (
            self.repo_root
            / "iso-builder"
            / "config"
            / "calamares"
            / "modules"
            / "welcome.conf"
        )
        content = conf.read_text(encoding="utf-8")
        required_block = content.split("required:", 1)[1]
        required_entries = {
            line.strip().lstrip("- ").strip()
            for line in required_block.splitlines()
            if line.strip().startswith("- ")
        }
        self.assertNotIn("internet", required_entries)

    def test_remaster_script_is_valid_bash(self):
        script = self.scripts_dir / "remaster_iso.sh"
        res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    # --- SSH must come up active ---------------------------------------------
    #
    # Symptom: on the installed system `systemctl status ssh` said inactive
    # (dead). Ubuntu 24.04 starts SSH by socket activation (ssh.socket), so the
    # daemon stays down until the first connection; and in the post-install hook
    # an unguarded `systemctl enable` aborted the script before reaching SSH.
    # These rules lock both fixes in.

    def test_remaster_enables_ssh_daemon_and_disables_socket_activation(self):
        content = (self.scripts_dir / "remaster_iso.sh").read_text(encoding="utf-8")
        self.assertIn("systemctl disable ssh.socket", content)
        self.assertIn("systemctl enable ssh", content)
        self.assertNotIn("systemctl enable ssh.socket", content)
        # A build without sshd must show up in the log, not vanish in `|| true`.
        self.assertIn("openssh-server não está instalado", content)
        self.assertIn("dpkg --configure -a", content)

    def test_post_install_enables_ssh_through_a_guarded_helper(self):
        hook = (
            self.repo_root
            / "iso-builder"
            / "config"
            / "calamares"
            / "scripts"
            / "reims-post-install.sh"
        )
        content = hook.read_text(encoding="utf-8")
        self.assertIn("enable_unit()", content)
        self.assertIn("enable_unit ssh.service", content)
        self.assertIn("systemctl disable ssh.socket", content)
        # No loose `systemctl enable`: a missing unit used to abort the whole
        # hook (set -e) before SSH was enabled.
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("systemctl enable"):
                self.fail(f"an enable must not abort the hook: {stripped}")
        # SSH is the first service the hook enables.
        self.assertLess(
            content.index("enable_unit ssh.service"),
            content.index("enable_unit sddm"),
            "SSH must be enabled before any optional unit",
        )

    def test_core_postinst_does_not_reenable_ssh_socket(self):
        postinst = (
            self.repo_root
            / "packaging"
            / "templates"
            / "reims-core"
            / "DEBIAN"
            / "postinst"
        )
        content = postinst.read_text(encoding="utf-8")
        self.assertNotIn(
            "systemctl enable ssh.socket",
            content,
            "the postinst re-enabled the socket and left ssh.service inactive",
        )
        self.assertIn("systemctl disable ssh.socket", content)
        self.assertIn("systemctl enable ssh", content)



if __name__ == "__main__":
    unittest.main()

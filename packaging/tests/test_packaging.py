from __future__ import annotations
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


class TestDebianPackaging(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.repo_root = Path(__file__).resolve().parent.parent.parent
        cls.scripts_dir = cls.repo_root / "packaging" / "scripts"
        cls.dist_dir = cls.repo_root / "dist"

        # Ensure scripts are executable
        for script in cls.scripts_dir.glob("*.sh"):
            os.chmod(script, 0o755)
        for py_script in cls.scripts_dir.glob("*.py"):
            os.chmod(py_script, 0o755)

    def _extract_deb_members(self, deb_path: Path):
        """Extracts ar members from a .deb file."""
        members = {}
        with open(deb_path, "rb") as f:
            magic = f.read(8)
            self.assertEqual(magic, b"!<arch>\n", "Not a valid ar archive")

            while True:
                hdr = f.read(60)
                if not hdr or len(hdr) < 60:
                    break
                name = hdr[0:16].decode("ascii").strip()
                size = int(hdr[48:58].decode("ascii").strip())
                data = f.read(size)
                members[name] = data
                # Pad byte if size is odd
                if size % 2 != 0:
                    f.read(1)

        return members

    def test_build_core_package(self):
        cmd = [str(self.scripts_dir / "build_core_deb.sh")]
        res = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"build_core_deb.sh failed: {res.stderr}")

        core_deb = self.dist_dir / "reims-core_0.1.0_all.deb"
        self.assertTrue(core_deb.exists(), "Core deb was not created")

        members = self._extract_deb_members(core_deb)
        self.assertIn("debian-binary", members)
        self.assertIn("control.tar.gz", members)
        self.assertIn("data.tar.gz", members)
        self.assertEqual(members["debian-binary"], b"2.0\n")

        # Inspect data.tar.gz contents
        with tempfile.TemporaryDirectory() as tmp:
            data_tar = Path(tmp) / "data.tar.gz"
            data_tar.write_bytes(members["data.tar.gz"])
            with tarfile.open(data_tar, "r:gz") as tar:
                names = tar.getnames()
                self.assertTrue(any("reims.conf" in n for n in names))
                self.assertTrue(any("99-reims.rules" in n for n in names))
                self.assertTrue(any("reims.list" in n for n in names))
                self.assertTrue(any("reims-desktop-archive-keyring.gpg" in n for n in names))
                self.assertTrue(any("usr/bin/reims-desktop-update" in n for n in names))
                self.assertTrue(any("usr/bin/reims-boot-theme-apply" in n for n in names))
                self.assertTrue(any("usr/bin/reims-clean-bloatware" in n for n in names))
                self.assertTrue(any("usr/bin/reims-update" in n for n in names))
                # Instalador de kernel >= 7.2 (requisito do reims-vgpu).
                self.assertTrue(any("usr/bin/reims-install-kernel" in n for n in names))
                # Marca os atalhos do Desktop como confiáveis (PCManFM-Qt).
                self.assertTrue(any("usr/bin/reims-desktop-trust" in n for n in names))
                self.assertTrue(
                    any("autostart/reims-desktop-trust.desktop" in n for n in names)
                )
                # Golden Gate builder/import helper installed for fresh Reims OS installs.
                self.assertTrue(any("usr/bin/reims-golden-gate" in n for n in names))
                self.assertTrue(
                    any("usr/share/reims-desktop/golden-gate/linux-kvm.patch" in n for n in names)
                )
                self.assertTrue(
                    any("usr/share/reims-desktop/golden-gate/liberator-kvm.patch" in n for n in names)
                )
                self.assertTrue(
                    any("usr/share/reims-desktop/golden-gate/liberator_system.py" in n for n in names)
                )
                self.assertTrue(
                    any("usr/share/reims-desktop/golden-gate/prepare_opencore.py" in n for n in names)
                )
                self.assertTrue(
                    any("usr/share/reims-desktop/golden-gate/LIBERATOR-NOTICE.md" in n for n in names)
                )
                self.assertTrue(any("themes/reims/theme.txt" in n for n in names))
                self.assertTrue(any("themes/reims/background.png" in n for n in names))
                # Assets exigidos por reims-boot-theme-apply / touchpad / Calamares / LXQt
                self.assertTrue(any("usr/bin/reims-touchpad" in n for n in names))
                self.assertTrue(any("xorg.conf.d/90-touchpad.conf" in n for n in names))
                self.assertTrue(any("autostart/reims-touchpad.desktop" in n for n in names))
                self.assertTrue(any("calamares/branding/reims/branding.desc" in n for n in names))
                self.assertTrue(any("etc/xdg/lxqt/lxqt.conf" in n for n in names))

                # O source apt deve ser assinado (sem [trusted=yes])
                for n in names:
                    if n.endswith("reims.list"):
                        member = tar.extractfile(tar.getmember(n))
                        content = member.read().decode("utf-8") if member else ""
                        self.assertIn("signed-by", content)
                        self.assertNotIn("trusted=yes", content)
                        self.assertIn("noble main", content)
                    elif n.endswith("99-reims.rules"):
                        member = tar.extractfile(tar.getmember(n))
                        rules = member.read().decode("utf-8") if member else ""
                        self.assertIn('KERNEL=="udmabuf"', rules)
                        self.assertIn('TAG+="uaccess"', rules)
                    elif n.endswith("modules-load.d/reims.conf"):
                        member = tar.extractfile(tar.getmember(n))
                        mods = member.read().decode("utf-8") if member else ""
                        self.assertIn("udmabuf", mods)
                        # kvm_intel + kvm_amd juntos fazem systemd-modules-load falhar
                        mod_lines = [l.strip() for l in mods.splitlines() if l.strip() and not l.strip().startswith("#")]
                        self.assertNotIn("kvm_intel", mod_lines)
                        self.assertNotIn("kvm_amd", mod_lines)
                    elif n.endswith("usr/bin/reims-firstboot-setup"):
                        member = tar.extractfile(tar.getmember(n))
                        fb = member.read().decode("utf-8") if member else ""
                        self.assertIn("modprobe udmabuf", fb)
                        self.assertIn("reims-ctl-env-setup", fb)
                        # Setup must run as the user, never as root on a user HOME.
                        self.assertIn("runuser -u", fb)
                        self.assertIn("for g in kvm render video", fb)
                        self.assertNotIn("usermod -aG kvm,render,video", fb)
                        # Root chown must be gated by a realpath check.
                        self.assertIn("realpath -e", fb)
                        # O botão "Consertar" do diagnóstico precisa poder
                        # reexecutar o setup mesmo depois do primeiro boot.
                        self.assertIn("REIMS_FORCE", fb)

        with tempfile.TemporaryDirectory() as tmp:
            ctrl_tar = Path(tmp) / "control.tar.gz"
            ctrl_tar.write_bytes(members["control.tar.gz"])
            with tarfile.open(ctrl_tar, "r:gz") as tar:
                postinst_member = next(m for m in tar.getmembers() if m.name.endswith("postinst"))
                postinst = tar.extractfile(postinst_member).read().decode("utf-8")
                self.assertIn('for g in kvm render video', postinst)
                self.assertIn('usermod -aG "${g}" "${u}"', postinst)
                self.assertNotIn("usermod -aG kvm,render,video", postinst)
                self.assertIn("modprobe udmabuf", postinst)
                self.assertLess(postinst.index("modprobe udmabuf"), postinst.index("udevadm trigger"))
                # Links qemu-* precisam existir já na instalação: sem qemu-img
                # o primeiro "create" falhava com "qemu-img is missing".
                self.assertIn("reims-ctl-env-setup", postinst)
                self.assertIn("runuser -u", postinst)

    def test_build_gui_package(self):
        cmd = [str(self.scripts_dir / "build_gui_deb.sh")]
        res = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"build_gui_deb.sh failed: {res.stderr}")

        gui_deb = self.dist_dir / "reims-gui_0.1.0_all.deb"
        self.assertTrue(gui_deb.exists(), "GUI deb was not created")

        members = self._extract_deb_members(gui_deb)
        self.assertIn("debian-binary", members)
        self.assertIn("control.tar.gz", members)
        self.assertIn("data.tar.gz", members)

        # Inspect data.tar.gz contents
        with tempfile.TemporaryDirectory() as tmp:
            data_tar = Path(tmp) / "data.tar.gz"
            data_tar.write_bytes(members["data.tar.gz"])
            with tarfile.open(data_tar, "r:gz") as tar:
                names = tar.getnames()
                self.assertTrue(any("reims-desktop.desktop" in n for n in names))
                self.assertTrue(any("reims-desktop.svg" in n for n in names))
                self.assertTrue(any("reims-desktop.png" in n for n in names))
                self.assertTrue(any("usr/bin/reims-desktop" in n for n in names))
                self.assertTrue(any("usr/bin/reims-gui" in n for n in names))
                self.assertTrue(any("dist-packages/reims_gui" in n for n in names))

    def test_build_all_runner(self):
        # --mock: modo simulado (sem clonar/compilar o upstream). Sem isso, um
        # runner Linux x86_64 tentava o build real do reims-vgpu (~212 MB).
        cmd = [str(self.scripts_dir / "build_all.sh"), "--mock"]
        res = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"build_all.sh failed: {res.stderr}")
        self.assertIn("reims-core_0.1.0_all.deb", res.stdout)
        self.assertIn("reims-gui_0.1.0_all.deb", res.stdout)
        self.assertIn("reims-vgpu_0.1.0_amd64.deb", res.stdout)

        vgpu_deb = self.dist_dir / "reims-vgpu_0.1.0_amd64.deb"
        self.assertTrue(vgpu_deb.exists())
        members = self._extract_deb_members(vgpu_deb)
        with tempfile.TemporaryDirectory() as tmp:
            data_tar = Path(tmp) / "data.tar.gz"
            data_tar.write_bytes(members["data.tar.gz"])
            with tarfile.open(data_tar, "r:gz") as tar:
                names = tar.getnames()
                self.assertTrue(any("usr/bin/reims-desktop-ctl" in n for n in names))
                # O build --mock vai para o ISO (o stack real vem no primeiro
                # boot). Ele não pode ocupar o nome `reims-ctl`: o fallback bash
                # não baixa a recuperação do macOS e o usuário achava que estava
                # usando o reims-ctl do steelbrain/reims-vgpu.
                self.assertFalse(
                    any(n.rstrip("/").endswith("usr/bin/reims-ctl") for n in names),
                    "o pacote simulado não pode instalar /usr/bin/reims-ctl",
                )
                self.assertFalse(
                    any(n.rstrip("/").endswith("usr/bin/reims-util") for n in names),
                    "o pacote simulado não pode instalar /usr/bin/reims-util",
                )

    def test_build_version_override(self):
        """REIMS_VERSION deve trocar Version do control e o nome do .deb."""
        self.addCleanup(self._remove_test_artifacts)
        env = dict(os.environ, REIMS_VERSION="0.1.1+test.20261124")
        res = subprocess.run(
            [str(self.scripts_dir / "build_core_deb.sh")],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(res.returncode, 0, f"build_core_deb.sh failed: {res.stderr}")

        deb = self.dist_dir / "reims-core_0.1.1+test.20261124_all.deb"
        self.assertTrue(deb.exists(), "Version-overridden deb was not created")

        members = self._extract_deb_members(deb)
        with tempfile.TemporaryDirectory() as tmp:
            ctrl_tar = Path(tmp) / "control.tar.gz"
            ctrl_tar.write_bytes(members["control.tar.gz"])
            with tarfile.open(ctrl_tar, "r:gz") as tar:
                member = tar.extractfile("./control") or tar.extractfile("./DEBIAN/control")
                control = member.read().decode("utf-8") if member else ""
                self.assertIn("Version: 0.1.1+test.20261124", control)

    def test_build_gui_stamps_packaged_version_without_mutating_source(self):
        """build_gui_deb.sh must stamp __version__ in the staged package only."""
        self.addCleanup(self._remove_test_artifacts)
        source_init = self.repo_root / "reims-gui" / "src" / "reims_gui" / "__init__.py"
        original_source = source_init.read_text(encoding="utf-8")
        override = "0.6.0+build.20261231214500+abcdef123456"
        env = dict(os.environ, REIMS_VERSION=override)
        res = subprocess.run(
            [str(self.scripts_dir / "build_gui_deb.sh")],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(res.returncode, 0, f"build_gui_deb.sh failed: {res.stderr}")
        self.assertEqual(source_init.read_text(encoding="utf-8"), original_source)

        gui_deb = self.dist_dir / f"reims-gui_{override}_all.deb"
        self.assertTrue(gui_deb.exists(), "Version-overridden GUI deb was not created")
        members = self._extract_deb_members(gui_deb)
        with tempfile.TemporaryDirectory() as tmp:
            data_tar = Path(tmp) / "data.tar.gz"
            data_tar.write_bytes(members["data.tar.gz"])
            with tarfile.open(data_tar, "r:gz") as tar:
                init_member = next(
                    m for m in tar.getmembers()
                    if m.name.endswith("dist-packages/reims_gui/__init__.py")
                )
                init_text = tar.extractfile(init_member).read().decode("utf-8")
                self.assertIn(f'__version__ = "{override}"', init_text)

    def test_firstboot_setup_packaging_and_guard(self):
        """First-boot: scripts + autostart no deb; flag guarda re-execução."""
        cmd = [str(self.scripts_dir / "build_core_deb.sh")]
        res = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"build_core_deb.sh failed: {res.stderr}")

        core_deb = self.dist_dir / "reims-core_0.1.0_all.deb"
        self.assertTrue(core_deb.exists())

        members = self._extract_deb_members(core_deb)
        with tempfile.TemporaryDirectory() as tmp:
            data_tar = Path(tmp) / "data.tar.gz"
            data_tar.write_bytes(members["data.tar.gz"])
            with tarfile.open(data_tar, "r:gz") as tar:
                names = tar.getnames()
                self.assertTrue(any("usr/bin/reims-firstboot-setup" in n for n in names))
                self.assertTrue(any("usr/bin/reims-firstboot-user" in n for n in names))
                self.assertTrue(any("autostart/reims-firstboot.desktop" in n for n in names))

        # Guard do flag: com firstboot-done presente, sai 0 sem tocar em rede/dpkg
        setup = self.repo_root / "packaging" / "templates" / "reims-core" / "usr" / "bin" / "reims-firstboot-setup"
        os.chmod(setup, 0o755)
        with tempfile.TemporaryDirectory() as tmp:
            flag_dir = Path(tmp) / "state"
            flag_dir.mkdir()
            (flag_dir / "firstboot-done").touch()
            env = dict(os.environ, REIMS_STATE_DIR=str(flag_dir))
            res = subprocess.run([str(setup)], capture_output=True, text=True, env=env)
            self.assertEqual(res.returncode, 0, f"setup failed: {res.stderr}")
            self.assertIn("já concluído", res.stdout)

        # Helper de sessão também respeita o flag (sai sem pkexec/nmcli)
        helper = self.repo_root / "packaging" / "templates" / "reims-core" / "usr" / "bin" / "reims-firstboot-user"
        os.chmod(helper, 0o755)
        with tempfile.TemporaryDirectory() as tmp:
            flag_dir = Path(tmp) / "state"
            flag_dir.mkdir()
            (flag_dir / "firstboot-done").touch()
            env = dict(os.environ, REIMS_STATE_DIR=str(flag_dir))
            res = subprocess.run([str(helper)], capture_output=True, text=True, env=env)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")

    def _remove_test_artifacts(self):
        """Remove debs gerados por testes (não podem vazar para releases)."""
        if self.dist_dir.is_dir():
            for deb in self.dist_dir.glob("*+test.*.deb"):
                deb.unlink(missing_ok=True)

    def test_make_deb_uses_root_owner_group(self):
        """Sem --root-owner-group o uid do builder vaza para o .deb.

        Regressão: um /etc/sudoers.d/90-reims-vm-mode com dono 1001 faz o sudo
        recusar TODA invocação ("is owned by uid 1001, should be 0"), deixando
        o sistema instalado inadministrável.
        """
        src = (self.scripts_dir / "make_deb.py").read_text(encoding="utf-8")
        self.assertIn("--root-owner-group", src)

    def test_built_debs_are_root_owned(self):
        """Todo arquivo empacotado deve ser root:root."""
        res = subprocess.run(
            [str(self.scripts_dir / "build_core_deb.sh")],
            capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 0, f"build_core_deb.sh failed: {res.stderr}")

        core_deb = self.dist_dir / "reims-core_0.1.0_all.deb"
        members = self._extract_deb_members(core_deb)
        with tempfile.TemporaryDirectory() as tmp:
            data_tar = Path(tmp) / "data.tar.gz"
            data_tar.write_bytes(members["data.tar.gz"])
            with tarfile.open(data_tar, "r:gz") as tar:
                offenders = [
                    (m.name, m.uid, m.gid)
                    for m in tar.getmembers()
                    if m.uid != 0 or m.gid != 0
                ]
        self.assertEqual(offenders, [], f"files not owned by root: {offenders[:10]}")

    def test_generate_apt_repo_metadata(self):
        """generate_apt_repo.py deve produzir dists/pool com Packages por arquitetura."""
        import sys

        sys.path.insert(0, str(self.repo_root / "scripts"))
        try:
            from generate_apt_repo import generate_apt_repo
        finally:
            sys.path.pop(0)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "repo"
            if not all(
                (self.dist_dir / n).exists()
                for n in ("reims-core_0.1.0_all.deb", "reims-gui_0.1.0_all.deb", "reims-vgpu_0.1.0_amd64.deb")
            ):
                res = subprocess.run(
                    [str(self.scripts_dir / "build_all.sh"), "--mock"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, f"build_all.sh failed: {res.stderr}")
            generate_apt_repo(self.dist_dir, out_dir)

            # Pool com todos os debs
            pool = out_dir / "pool" / "main"
            for name in ("reims-core_0.1.0_all.deb", "reims-gui_0.1.0_all.deb", "reims-vgpu_0.1.0_amd64.deb"):
                self.assertTrue((pool / name).exists(), f"{name} missing from pool")

            # Packages por arquitetura
            pkg_all = (out_dir / "dists" / "noble" / "main" / "binary-all" / "Packages").read_text()
            self.assertIn("Package: reims-core", pkg_all)
            self.assertIn("Package: reims-gui", pkg_all)
            self.assertNotIn("Package: reims-vgpu", pkg_all)  # vgpu é amd64, vai no índice amd64

            pkg_amd64 = (out_dir / "dists" / "noble" / "main" / "binary-amd64" / "Packages").read_text()
            self.assertIn("Package: reims-vgpu", pkg_amd64)
            self.assertIn("Package: reims-core", pkg_amd64)  # all entra no amd64 também

            # O normalize step do workflow remove reims-vgpu (Release asset) e o
            # published Packages nunca o expõe; reims-web é publicado.
            self.assertIn("Package: reims-web", pkg_all)

            # Release com checksums dos índices
            release = (out_dir / "dists" / "noble" / "Release").read_text()
            self.assertIn("Suite: noble", release)
            self.assertIn("SHA256:", release)
            self.assertIn("main/binary-amd64/Packages", release)

            # Landing page instrui assinatura, não trusted=yes
            index_html = (out_dir / "index.html").read_text()
            self.assertIn("signed-by=/usr/share/keyrings/reims-desktop-archive-keyring.gpg", index_html)
            self.assertNotIn("trusted=yes", index_html)

            # Landing page must not tell users to apt-install reims-vgpu (it
            # is a Release asset) and must document the distinction.
            self.assertIn("reims-vgpu-amd64.deb", index_html)
            self.assertNotIn("apt install reims-core reims-gui reims-vgpu", index_html)
            self.assertIn("reims-firstboot-setup", index_html)


if __name__ == "__main__":
    unittest.main()

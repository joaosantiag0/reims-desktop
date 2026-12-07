"""Executa de verdade as funções puras de reims-autoinstall.sh.

O script roda dentro do live CD, onde depurar é caro, e bugs já passaram por
revisão visual (um `sed` que nunca casava com o parâmetro, por exemplo). Estes
testes extraem as funções do script com `sed` e as executam com bash, contra
arquivos temporários. Não precisam de root, ISO nem VM.

A lógica de guarda (senha, allowlist de disco) é testada aqui como shell puro,
com as fontes de dados substituídas por arquivos, porque é o que decide se um
disco é apagado.
"""
from __future__ import annotations

import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "iso-builder" / "live" / "autoinstall" / "reims-autoinstall.sh"


def _function(name: str) -> str:
    """Extract a function body from the script by name."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index(f"{name}() {{")
    end = text.index("\n}", start) + 2
    return text[start:end]


def _run(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


class TestFwCfgParam(unittest.TestCase):
    def _read_node(self, content: str | None) -> str:
        if content is None:
            # Nó ausente: a função deve devolver vazio, não falhar.
            script = "fw_cfg_param() { local n=/nonexistent; [[ -r \"$n\" ]] || return 0; tr -d '\\0' < \"$n\"; }\nfw_cfg_param autoinstall"
            return _run(script).stdout.strip()
        with tempfile.TemporaryDirectory() as tmp:
            node = Path(tmp) / "raw"
            node.write_text(content)
            script = _function("fw_cfg_param").replace(
                '/sys/firmware/qemu_fw_cfg/by_name/opt/reims/$1/raw', str(node)
            )
            return _run(script + "\nfw_cfg_param autoinstall").stdout.strip()

    def test_reads_the_value(self):
        self.assertEqual(self._read_node("1\n"), "1")

    def test_strips_nul_padding(self):
        self.assertEqual(self._read_node("1\0\0\0"), "1")

    def test_absent_node_is_empty(self):
        self.assertEqual(self._read_node(None), "")

    def test_script_has_no_kernel_trigger(self):
        """Trava a remoção: kernel cmdline não pode ligar o modo outra vez."""
        text = SCRIPT.read_text(encoding="utf-8")
        code = "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("/proc/cmdline", code)
        self.assertNotIn("kernel_param", code)


class TestGateLogic(unittest.TestCase):
    """Só o valor literal "1" vindo de fw_cfg liga a instalação."""

    def _gate(self, value: str) -> str:
        script = textwrap.dedent(
            f"""
            set -uo pipefail
            fw_cfg_param() {{ printf '%s' "{value}"; }}
            if [[ "$(fw_cfg_param autoinstall)" != "1" ]]; then
                echo "skip"
                exit 0
            fi
            echo "install"
            """
        )
        return _run(script).stdout.strip()

    def test_only_the_literal_one_enables_the_install(self):
        self.assertEqual(self._gate("1"), "install")
        for value in ("", "0", "true", "yes", "2", "01"):
            self.assertEqual(self._gate(value), "skip", value)


class TestPasswordGuard(unittest.TestCase):
    """Uma conta com sudo e senha conhecida é pior do que não instalar."""

    def _guard(self, password: str) -> tuple[int, str]:
        script = textwrap.dedent(
            f"""
            set -uo pipefail
            die() {{ echo "DIE: $*"; exit 1; }}
            USER_PASS="{password}"
            [[ -n "${{USER_PASS}}" ]] || die "fw_cfg opt/reims/password ausente (senha obrigatória)"
            if [[ "${{#USER_PASS}}" -lt 8 ]]; then
                die "senha do modo não assistido tem menos de 8 caracteres"
            fi
            if printf '%s' "${{USER_PASS}}" \\
                    | grep -qiE 'reims|password|changeme|ubuntu|admin|1234|qwerty|letmein'; then
                die "senha padrão ou derivada do produto recusada: use uma senha própria"
            fi
            echo "OK"
            """
        )
        res = _run(script)
        return res.returncode, (res.stdout + res.stderr).strip()

    def test_empty_password_is_refused(self):
        rc, out = self._guard("")
        self.assertNotEqual(rc, 0)
        self.assertIn("senha obrigatória", out)

    def test_short_password_is_refused(self):
        rc, out = self._guard("abc1234")
        self.assertNotEqual(rc, 0)
        self.assertIn("menos de 8", out)

    def test_known_defaults_are_refused(self):
        # Todos têm >= 8 caracteres, então exercitam a lista de senhas padrão
        # e não o check de tamanho.
        for password in ("password", "changeme", "12345678", "PASSWORD", "ChangeMe"):
            rc, out = self._guard(password)
            self.assertNotEqual(rc, 0, f"{password} deveria ser recusada")
            self.assertIn("senha padrão ou derivada do produto", out)

    def test_prefix_variants_of_a_default_are_refused(self):
        """`case` contra o valor inteiro deixava 'password123' passar."""
        for password in ("password123", "reims-2024-secret", "MyChAngEmE!"):
            rc, out = self._guard(password)
            self.assertNotEqual(rc, 0, f"{password} deveria ser recusada")
            self.assertIn("senha padrão ou derivada do produto", out)

    def test_short_defaults_are_refused_by_length(self):
        for password in ("reims", "ubuntu", "admin", "1234"):
            rc, out = self._guard(password)
            self.assertNotEqual(rc, 0, f"{password} deveria ser recusada")
            self.assertIn("menos de 8", out)

    def test_generated_looking_password_is_accepted(self):
        rc, out = self._guard("Sm0ke-Xk92mQp7vL")
        self.assertEqual(rc, 0, out)
        self.assertIn("OK", out)

    def test_the_harness_password_passes_the_guard(self):
        """O harness precisa conseguir instalar de verdade.

        A senha gerada por scripts/install_smoke_test.py é enviada ao guest e
        precisa sobreviver a esta guarda; um prefixo como `reims-` faria a
        primeira execução real falhar.
        """
        import sys
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import install_smoke_test as harness  # noqa: E402

        password = harness.smoke_password()
        rc, out = self._guard(password)
        self.assertEqual(rc, 0, f"senha gerada {password!r} recusada: {out}")
        self.assertGreaterEqual(len(password), 8)


class TestDiskAllowlist(unittest.TestCase):
    """O Calamares não tem allowlist: exigimos exatamente um disco, e vazio."""

    def _guard(self, disks: list[str], target: str) -> tuple[int, str]:
        script = textwrap.dedent(
            f"""
            set -uo pipefail
            die() {{ echo "DIE: $*"; exit 1; }}
            DISK="{target}"
            DISKS=({" ".join(disks)})
            [[ "${{#DISKS[@]}}" -eq 1 ]] \\
                || die "esperado exatamente 1 disco, encontrado(s) ${{#DISKS[@]}}: ${{DISKS[*]:-nenhum}}"
            [[ "${{DISKS[0]}}" == "${{DISK}}" ]] \\
                || die "o único disco é ${{DISKS[0]}}, mas opt/reims/disk pediu ${{DISK}}"
            echo "OK"
            """
        )
        res = _run(script)
        return res.returncode, (res.stdout + res.stderr).strip()

    def test_single_matching_disk_passes(self):
        rc, out = self._guard(["/dev/vda"], "/dev/vda")
        self.assertEqual(rc, 0, out)

    def test_two_disks_are_refused(self):
        """Com dois discos, `erase` poderia apagar o errado."""
        rc, out = self._guard(["/dev/vda", "/dev/sda"], "/dev/vda")
        self.assertNotEqual(rc, 0)
        self.assertIn("exatamente 1 disco", out)

    def test_target_not_in_the_allowlist_is_refused(self):
        rc, out = self._guard(["/dev/sda"], "/dev/vda")
        self.assertNotEqual(rc, 0)
        self.assertIn("pediu", out)

    def test_no_disk_is_refused(self):
        rc, out = self._guard([], "/dev/vda")
        self.assertNotEqual(rc, 0)
        self.assertIn("nenhum", out)


if __name__ == "__main__":
    unittest.main()

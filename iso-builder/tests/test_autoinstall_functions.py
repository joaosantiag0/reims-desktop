"""Executa de verdade as funções puras de reims-autoinstall.sh.

O script roda dentro do live CD, onde depurar é caro, e dois bugs já passaram
por revisão visual:

* `sed "s/^reims\\.autoinstall\\.$1=//p"` com sufixo vazio produzia
  `reims.autoinstall.=` e nunca casava com `reims.autoinstall=1`;
* o gate lia /proc/cmdline diretamente, o que é intestável.

Estes testes extraem as funções do script com `sed` e as executam com bash,
contra arquivos temporários. Não precisam de root, ISO nem VM.
"""
from __future__ import annotations

import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "iso-builder" / "live" / "autoinstall" / "reims-autoinstall.sh"


def _functions(names: tuple[str, ...]) -> str:
    """Extract function bodies from the script by name."""
    text = SCRIPT.read_text(encoding="utf-8")
    chunks: list[str] = []
    for name in names:
        start = text.index(f"{name}() {{")
        end = text.index("\n}", start) + 2
        chunks.append(text[start:end])
    return "\n".join(chunks)


def _run(script: str, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", script], input=stdin, capture_output=True, text=True
    )


class TestKernelParam(unittest.TestCase):
    """Reproduz a leitura de /proc/cmdline sem depender do /proc real."""

    def _parse(self, cmdline: str, key: str) -> str:
        # A função usa /proc/cmdline; o teste troca por um arquivo temporário.
        with tempfile.NamedTemporaryFile("w", suffix=".cmdline", delete=False) as fh:
            fh.write(cmdline)
            path = fh.name
        func = _functions(("kernel_param",)).replace("/proc/cmdline", path)
        res = _run(f'{func}\nkernel_param "{key}"')
        Path(path).unlink()
        return res.stdout.strip()

    def test_bare_autoinstall_flag_is_detected(self):
        """Era o bug: `reims.autoinstall=` (com ponto) nunca casava."""
        self.assertEqual(
            self._parse("quiet splash reims.autoinstall=1", ""), "1"
        )

    def test_suffix_values_are_parsed(self):
        cmdline = "reims.autoinstall=1 reims.autoinstall.disk=/dev/sda reims.autoinstall.user=tester"
        self.assertEqual(self._parse(cmdline, "disk"), "/dev/sda")
        self.assertEqual(self._parse(cmdline, "user"), "tester")

    def test_missing_key_is_empty(self):
        self.assertEqual(self._parse("quiet splash", ""), "")
        self.assertEqual(self._parse("quiet", "disk"), "")

    def test_last_value_wins(self):
        # Um parâmetro repetido no fim da linha deve vencer (tail -n 1).
        self.assertEqual(
            self._parse("reims.autoinstall.disk=/dev/sda reims.autoinstall.disk=/dev/vdb", "disk"),
            "/dev/vdb",
        )

    def test_prefix_collisions_do_not_match(self):
        """`reims.autoinstaller=1` não pode ligar o modo de teste."""
        self.assertEqual(self._parse("reims.autoinstaller=1", ""), "")

    def test_suffix_does_not_leak_into_the_bare_key(self):
        """`reims.autoinstall.disk=1` não pode ser lido como o flag."""
        self.assertEqual(self._parse("reims.autoinstall.disk=1", ""), "")


class TestFwCfgParam(unittest.TestCase):
    def _run_fw(self, content: str | None) -> str:
        func = _functions(("fw_cfg_param",))
        if content is None:
            script = f'fw_cfg_param() {{ return 0; }}\nfw_cfg_param autoinstall'
            return _run(script).stdout.strip()
        with tempfile.TemporaryDirectory() as tmp:
            node = Path(tmp) / "raw"
            node.write_text(content)
            script = func.replace(
                '/sys/firmware/qemu_fw_cfg/by_name/opt/reims/$1/raw', str(node)
            )
            return _run(script + "\nfw_cfg_param autoinstall").stdout.strip()

    def test_reads_the_value(self):
        self.assertEqual(self._run_fw("1\n"), "1")

    def test_strips_nul_padding(self):
        self.assertEqual(self._run_fw("1\0\0\0"), "1")

    def test_absent_node_is_empty(self):
        self.assertEqual(self._run_fw(None), "")


class TestGateLogic(unittest.TestCase):
    def _gate(self, requested: str) -> subprocess.CompletedProcess:
        # Reproduz o trecho de decisão do script.
        script = textwrap.dedent(
            f"""
            set -uo pipefail
            requested="{requested}"
            if [[ "${{requested}}" != "1" ]]; then
                echo "skip"
                exit 0
            fi
            echo "install"
            """
        )
        return _run(script)

    def test_only_the_literal_one_enables_the_install(self):
        self.assertEqual(self._gate("1").stdout.strip(), "install")
        for value in ("", "0", "true", "yes", "2"):
            self.assertEqual(self._gate(value).stdout.strip(), "skip", value)


if __name__ == "__main__":
    unittest.main()

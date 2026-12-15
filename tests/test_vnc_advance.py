"""Tests for the in-guest VNC advancer (``reims-vnc-advance``).

Calamares 3.3.5 has no ``autoProceed``, so the unattended install needs a few
"Next" presses. They used to come from the CI host over a slirp port-forward,
which silently depended on guest networking; the advancer presses them from
inside the guest over loopback instead. These tests drive it against a real
loopback socket, so a protocol or encoding mistake fails here rather than after
a 30-minute ISO rebuild.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import socket
import struct
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
AI_DIR = REPO_ROOT / "iso-builder" / "live" / "autoinstall"


def _read(name: str) -> str:
    return (AI_DIR / name).read_text(encoding="utf-8")


def _function(text: str, name: str) -> str:
    """Top-level shell function, from ``name() {`` to the closing ``}``."""
    captured: list[str] = []
    for line in text.splitlines():
        if not captured and not line.startswith(f"{name}()"):
            continue
        captured.append(line)
        if line == "}":
            break
    return "\n".join(captured)
SCRIPT = REPO_ROOT / "iso-builder" / "live" / "autoinstall" / "reims-vnc-advance"


def _load():
    # The file has no .py suffix (it is installed as an executable), so the
    # loader has to be given explicitly.
    loader = importlib.machinery.SourceFileLoader("reims_vnc_advance", str(SCRIPT))
    spec = importlib.util.spec_from_loader("reims_vnc_advance", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


advance = _load()


class FakeVncServer:
    """Just enough RFB 3.8 to accept one client and record its key events.

    Mirrors the handshake the Qt VNC platform plugin performs: version, one
    security type (None), ClientInit, ServerInit, then whatever the client
    sends.
    """

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.keys: list[int] = []       # key-down keysyms, in order
        self.events: list[tuple[int, int]] = []  # (pressed, keysym)
        self.error: BaseException | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> "FakeVncServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.sock.close()
        self._thread.join(timeout=5)

    def _serve(self) -> None:
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(10)
            try:
                conn.sendall(b"RFB 003.008\n")
                _recv(conn, 12)
                conn.sendall(b"\x01\x01")  # one security type: None
                _recv(conn, 1)
                conn.sendall(struct.pack(">I", 0))  # SecurityResult: OK
                _recv(conn, 1)  # ClientInit
                conn.sendall(struct.pack(">HH", 800, 600))
                conn.sendall(b"\x20" * 16)  # PIXEL_FORMAT
                name = b"fake"
                conn.sendall(struct.pack(">I", len(name)) + name)
                while True:
                    msg_type = _recv(conn, 1)[0]
                    if msg_type == 4:  # KeyEvent
                        payload = _recv(conn, 7)
                        pressed = payload[0]
                        keysym = struct.unpack(">I", payload[3:])[0]
                        self.events.append((pressed, keysym))
                        if pressed == 1:
                            self.keys.append(keysym)
                    elif msg_type == 5:  # PointerEvent
                        _recv(conn, 5)
                    elif msg_type == 2:  # SetEncodings
                        count = struct.unpack(">H", _recv(conn, 3)[1:])[0]
                        _recv(conn, count * 4)
                    else:
                        return
            except (OSError, ValueError, struct.error) as exc:
                # O cliente fecha a conexão ao terminar (ou o servidor fecha ao
                # ler algo inesperado): só guarda para o teste poder checar.
                self.error = exc


def _recv(conn: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise OSError("conexão encerrada")
        buf += chunk
    return buf


class TestAdvancerProtocol(unittest.TestCase):

    def test_presses_the_next_button_through_its_mnemonic(self):
        """Alt+N, não Return: o botão não é default numa janela QWidget.

        Os botões de navegação do Calamares vivem num QWidget comum, então
        nenhum deles recebe Return (só um QPushButton autoDefault receberia).
        O mnemônico "&Next" dispara independente do foco — é o que avança a
        página de verdade.
        """
        with FakeVncServer() as server:
            rc = advance.main([
                "--port", str(server.port),
                "--presses", "1",
                "--interval", "0.05",
                "--connect-timeout", "5",
            ])
            deadline = time.monotonic() + 5
            while len(server.keys) < 4 and time.monotonic() < deadline:
                time.sleep(0.02)
        self.assertEqual(rc, 0)
        # Alt pressionado com N (o mnemônico "&Next"), e os dois liberados.
        self.assertEqual(server.keys[:2], [advance.XK_ALT_L, advance.XK_N])
        self.assertEqual(
            server.events[:4],
            [
                (1, advance.XK_ALT_L),
                (1, advance.XK_N),
                (0, advance.XK_N),
                (0, advance.XK_ALT_L),
            ],
        )

    def test_returns_are_still_available_for_pages_that_need_them(self):
        self.assertEqual(advance.XK_RETURN, 0xFF0D)

    def test_next_is_never_sent_as_a_plain_letter(self):
        """N sem Alt não pode disparar um atalho da página."""
        with FakeVncServer() as server:
            rc = advance.main([
                "--port", str(server.port),
                "--presses", "1",
                "--interval", "0.05",
                "--connect-timeout", "5",
            ])
            deadline = time.monotonic() + 5
            while len(server.keys) < 4 and time.monotonic() < deadline:
                time.sleep(0.02)
        self.assertEqual(rc, 0)
        self.assertEqual(server.keys[0], advance.XK_ALT_L)

    def test_missing_server_reports_a_distinct_exit_code(self):
        # Uma porta fechada não pode ser confundida com "terminou normalmente".
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

        rc = advance.main([
            "--port", str(port),
            "--connect-timeout", "0.3",
        ])
        self.assertEqual(rc, advance.EXIT_NO_SERVER)

    def test_a_closing_server_is_not_an_error(self):
        """Quando o Calamares termina, a conexão cai: isso é sucesso."""
        with FakeVncServer() as server:
            # O servidor fecha a conexão assim que lê as mensagens que não
            # entende; uma press só já exercita o caminho de desconexão.
            rc = advance.main([
                "--port", str(server.port),
                "--presses", "1",
                "--interval", "0.01",
                "--connect-timeout", "5",
            ])
        self.assertEqual(rc, 0)


class TestGuestLogsAreStreamed(unittest.TestCase):
    """A instalação precisa falar no serial *enquanto* roda.

    Nas duas rodadas que estouraram o timeout, o serial parava em "iniciando
    Calamares" e só era lido quando o processo terminava — uma instalação que
    nunca termina não produzia nenhuma linha de diagnóstico.
    """

    @classmethod
    def setUpClass(cls):
        cls.script = _read("reims-autoinstall.sh")
        cls.block = _function(cls.script, "mirror_calamares_log")

    def test_a_mirror_function_exists_and_is_started_in_the_background(self):
        self.assertIn("mirror_calamares_log", self.script)
        self.assertIn("mirror_calamares_log &", self.script)

    def test_it_reads_only_new_bytes(self):
        # `tail -c +N` a partir do offset: o mesmo trecho não é reemitido.
        self.assertIn("tail -c +", self.block)
        self.assertIn("offset", self.block)

    def test_it_polls_instead_of_waiting_for_the_process_to_exit(self):
        self.assertIn("while sleep", self.block)

    def test_it_is_stopped_with_the_installer(self):
        tail = self.script.split("wait \"${CALAMARES_PID}\"", 1)[1]
        self.assertIn("MIRROR_PID", tail.split("A raiz instalada", 1)[0])


class TestAdvancerIsShipped(unittest.TestCase):
    """O avançador precisa entrar na ISO, senão o Calamares nunca avança."""

    def test_both_iso_scripts_install_it(self):
        for name in ("remaster_iso.sh", "slim_iso.sh"):
            text = (REPO_ROOT / "iso-builder" / "scripts" / name).read_text(
                encoding="utf-8"
            )
            self.assertIn("reims-vnc-advance", text, f"{name} não instala o avançador")

    def test_the_autoinstall_script_uses_it(self):
        text = (REPO_ROOT / "iso-builder" / "live" / "autoinstall"
                / "reims-autoinstall.sh").read_text(encoding="utf-8")
        self.assertIn("/usr/local/sbin/reims-vnc-advance", text)
        # Sem rede: o avançador fala com o loopback do próprio guest. A checagem
        # ignora comentários, que citam o hostfwd justamente para explicar por
        # que ele saiu.
        code = "\n".join(
            ln for ln in text.splitlines() if not ln.lstrip().startswith("#")
        )
        self.assertNotIn("hostfwd", code)
        self.assertNotIn("10.0.2.15", code)

    def test_the_script_is_executable_python(self):
        self.assertTrue(SCRIPT.is_file())
        self.assertTrue(SCRIPT.read_text(encoding="utf-8").startswith("#!/usr/bin/env python3"))


if __name__ == "__main__":
    unittest.main()

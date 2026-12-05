"""Single-instance guard for Reims Desktop Control.

Clicking the desktop icon (or `/usr/bin/reims-desktop` from a terminal) twice
used to open a second Control window with its own polling timers and its own
view of the VMs. This module keeps exactly one instance:

* the first process takes a lock file in the per-user runtime directory;
* a later one fails to take it, activates the existing window and exits.

The window activation is best-effort (wmctrl/xdotool): when neither is
available the second process still exits quietly instead of opening a duplicate.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

APP_NAME = "Reims Desktop"


def _lock_path() -> Path:
    """Per-user lock location: the runtime dir, never a world-writable path."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.isdir(runtime) and os.access(runtime, os.W_OK):
        return Path(runtime) / "reims-desktop.lock"
    # Fall back to the user's cache dir when there is no runtime dir (SSH, etc).
    cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    base = Path(cache) / "reims-desktop"
    base.mkdir(parents=True, exist_ok=True)
    return base / "instance.lock"


def activate_existing_window(app_name: str = APP_NAME) -> bool:
    """Bring an already-running Control window to the front (best-effort).

    Uses wmctrl when present; otherwise searches the window with xdotool and
    activates it. Activating window-by-window matters: `xdotool search --name X
    windowactivate` fails on the stale/auxiliary windows a Qt app can leave
    behind, while the real window still activates.
    """
    if shutil.which("wmctrl"):
        try:
            res = subprocess.run(
                ["wmctrl", "-a", app_name], capture_output=True, text=True, timeout=5
            )
            if res.returncode == 0:
                return True
        except Exception as e:  # noqa: BLE001 - activation is only a nicety
            logger.debug("Falha ao ativar via wmctrl: %s", e)

    xdotool = shutil.which("xdotool")
    if not xdotool:
        return False

    try:
        found = subprocess.run(
            [xdotool, "search", "--name", app_name],
            capture_output=True, text=True, timeout=5,
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("Falha ao procurar a janela via xdotool: %s", e)
        return False

    activated = False
    for wid in (found.stdout or "").split():
        try:
            res = subprocess.run(
                [xdotool, "windowactivate", wid],
                capture_output=True, text=True, timeout=5,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("Falha ao ativar a janela %s: %s", wid, e)
            continue
        # xdotool pode reclamar de janelas auxiliares (rc != 0) e ainda assim
        # ativar a principal; só consideramos sucesso quando não houve erro.
        if res.returncode == 0:
            activated = True
    return activated


class SingleInstance:
    """Holds the lock for the lifetime of the process.

    The lock is released by :meth:`release`, or automatically when the process
    exits (the OS closes the descriptor), so a crash does not wedge the app.
    """

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path is not None else _lock_path()
        self._fh = None

    def acquire(self) -> bool:
        """Try to become the only instance. Returns True when we own the lock."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fh = open(self.path, "a+", encoding="utf-8")
        except OSError as e:
            # If we cannot even create the lock file, do not block the user.
            logger.warning("Não foi possível abrir o lock %s: %s", self.path, e)
            return True

        # Try an exclusive advisory lock. On Linux this is flock(2); Python's
        # fcntl module is not available on every platform we run tests on, so
        # fall back to the "write PID, compare" strategy there.
        try:
            import fcntl
        except ImportError:
            fcntl = None  # type: ignore[assignment]

        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fh.close()
                return False
        else:
            if not self._acquire_by_pid_file(fh):
                fh.close()
                return False

        try:
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()))
            fh.flush()
        except OSError:
            pass
        self._fh = fh
        return True

    @staticmethod
    def _acquire_by_pid_file(fh) -> bool:
        """Portable fallback: a live PID in the file means another instance."""
        try:
            content = fh.read().strip()
        except OSError:
            content = ""
        if content.isdigit():
            pid = int(content)
            if pid != os.getpid():
                try:
                    os.kill(pid, 0)
                except OSError:
                    pass  # stale PID: the previous instance is gone
                else:
                    return False
        return True

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            self._fh.seek(0)
            self._fh.truncate()
            self._fh.close()
        except OSError:
            pass
        finally:
            self._fh = None

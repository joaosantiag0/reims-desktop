"""Power and display settings (screensaver & lid-close behavior) for Reims Desktop."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

from reims_gui.core import prefs

logger = logging.getLogger(__name__)

KEY_SCREENSAVER_ENABLED = "power_screensaver_enabled"
KEY_SCREENSAVER_TIMEOUT_MIN = "power_screensaver_timeout_minutes"
KEY_SHUTDOWN_ON_LID_CLOSE = "power_shutdown_on_lid_close"

MIN_TIMEOUT_MINUTES = 1
MAX_TIMEOUT_MINUTES = 120
DEFAULT_TIMEOUT_MINUTES = 5

LOGIND_DROPIN_PATH = Path("/etc/systemd/logind.conf.d/99-reims-lid.conf")

# Per-user xscreensaver configuration (xscreensaver ignores `xset s off`
# while its daemon is running, so it must be configured through this file).
XSCREENSAVER_CONF = Path.home() / ".xscreensaver"

# Action codes from liblxqt's LXQt::Power::Action enum:
# 0=Logout 1=Hibernate 2=Reboot 3=Shutdown 4=Suspend 5=MonitorOff 6=LeaveDialog.
# -1 means "do nothing" and keeps the lid watcher's logind inhibitor active,
# so the default logind lid action (suspend/shutdown) never fires.
LXQT_ACTION_NONE = -1
LXQT_ACTION_SHUTDOWN = 3


@dataclass
class PowerSettings:
    """User-configurable power and display settings."""

    screensaver_enabled: bool = True
    screensaver_timeout_minutes: int = DEFAULT_TIMEOUT_MINUTES
    shutdown_on_lid_close: bool = False


def _clamp_timeout(minutes: int) -> int:
    try:
        val = int(minutes)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_MINUTES
    return max(MIN_TIMEOUT_MINUTES, min(MAX_TIMEOUT_MINUTES, val))


def load_power_settings() -> PowerSettings:
    """Load power settings from persistent prefs, falling back to defaults."""
    data = prefs.load_prefs()
    enabled = bool(data.get(KEY_SCREENSAVER_ENABLED, True))
    timeout = _clamp_timeout(data.get(KEY_SCREENSAVER_TIMEOUT_MIN, DEFAULT_TIMEOUT_MINUTES))
    lid_shutdown = bool(data.get(KEY_SHUTDOWN_ON_LID_CLOSE, False))
    return PowerSettings(
        screensaver_enabled=enabled,
        screensaver_timeout_minutes=timeout,
        shutdown_on_lid_close=lid_shutdown,
    )


def save_power_settings(settings: PowerSettings) -> bool:
    """Persist power settings to prefs.json."""
    prefs_map = prefs.load_prefs()
    prefs_map[KEY_SCREENSAVER_ENABLED] = bool(settings.screensaver_enabled)
    prefs_map[KEY_SCREENSAVER_TIMEOUT_MIN] = _clamp_timeout(settings.screensaver_timeout_minutes)
    prefs_map[KEY_SHUTDOWN_ON_LID_CLOSE] = bool(settings.shutdown_on_lid_close)
    return prefs.save_prefs(prefs_map)


def _lxqt_power_conf() -> Path:
    """Path of the LXQt power management daemon configuration (QSettings INI)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "lxqt" / "lxqt-powermanagement.conf"


def _update_ini_keys(path: Path, updates: Dict[str, str]) -> bool:
    """Set keys inside the [General] section of an INI file, preserving everything else."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        if path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()

        pending = dict(updates)
        out: list[str] = []
        in_general = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("["):
                # Flush pending keys at the end of the [General] section.
                if in_general and pending:
                    for key in list(pending):
                        out.append(f"{key}={pending.pop(key)}")
                in_general = stripped.lower() == "[general]"
                out.append(line)
                continue
            if in_general and pending and "=" in stripped:
                key = stripped.split("=", 1)[0].strip()
                if key in pending:
                    out.append(f"{key}={pending.pop(key)}")
                    continue
            out.append(line)
        if in_general and pending:
            for key in list(pending):
                out.append(f"{key}={pending.pop(key)}")
        if pending:
            # No [General] section yet: create it at the end.
            out.extend(["[General]"] + [f"{key}={pending[key]}" for key in pending])
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        return True
    except Exception as e:
        logger.warning(f"Could not update INI file {path}: {e}")
        return False


def _update_colon_keys(path: Path, updates: Dict[str, str]) -> bool:
    """Set `key: value` entries in an xscreensaver-style config file, preserving the rest."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []
        if path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()
        else:
            lines = ["# Managed by Reims Desktop"]

        pending = dict(updates)
        out: list[str] = []
        for line in lines:
            stripped = line.strip()
            if not stripped.startswith("#") and ":" in stripped and pending:
                key = stripped.split(":", 1)[0].strip()
                if key in pending:
                    out.append(f"{key}: {pending.pop(key)}")
                    continue
            out.append(line)
        for key in pending:
            out.append(f"{key}: {pending[key]}")
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        return True
    except Exception as e:
        logger.warning(f"Could not update config file {path}: {e}")
        return False


def _apply_lxqt_powermanagement(settings: PowerSettings) -> str:
    """Configure the lxqt-powermanagement daemon via its config file.

    The daemon watches this file and re-applies settings live, and reads it
    again at every session start, so changes persist across reboots. The lid
    watcher also holds a logind `handle-lid-switch` inhibitor, so its action
    must be set to NONE (or SHUTDOWN) here or the logind drop-in is bypassed.
    The idleness watcher is disabled because blanking/DPMS is owned by
    xscreensaver/xset instead.
    """
    lid_action = LXQT_ACTION_SHUTDOWN if settings.shutdown_on_lid_close else LXQT_ACTION_NONE
    updates = {
        # Mark the run-check as done so the daemon's first-run wizard never
        # overrides our keys with its own defaults.
        "runCheckLevel": "1",
        "enableLidWatcher": "true",
        "lidClosedAction": str(lid_action),
        "lidClosedAcAction": str(lid_action),
        "enableIdlenessWatcher": "false",
        "idlenessACAction": str(LXQT_ACTION_NONE),
        "idlenessBatteryAction": str(LXQT_ACTION_NONE),
    }
    if not _update_ini_keys(_lxqt_power_conf(), updates):
        return "could not update LXQt power management configuration"
    return ""


def _apply_xscreensaver(settings: PowerSettings) -> str:
    """Configure the xscreensaver daemon via ~/.xscreensaver and restart it."""
    if settings.screensaver_enabled:
        timeout = f"0:{_clamp_timeout(settings.screensaver_timeout_minutes):02d}:00"
        updates = {
            "mode": "one",
            "timeout": timeout,
            "lock": "False",
            "lockVerb": "False",
            "dpmsEnabled": "True",
            "dpmsStandby": timeout,
            "dpmsSuspend": timeout,
            "dpmsOff": timeout,
        }
    else:
        updates = {
            "mode": "off",
            "timeout": "0:00:00",
            "lock": "False",
            "lockVerb": "False",
            "dpmsEnabled": "False",
            "dpmsStandby": "0:00:00",
            "dpmsSuspend": "0:00:00",
            "dpmsOff": "0:00:00",
        }

    if not _update_colon_keys(XSCREENSAVER_CONF, updates):
        return "could not update xscreensaver configuration"

    # Make a running xscreensaver daemon reload its configuration file.
    if shutil.which("xscreensaver-command"):
        try:
            subprocess.run(
                ["xscreensaver-command", "-restart"],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except Exception as e:
            logger.warning(f"Failed to reload xscreensaver: {e}")
    return ""


def _apply_xset(settings: PowerSettings) -> None:
    """Apply screensaver and DPMS settings via xset when available."""
    if not shutil.which("xset"):
        logger.debug("xset not found; skipping X11 screensaver configuration")
        return

    if settings.screensaver_enabled:
        seconds = _clamp_timeout(settings.screensaver_timeout_minutes) * 60
        cmds = [
            ["xset", "s", "on"],
            ["xset", "s", str(seconds), str(seconds)],
            ["xset", "+dpms"],
            ["xset", "dpms", str(seconds), str(seconds), str(seconds)],
        ]
    else:
        cmds = [
            ["xset", "s", "off"],
            ["xset", "-dpms"],
        ]

    for cmd in cmds:
        try:
            subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=5)
        except Exception as e:
            logger.warning(f"Failed to run {' '.join(cmd)}: {e}")


def _apply_lid_switch(
    shutdown_on_lid_close: bool,
    dropin_path: Path = LOGIND_DROPIN_PATH,
) -> Tuple[bool, str]:
    """Configure systemd-logind lid switch behavior."""
    content = (
        "[Login]\n"
        "HandleLidSwitch=poweroff\n"
        "HandleLidSwitchExternalPower=poweroff\n"
        "HandleLidSwitchDocked=ignore\n"
    )
    try:
        if os.geteuid() == 0:
            if shutdown_on_lid_close:
                dropin_path.parent.mkdir(parents=True, exist_ok=True)
                dropin_path.write_text(content, encoding="utf-8")
            elif dropin_path.exists():
                dropin_path.unlink()
            if shutil.which("systemctl"):
                subprocess.run(
                    ["systemctl", "kill", "-s", "HUP", "systemd-logind"],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
            return True, ""

        # Non-root: use pkexec if available
        if not shutil.which("pkexec"):
            return False, "pkexec not available to update systemd-logind configuration"

        if shutdown_on_lid_close:
            script = (
                f"mkdir -p {dropin_path.parent} && "
                f"printf %s { _shell_quote(content) } > {dropin_path} && "
                "systemctl kill -s HUP systemd-logind"
            )
        else:
            script = (
                f"rm -f {dropin_path} && "
                "systemctl kill -s HUP systemd-logind"
            )
        res = subprocess.run(
            ["pkexec", "sh", "-c", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "pkexec failed").strip()
            return False, err
        return True, ""
    except Exception as e:
        logger.warning(f"Failed to configure lid switch: {e}")
        return False, str(e)


def _shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def reapply_session_settings(mock: bool = False) -> None:
    """Re-apply session-scoped power/display settings (best-effort, silent).

    The LXQt and xscreensaver config files persist on disk, but the X server
    resets its screensaver/DPMS timeouts to defaults at every session start,
    so blanking would come back after ~10 idle minutes on a fresh login. The
    GUI is autostarted with the session, so it re-applies the X-session part
    right after login. The systemd-logind drop-in lives in /etc and persists,
    so it is not touched here.
    """
    if mock:
        return
    try:
        settings = load_power_settings()
        _apply_lxqt_powermanagement(settings)
        _apply_xscreensaver(settings)
        _apply_xset(settings)
    except Exception as e:
        logger.warning(f"Could not re-apply session power settings: {e}")


def apply_power_settings(
    settings: PowerSettings,
    mock: bool = False,
) -> Tuple[bool, str]:
    """Save and apply power settings. In mock mode, only persists to prefs.

    Applies, in order: the lxqt-powermanagement daemon config (lid action and
    idleness), the xscreensaver config (+ daemon reload), xset for the current
    X session, and the systemd-logind lid drop-in. Returns the first errors
    found so the GUI can warn the user instead of reporting silent success.
    """
    if not save_power_settings(settings):
        return False, "Failed to save power settings"

    if mock:
        return True, ""

    errors: list[str] = []

    err = _apply_lxqt_powermanagement(settings)
    if err:
        errors.append(err)

    err = _apply_xscreensaver(settings)
    if err:
        errors.append(err)

    _apply_xset(settings)

    lid_ok, lid_err = _apply_lid_switch(settings.shutdown_on_lid_close)
    if not lid_ok and lid_err:
        errors.append(lid_err)

    if errors:
        return False, "; ".join(errors)
    return True, ""

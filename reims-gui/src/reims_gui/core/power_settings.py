"""Power and display settings (screensaver & lid-close behavior) for Reims Desktop."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

from reims_gui.core import prefs

logger = logging.getLogger(__name__)

KEY_SCREENSAVER_ENABLED = "power_screensaver_enabled"
KEY_SCREENSAVER_TIMEOUT_MIN = "power_screensaver_timeout_minutes"
KEY_SHUTDOWN_ON_LID_CLOSE = "power_shutdown_on_lid_close"

MIN_TIMEOUT_MINUTES = 1
MAX_TIMEOUT_MINUTES = 120
DEFAULT_TIMEOUT_MINUTES = 5

LOGIND_DROPIN_PATH = Path("/etc/systemd/logind.conf.d/99-reims-lid.conf")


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


def apply_power_settings(
    settings: PowerSettings,
    mock: bool = False,
) -> Tuple[bool, str]:
    """Save and apply power settings. In mock mode, only persists to prefs."""
    if not save_power_settings(settings):
        return False, "Failed to save power settings"

    if mock:
        return True, ""

    _apply_xset(settings)
    return _apply_lid_switch(settings.shutdown_on_lid_close)

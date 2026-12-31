"""Persistent user preferences for Reims Desktop Control.

Small JSON file under the user's XDG config directory that remembers things
across sessions, such as the last VM that was started and whether the user
wants it reopened automatically at boot.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Policy for opening the last VM at startup:
#   "always" -> start it automatically, without asking
#   "never"  -> do nothing (the default)
#   "ask"    -> legacy: used to show a prompt each boot. The dialog was removed,
#               so it is read as "never" (existing prefs keep validating).
POLICY_ASK = "ask"
POLICY_ALWAYS = "always"
POLICY_NEVER = "never"
VALID_POLICIES = frozenset({POLICY_ASK, POLICY_ALWAYS, POLICY_NEVER})
KEY_LAST_VM = "last_vm"
KEY_LAST_VM_POLICY = "last_vm_policy"
KEY_LANGUAGE = "language"


def config_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "reims-desktop"


def config_file() -> Path:
    return config_dir() / "prefs.json"


def load_prefs() -> Dict[str, Any]:
    """Load preferences from disk, returning {} on any error."""
    path = config_file()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            logger.warning(f"Prefs file is not an object: {path}")
            return {}
        # Sanitize the policy value so unknown strings never reach callers.
        policy = data.get(KEY_LAST_VM_POLICY)
        if policy is not None and policy not in VALID_POLICIES:
            logger.warning(f"Ignoring invalid last_vm_policy: {policy!r}")
            data[KEY_LAST_VM_POLICY] = POLICY_ASK
        return data
    except FileNotFoundError:
        return {}
    except Exception as e:
        logger.warning(f"Could not read prefs file {path}: {e}")
        return {}


def save_prefs(prefs_map: Dict[str, Any]) -> bool:
    """Persist preferences to disk. Returns True on success."""
    path = config_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(prefs_map, f, indent=2, ensure_ascii=False, sort_keys=True)
            f.write("\n")
        return True
    except Exception as e:
        logger.warning(f"Could not write prefs file {path}: {e}")
        return False


def _update(key: str, value: Any) -> None:
    prefs_map = load_prefs()
    prefs_map[key] = value
    save_prefs(prefs_map)


def set_last_vm(name: str) -> None:
    """Record the VM most recently started (best-effort, never raises)."""
    try:
        _update(KEY_LAST_VM, str(name))
    except Exception as e:  # pragma: no cover - defensive
        logger.debug(f"Could not record last VM: {e}")


def get_last_vm() -> Optional[str]:
    return load_prefs().get(KEY_LAST_VM)


def set_last_vm_policy(policy: str) -> None:
    if policy not in VALID_POLICIES:
        logger.warning(f"Refusing to store invalid last_vm_policy: {policy!r}")
        return
    _update(KEY_LAST_VM_POLICY, policy)


def get_last_vm_policy() -> str:
    """Policy for opening the last VM at startup.

    Defaults to ``never``: opening Control must not start a VM (nor ask) on its
    own. A stored legacy ``ask`` also resolves to ``never``, since that dialog
    no longer exists.
    """
    policy = load_prefs().get(KEY_LAST_VM_POLICY, POLICY_NEVER)
    return POLICY_NEVER if policy == POLICY_ASK else policy


def get_language() -> Optional[str]:
    """Language explicitly chosen by the user, if any.

    When this returns ``None`` the caller should follow the operating system
    language instead.
    """
    value = load_prefs().get(KEY_LANGUAGE)
    return value if isinstance(value, str) and value else None


def set_language(lang_code: str) -> None:
    """Remember the language the user picked in the settings dialog."""
    if not lang_code:
        return
    _update(KEY_LANGUAGE, str(lang_code))


def clear_language() -> None:
    """Drop the stored override so the app follows the OS language again."""
    prefs_map = load_prefs()
    if KEY_LANGUAGE in prefs_map:
        prefs_map.pop(KEY_LANGUAGE, None)
        save_prefs(prefs_map)


# Services that are NEVER stopped by VM Mode (always kept alive).
PROTECTED_VM_SERVICES: tuple[str, ...] = (
    "ssh.service",
    "NetworkManager.service",
)

# Services that VM Mode stops by default to free CPU/RAM, unless the user
# selects them to stay alive in keep-services.conf.
VM_STOPPABLE_SERVICES: tuple[str, ...] = (
    "qwen-satellite.service",
    "comfyui.service",
    "snapd",
    "snapd.socket",
    "bluetooth.service",
    "ModemManager.service",
    "avahi-daemon.service",
    "cups.service",
    "cups-browsed.service",
    "udisks2.service",
    "upower.service",
    "accounts-daemon.service",
    "packagekit.service",
    "power-profiles-daemon.service",
    "thermald.service",
    "networkd-dispatcher.service",
    "kerneloops.service",
    "unattended-upgrades.service",
    "fwupd.service",
    "switcheroo-control.service",
    "bolt.service",
    "rsyslog.service",
    "apt-daily.timer",
    "apt-daily-upgrade.timer",
    "motd-news.timer",
    "man-db.timer",
    "e2scrub_all.timer",
    "fstrim.timer",
)


def keep_services_file() -> Path:
    return config_dir() / "keep-services.conf"


def get_keep_services() -> list[str]:
    """Return the list of systemd units the user chose NOT to stop during VM Mode."""
    path = keep_services_file()
    try:
        with open(path, "r", encoding="utf-8") as f:
            units: list[str] = []
            for raw in f:
                line = raw.split("#", 1)[0].strip()
                if line and line not in units:
                    units.append(line)
            return units
    except FileNotFoundError:
        return []
    except Exception as e:
        logger.warning(f"Could not read keep-services file {path}: {e}")
        return []


def set_keep_services(services: list[str]) -> bool:
    """Persist the list of systemd units that must NOT be stopped during VM Mode."""
    path = keep_services_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        cleaned = []
        for s in services:
            unit = str(s).strip()
            if unit and unit not in cleaned:
                cleaned.append(unit)
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Services kept alive during Reims VM Mode (one unit per line)\n")
            for unit in cleaned:
                f.write(f"{unit}\n")
        return True
    except Exception as e:
        logger.warning(f"Could not write keep-services file {path}: {e}")
        return False

"""Shared Web Console security (auth + TOTP 2FA) and systemd service control.

Qt-free core module used by both Reims Desktop Control (`reims_gui`) and
Reims Web (`reims_web`) so password hashing, TOTP verification, and service
enable/disable stay consistent across both interfaces.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import shutil
import struct
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import quote

from reims_gui.core import prefs

logger = logging.getLogger(__name__)

SYSTEM_WEB_CONFIG_PATH = Path("/etc/reims/web-auth.json")
SYSTEM_WEB_PASSWORD_PATH = Path("/etc/reims/web-password")
WEB_SERVICE_UNIT = "reims-web.service"
ENV_WEB_CONFIG_FILE = "REIMS_WEB_CONFIG_FILE"

PBKDF2_PREFIX = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 120_000
TOTP_STEP_SECONDS = 30
TOTP_DIGITS = 6
KEY_MOCK_WEB_ENABLED = "mock_web_service_enabled"


@dataclass
class WebSecurityConfig:
    """Persisted authentication & 2FA configuration for Reims Web."""

    auth_enabled: bool = False
    password_hash: Optional[str] = None
    totp_enabled: bool = False
    totp_secret: Optional[str] = None


@dataclass
class WebServiceStatus:
    """Runtime and boot-enablement status of `reims-web.service`."""

    enabled: bool
    active: bool
    available: bool
    detail: str = ""


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a 16-byte random salt."""
    if not password:
        raise ValueError("password_empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(digest).decode("ascii")
    return f"{PBKDF2_PREFIX}${iterations}${salt_b64}${hash_b64}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    """Verify *password* against a PBKDF2 hash or legacy plain-text secret."""
    if not password or not stored:
        return False
    if stored.startswith(f"{PBKDF2_PREFIX}$"):
        parts = stored.split("$")
        if len(parts) != 4:
            return False
        _, iter_str, salt_b64, hash_b64 = parts
        try:
            iterations = int(iter_str)
            salt = base64.b64decode(salt_b64.encode("ascii"))
            expected = base64.b64decode(hash_b64.encode("ascii"))
        except Exception:
            return False
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return secrets.compare_digest(derived, expected)
    return secrets.compare_digest(password, stored)


def generate_totp_secret(length_bytes: int = 20) -> str:
    """Generate a random RFC 4648 Base32 secret (unpadded) for TOTP."""
    return base64.b32encode(secrets.token_bytes(length_bytes)).decode("ascii").rstrip("=")


def _decode_base32(secret: str) -> bytes:
    cleaned = "".join(secret.strip().split()).upper()
    padding = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * padding), casefold=True)


def totp_code(
    secret: str,
    for_time: Optional[int] = None,
    step: int = TOTP_STEP_SECONDS,
    digits: int = TOTP_DIGITS,
) -> str:
    """Compute the RFC 6238 TOTP code for *secret* at *for_time*."""
    key = _decode_base32(secret)
    ts = int(time.time()) if for_time is None else int(for_time)
    counter = ts // step
    msg = struct.pack(">Q", counter)
    hmac_digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = hmac_digest[-1] & 0x0F
    code_int = struct.unpack(">I", hmac_digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10**digits)).zfill(digits)


def verify_totp(
    secret: Optional[str],
    code: str,
    for_time: Optional[int] = None,
    window: int = 1,
    step: int = TOTP_STEP_SECONDS,
    digits: int = TOTP_DIGITS,
) -> bool:
    """Verify a 6-digit TOTP *code* within +/- *window* time steps."""
    if not secret:
        return False
    normalized = "".join(ch for ch in str(code) if ch.isdigit())
    if len(normalized) != digits:
        return False
    ts = int(time.time()) if for_time is None else int(for_time)
    try:
        for offset in range(-window, window + 1):
            expected = totp_code(secret, for_time=ts + (offset * step), step=step, digits=digits)
            if secrets.compare_digest(normalized, expected):
                return True
    except Exception:
        return False
    return False


def build_otpauth_uri(
    secret: str,
    account: str = "admin",
    issuer: str = "Reims Desktop",
) -> str:
    """Build a standard `otpauth://totp/...` URI for authenticator apps."""
    label = f"{quote(issuer)}:{quote(account)}"
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&digits={TOTP_DIGITS}&period={TOTP_STEP_SECONDS}"


def resolve_web_config_path(for_write: bool = False) -> Path:
    """Resolve the path to `web-auth.json`."""
    override = os.environ.get(ENV_WEB_CONFIG_FILE, "").strip()
    if override:
        return Path(override)

    try:
        if for_write:
            if SYSTEM_WEB_CONFIG_PATH.exists():
                if os.access(SYSTEM_WEB_CONFIG_PATH, os.W_OK):
                    return SYSTEM_WEB_CONFIG_PATH
            elif SYSTEM_WEB_CONFIG_PATH.parent.exists() and os.access(SYSTEM_WEB_CONFIG_PATH.parent, os.W_OK):
                return SYSTEM_WEB_CONFIG_PATH
        else:
            if SYSTEM_WEB_CONFIG_PATH.exists() and os.access(SYSTEM_WEB_CONFIG_PATH, os.R_OK):
                return SYSTEM_WEB_CONFIG_PATH
    except OSError:
        pass

    return prefs.config_dir() / "web-auth.json"


def load_web_security_config(config_path: Optional[Path] = None) -> WebSecurityConfig:
    """Load `WebSecurityConfig` from disk, returning defaults if absent/invalid."""
    path = config_path or resolve_web_config_path(for_write=False)
    try:
        if not path.exists():
            return WebSecurityConfig()
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return WebSecurityConfig()
        auth_enabled = bool(raw.get("auth_enabled", False))
        password_hash = raw.get("password_hash")
        if password_hash is not None:
            password_hash = str(password_hash).strip() or None
        totp_enabled = bool(raw.get("totp_enabled", False)) and auth_enabled
        totp_secret = raw.get("totp_secret")
        if totp_secret is not None:
            totp_secret = str(totp_secret).strip() or None
        if not totp_secret:
            totp_enabled = False
        return WebSecurityConfig(
            auth_enabled=auth_enabled,
            password_hash=password_hash,
            totp_enabled=totp_enabled,
            totp_secret=totp_secret,
        )
    except Exception as e:
        logger.warning("Could not read web security config %s: %s", path, e)
        return WebSecurityConfig()


def save_web_security_config(
    cfg: WebSecurityConfig,
    config_path: Optional[Path] = None,
) -> bool:
    """Persist `WebSecurityConfig` to disk with restrictive permissions (0600)."""
    path = config_path or resolve_web_config_path(for_write=True)
    payload = asdict(cfg)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        tmp_path.replace(path)
        return True
    except PermissionError:
        if config_path is None and path == SYSTEM_WEB_CONFIG_PATH:
            return _save_privileged_config(payload, path)
        logger.warning("Permission denied writing web security config %s", path)
        return False
    except Exception as e:
        logger.warning("Could not write web security config %s: %s", path, e)
        return False


def _save_privileged_config(payload: dict, target_path: Path) -> bool:
    """Fallback for Desktop Control when writing root-owned `/etc/reims/web-auth.json`."""
    serialized = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    script = (
        "import os, pathlib, sys; "
        f"p = pathlib.Path({str(target_path)!r}); "
        "p.parent.mkdir(parents=True, exist_ok=True); "
        "p.write_text(sys.stdin.read(), encoding='utf-8'); "
        "os.chmod(p, 0o600)"
    )
    for prefix in (["sudo", "-n"], ["pkexec"]):
        if not shutil.which(prefix[0]):
            continue
        try:
            proc = subprocess.run(
                prefix + ["python3", "-c", script],
                input=serialized,
                text=True,
                capture_output=True,
                timeout=30,
            )
            if proc.returncode == 0:
                return True
        except Exception as e:
            logger.debug("Privileged config write via %s failed: %s", prefix[0], e)
    return False


def get_web_service_status(mock: bool = False) -> WebServiceStatus:
    """Query `reims-web.service` enablement and active state."""
    if mock or not shutil.which("systemctl"):
        stored = prefs.load_prefs().get(KEY_MOCK_WEB_ENABLED, True)
        enabled = bool(stored)
        return WebServiceStatus(
            enabled=enabled,
            active=enabled,
            available=True,
            detail="mock" if mock else "no-systemd",
        )

    try:
        res_en = subprocess.run(
            ["systemctl", "is-enabled", WEB_SERVICE_UNIT],
            capture_output=True,
            text=True,
            timeout=5,
        )
        res_act = subprocess.run(
            ["systemctl", "is-active", WEB_SERVICE_UNIT],
            capture_output=True,
            text=True,
            timeout=5,
        )
        en_out = (res_en.stdout or res_en.stderr or "").strip()
        act_out = (res_act.stdout or res_act.stderr or "").strip()
        if "could not be found" in en_out.lower() or "not-found" in en_out.lower():
            return WebServiceStatus(enabled=False, active=False, available=False, detail=en_out)
        enabled = res_en.returncode == 0 or en_out == "enabled"
        active = res_act.returncode == 0 or act_out == "active"
        return WebServiceStatus(
            enabled=enabled,
            active=active,
            available=True,
            detail=f"{en_out}/{act_out}",
        )
    except Exception as e:
        logger.warning("Failed to query %s: %s", WEB_SERVICE_UNIT, e)
        return WebServiceStatus(enabled=False, active=False, available=False, detail=str(e))


def set_web_service_enabled(enabled: bool, mock: bool = False) -> Tuple[bool, str]:
    """Enable+start or disable+stop `reims-web.service`."""
    if mock or not shutil.which("systemctl"):
        prefs_map = prefs.load_prefs()
        prefs_map[KEY_MOCK_WEB_ENABLED] = bool(enabled)
        prefs.save_prefs(prefs_map)
        return True, "enabled" if enabled else "disabled"

    action = "enable" if enabled else "disable"
    cmd_args = ["systemctl", action, "--now", WEB_SERVICE_UNIT]
    if os.geteuid() == 0:
        prefixes = [[]]
    else:
        prefixes = [["sudo", "-n"], ["pkexec"]]

    last_err = "systemctl failed"
    for prefix in prefixes:
        if prefix and not shutil.which(prefix[0]):
            continue
        try:
            proc = subprocess.run(
                prefix + cmd_args,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode == 0:
                return True, (proc.stdout or action).strip()
            last_err = (proc.stderr or proc.stdout or last_err).strip()
        except Exception as e:
            last_err = str(e)
    return False, last_err

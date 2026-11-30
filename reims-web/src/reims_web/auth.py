"""Session/token authentication + optional TOTP 2FA for the Reims Web service.

Supports:
- Legacy single admin password from `REIMS_WEB_PASSWORD` / `REIMS_WEB_PASSWORD_FILE`
- Persistent `web-auth.json` configuration (PBKDF2-SHA256 password hash + TOTP 2FA)
  shared with Reims Desktop Control
- Open mode when authentication is disabled / no password is configured
"""
from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Dict, Optional

from reims_gui.core.web_security import (
    WebSecurityConfig,
    build_otpauth_uri,
    generate_totp_secret,
    hash_password,
    load_web_security_config,
    resolve_web_config_path,
    save_web_security_config,
    verify_password,
    verify_totp,
)

logger = logging.getLogger(__name__)

DEFAULT_TOKEN_TTL_SECONDS = 24 * 60 * 60


def read_password_from_sources(
    env_var: str = "REIMS_WEB_PASSWORD",
    file_env_var: str = "REIMS_WEB_PASSWORD_FILE",
) -> Optional[str]:
    """Resolve the admin password from the environment or a password file.

    Returns ``None`` when nothing is configured (open mode).
    """
    password = os.environ.get(env_var, "").strip()
    if password:
        return password
    file_path = os.environ.get(file_env_var, "").strip()
    if file_path:
        try:
            password = Path(file_path).read_text(encoding="utf-8").strip()
            if password:
                return password
        except OSError as e:
            logger.warning("Could not read password file %s: %s", file_path, e)
    return None


class AuthManager:
    """In-memory bearer token store with PBKDF2 password + TOTP 2FA support."""

    def __init__(
        self,
        password: Optional[str],
        token_ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS,
        totp_secret: Optional[str] = None,
        totp_enabled: bool = False,
        config_path: Optional[Path] = None,
    ):
        self._password_secret: Optional[str] = password or None
        self._auth_enabled: bool = self._password_secret is not None
        self.token_ttl_seconds = token_ttl_seconds
        self._totp_secret: Optional[str] = totp_secret
        self._totp_enabled: bool = bool(totp_enabled and totp_secret and self._auth_enabled)
        self._pending_totp_secret: Optional[str] = None
        self._config_path: Optional[Path] = config_path
        self._sessions: Dict[str, float] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_sources(cls, config_path: Optional[Path] = None) -> "AuthManager":
        """Build an AuthManager from `web-auth.json` and/or env/password file."""
        resolved_path = config_path or resolve_web_config_path(for_write=False)
        cfg = load_web_security_config(resolved_path)
        env_password = read_password_from_sources()

        if resolved_path.exists():
            password_secret = cfg.password_hash if cfg.auth_enabled else None
            if cfg.auth_enabled and not password_secret and env_password:
                password_secret = env_password
            return cls(
                password=password_secret,
                totp_secret=cfg.totp_secret,
                totp_enabled=cfg.totp_enabled and password_secret is not None,
                config_path=resolved_path,
            )

        return cls(
            password=env_password,
            totp_secret=cfg.totp_secret,
            totp_enabled=cfg.totp_enabled and env_password is not None,
            config_path=config_path or resolve_web_config_path(for_write=True),
        )

    @property
    def password(self) -> Optional[str]:
        return self._password_secret

    @property
    def enabled(self) -> bool:
        return self._auth_enabled and self._password_secret is not None

    @property
    def totp_enabled(self) -> bool:
        return self.enabled and self._totp_enabled and bool(self._totp_secret)

    def status_dict(self) -> Dict[str, bool]:
        return {
            "auth_required": self.enabled,
            "totp_required": self.totp_enabled,
        }

    def check_password(self, password: str) -> bool:
        if not self.enabled:
            return True
        return verify_password(password, self._password_secret)

    def check_totp(self, code: str) -> bool:
        if not self.totp_enabled:
            return True
        return verify_totp(self._totp_secret, code)

    def configure_auth(
        self,
        enabled: bool,
        new_password: Optional[str] = None,
        persist: bool = True,
    ) -> None:
        """Enable/disable authentication and optionally update the password."""
        with self._lock:
            if enabled:
                if new_password:
                    self._password_secret = hash_password(new_password)
                elif not self._password_secret:
                    raise ValueError("password_required")
                self._auth_enabled = True
            else:
                self._auth_enabled = False
                self._totp_enabled = False
                self._pending_totp_secret = None
                self._sessions.clear()
            if persist:
                self._persist_locked()

    def begin_totp_setup(self, account: str = "admin", issuer: str = "Reims Desktop") -> Dict[str, str]:
        """Generate a pending TOTP secret and otpauth URI for confirmation."""
        secret = generate_totp_secret()
        with self._lock:
            self._pending_totp_secret = secret
        return {
            "secret": secret,
            "otpauth_uri": build_otpauth_uri(secret, account=account, issuer=issuer),
        }

    def confirm_totp_setup(self, code: str, persist: bool = True) -> bool:
        """Verify *code* against the pending secret and activate 2FA."""
        with self._lock:
            if not self.enabled:
                raise ValueError("auth_must_be_enabled")
            pending = self._pending_totp_secret
            if not pending:
                raise ValueError("no_pending_totp")
            if not verify_totp(pending, code):
                return False
            self._totp_secret = pending
            self._totp_enabled = True
            self._pending_totp_secret = None
            if persist:
                self._persist_locked()
            return True

    def disable_totp(self, persist: bool = True) -> None:
        """Disable 2FA and clear the stored TOTP secret."""
        with self._lock:
            self._totp_enabled = False
            self._totp_secret = None
            self._pending_totp_secret = None
            if persist:
                self._persist_locked()

    def _persist_locked(self) -> None:
        path = self._config_path or resolve_web_config_path(for_write=True)
        stored_hash = self._password_secret
        if stored_hash and not stored_hash.startswith("pbkdf2_sha256$"):
            stored_hash = hash_password(stored_hash)
        cfg = WebSecurityConfig(
            auth_enabled=self._auth_enabled,
            password_hash=stored_hash,
            totp_enabled=self._totp_enabled,
            totp_secret=self._totp_secret,
        )
        save_web_security_config(cfg, config_path=path)

    def create_session(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._sessions[token] = time.monotonic() + self.token_ttl_seconds
            self._prune_locked()
        return token

    def validate_token(self, token: str) -> bool:
        if not self.enabled:
            return True
        if not token:
            return False
        with self._lock:
            expires = self._sessions.get(token)
            if expires is None:
                return False
            if time.monotonic() > expires:
                del self._sessions[token]
                return False
        return True

    def revoke_token(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)

    def _prune_locked(self) -> None:
        now = time.monotonic()
        expired = [tok for tok, exp in self._sessions.items() if now > exp]
        for tok in expired:
            del self._sessions[tok]

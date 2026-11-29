"""Unit tests for shared web security, TOTP 2FA, and WebSecurityDialog."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from reims_gui.core import web_security
from reims_gui.core.web_security import (
    WebSecurityConfig,
    build_otpauth_uri,
    generate_totp_secret,
    hash_password,
    load_web_security_config,
    save_web_security_config,
    totp_code,
    verify_password,
    verify_totp,
)


class TestWebSecurityCore(unittest.TestCase):

    def test_password_hash_and_verify(self):
        hashed = hash_password("my-strong-pw")
        self.assertTrue(hashed.startswith("pbkdf2_sha256$"))
        self.assertTrue(verify_password("my-strong-pw", hashed))
        self.assertFalse(verify_password("wrong", hashed))
        self.assertFalse(verify_password("", hashed))
        # Legacy plaintext compatibility
        self.assertTrue(verify_password("legacy", "legacy"))

    def test_totp_generation_and_verification(self):
        # RFC 6238 known test vector secret: "12345678901234567890" -> GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        code = totp_code(secret, for_time=59)
        self.assertEqual(len(code), 6)
        self.assertTrue(verify_totp(secret, code, for_time=59))
        # Adjacent window (+/- 30s) accepted
        self.assertTrue(verify_totp(secret, code, for_time=89))
        # Far outside window rejected
        self.assertFalse(verify_totp(secret, code, for_time=200))
        self.assertFalse(verify_totp(secret, "000000", for_time=59) and code != "000000")

        gen = generate_totp_secret()
        uri = build_otpauth_uri(gen)
        self.assertIn(f"secret={gen}", uri)
        self.assertTrue(uri.startswith("otpauth://totp/"))

    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "web-auth.json"
            cfg = WebSecurityConfig(
                auth_enabled=True,
                password_hash=hash_password("pw123"),
                totp_enabled=True,
                totp_secret="JBSWY3DPEHPK3PXP",
            )
            self.assertTrue(save_web_security_config(cfg, config_path=cfg_path))
            loaded = load_web_security_config(config_path=cfg_path)
            self.assertTrue(loaded.auth_enabled)
            self.assertTrue(loaded.totp_enabled)
            self.assertEqual(loaded.totp_secret, "JBSWY3DPEHPK3PXP")
            self.assertTrue(verify_password("pw123", loaded.password_hash))

    def test_mock_web_service_toggle(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                ok, _ = web_security.set_web_service_enabled(False, mock=True)
                self.assertTrue(ok)
                status = web_security.get_web_service_status(mock=True)
                self.assertFalse(status.enabled)
                self.assertFalse(status.active)

                ok, _ = web_security.set_web_service_enabled(True, mock=True)
                self.assertTrue(ok)
                status = web_security.get_web_service_status(mock=True)
                self.assertTrue(status.enabled)
                self.assertTrue(status.active)

    def test_web_security_dialog_save(self):
        from reims_gui.qt_compat import QT_BACKEND, QtWidgets
        from reims_gui.ui.dialogs.web_security_dialog import WebSecurityDialog

        if QT_BACKEND != "MockQt" and hasattr(QtWidgets, "QApplication"):
            app = QtWidgets.QApplication.instance()
            if not app:
                app = QtWidgets.QApplication([])

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "web-auth.json"
            with mock.patch.dict(
                os.environ,
                {"XDG_CONFIG_HOME": tmp, web_security.ENV_WEB_CONFIG_FILE: str(cfg_path)},
            ):
                dlg = WebSecurityDialog(mock=True)
                dlg.chk_service_enabled.setChecked(False)
                dlg.chk_auth_enabled.setChecked(True)
                dlg.txt_password.setText("secret-pass")
                dlg.txt_password_confirm.setText("secret-pass")

                dlg._handle_begin_totp()
                pending = dlg._pending_totp_secret
                self.assertIsNotNone(pending)
                dlg.txt_totp_code.setText(totp_code(pending))
                dlg._handle_confirm_totp()
                self.assertTrue(dlg._config.totp_enabled)

                dlg._handle_save()
                loaded = load_web_security_config(cfg_path)
                self.assertTrue(loaded.auth_enabled)
                self.assertTrue(loaded.totp_enabled)
                self.assertFalse(web_security.get_web_service_status(mock=True).enabled)
                if hasattr(dlg, "close"):
                    dlg.close()

    def test_resolve_web_config_path_handles_permission_error(self):
        with mock.patch.object(web_security, "SYSTEM_WEB_CONFIG_PATH") as fake_sys:
            fake_sys.exists.side_effect = PermissionError("denied")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(web_security.ENV_WEB_CONFIG_FILE, None)
                resolved = web_security.resolve_web_config_path(for_write=False)
                self.assertEqual(resolved.name, "web-auth.json")


if __name__ == "__main__":
    unittest.main()

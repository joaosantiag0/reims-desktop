"""Web interface settings: embeddable panel plus dialog wrapper.

The panel (WebSecurityPanel) is embedded directly in the Settings dialog
"Interface Web" tab. The dialog wrapper (WebSecurityDialog) keeps the
standalone-window behavior for compatibility.
"""
from __future__ import annotations

import logging
from typing import Optional

from reims_gui.core import web_security
from reims_gui.core.web_security import (
    WebSecurityConfig,
    WebServiceStatus,
    build_otpauth_uri,
    generate_totp_secret,
    hash_password,
    verify_totp,
)
from reims_gui.i18n.translator import t
from reims_gui.qt_compat import QT_BACKEND, QtWidgets

if QT_BACKEND == "MockQt":  # pragma: no cover - mock-only helper
    from reims_gui.qt_compat import _MockQtObject

QCheckBox = QtWidgets.QCheckBox
QFrame = QtWidgets.QFrame
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QLineEdit = QtWidgets.QLineEdit
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

logger = logging.getLogger(__name__)


class WebSecurityPanel(QWidget):
    """Reims Web service state, password auth, and TOTP 2FA controls."""

    def __init__(self, mock: bool = False, parent=None):
        super().__init__(parent)
        self.mock = mock
        self._config: WebSecurityConfig = web_security.load_web_security_config()
        self._service_status: WebServiceStatus = web_security.get_web_service_status(mock=mock)
        self._pending_totp_secret: Optional[str] = None
        self._init_ui()
        self._sync_ui_state()

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(14)

        lbl_subtitle = QLabel(t("web_sec.subtitle"))
        lbl_subtitle.setWordWrap(True)
        lbl_subtitle.setStyleSheet("color: #94A3B8; font-size: 12px;")
        layout.addWidget(lbl_subtitle)

        # 1. Service enable/disable section
        svc_frame = QFrame()
        svc_layout = QVBoxLayout(svc_frame)
        svc_layout.setSpacing(6)

        self.chk_service_enabled = QCheckBox(t("web_sec.service_enabled"))
        self.chk_service_enabled.setChecked(self._service_status.enabled)
        svc_layout.addWidget(self.chk_service_enabled)

        status_key = "web_sec.service_active" if self._service_status.active else "web_sec.service_inactive"
        self.lbl_service_status = QLabel(t(status_key))
        self.lbl_service_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        svc_layout.addWidget(self.lbl_service_status)
        layout.addWidget(svc_frame)

        # 2. Authentication section
        auth_frame = QFrame()
        auth_layout = QVBoxLayout(auth_frame)
        auth_layout.setSpacing(8)

        self.chk_auth_enabled = QCheckBox(t("web_sec.auth_enabled"))
        self.chk_auth_enabled.setChecked(self._config.auth_enabled)
        self.chk_auth_enabled.stateChanged.connect(self._sync_ui_state)
        auth_layout.addWidget(self.chk_auth_enabled)

        self.lbl_password = QLabel(t("web_sec.password_label"))
        self.txt_password = QLineEdit()
        self.txt_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_password.setPlaceholderText(
            t("web_sec.password_keep_placeholder")
            if self._config.password_hash
            else t("web_sec.password_new_placeholder")
        )
        auth_layout.addWidget(self.lbl_password)
        auth_layout.addWidget(self.txt_password)

        self.lbl_password_confirm = QLabel(t("web_sec.password_confirm_label"))
        self.txt_password_confirm = QLineEdit()
        self.txt_password_confirm.setEchoMode(QLineEdit.EchoMode.Password)
        auth_layout.addWidget(self.lbl_password_confirm)
        auth_layout.addWidget(self.txt_password_confirm)
        layout.addWidget(auth_frame)

        # 3. 2FA (TOTP) section
        totp_frame = QFrame()
        totp_layout = QVBoxLayout(totp_frame)
        totp_layout.setSpacing(8)

        totp_header = QHBoxLayout()
        self.lbl_totp_status = QLabel()
        totp_header.addWidget(self.lbl_totp_status)
        totp_header.addStretch()

        self.btn_setup_totp = QPushButton(t("web_sec.totp_setup_btn"))
        self.btn_setup_totp.clicked.connect(self._handle_begin_totp)
        totp_header.addWidget(self.btn_setup_totp)

        self.btn_disable_totp = QPushButton(t("web_sec.totp_disable_btn"))
        self.btn_disable_totp.clicked.connect(self._handle_disable_totp)
        totp_header.addWidget(self.btn_disable_totp)
        totp_layout.addLayout(totp_header)

        # Pending TOTP setup box
        self.totp_setup_box = QFrame()
        setup_layout = QVBoxLayout(self.totp_setup_box)
        setup_layout.setSpacing(6)

        self.lbl_totp_secret = QLabel(t("web_sec.totp_secret_label"))
        self.txt_totp_secret = QLineEdit()
        self.txt_totp_secret.setReadOnly(True)
        setup_layout.addWidget(self.lbl_totp_secret)
        setup_layout.addWidget(self.txt_totp_secret)

        self.lbl_totp_uri = QLabel(t("web_sec.totp_uri_label"))
        self.txt_totp_uri = QLineEdit()
        self.txt_totp_uri.setReadOnly(True)
        setup_layout.addWidget(self.lbl_totp_uri)
        setup_layout.addWidget(self.txt_totp_uri)

        verify_row = QHBoxLayout()
        self.txt_totp_code = QLineEdit()
        self.txt_totp_code.setPlaceholderText("123456")
        self.btn_confirm_totp = QPushButton(t("web_sec.totp_confirm_btn"))
        self.btn_confirm_totp.clicked.connect(self._handle_confirm_totp)
        verify_row.addWidget(self.txt_totp_code)
        verify_row.addWidget(self.btn_confirm_totp)
        setup_layout.addLayout(verify_row)

        self.totp_setup_box.setVisible(False)
        totp_layout.addWidget(self.totp_setup_box)
        layout.addWidget(totp_frame)

        # Actions (inline, like the VM Services tab)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_save = QPushButton(t("web_sec.btn_save"))
        self.btn_save.setObjectName("primaryBtn")
        self.btn_save.clicked.connect(self._handle_save)
        btn_row.addWidget(self.btn_save)
        layout.addLayout(btn_row)

    def _sync_ui_state(self) -> None:
        auth_on = bool(self.chk_auth_enabled.isChecked())
        self.txt_password.setEnabled(auth_on)
        self.txt_password_confirm.setEnabled(auth_on)

        if not auth_on:
            self._config.totp_enabled = False
            self._pending_totp_secret = None
            self.totp_setup_box.setVisible(False)

        totp_on = auth_on and bool(self._config.totp_enabled and self._config.totp_secret)
        self.lbl_totp_status.setText(
            t("web_sec.totp_status_on") if totp_on else t("web_sec.totp_status_off")
        )
        self.btn_setup_totp.setEnabled(auth_on and not totp_on)
        self.btn_disable_totp.setEnabled(auth_on and totp_on)

    def _handle_begin_totp(self) -> None:
        secret = generate_totp_secret()
        self._pending_totp_secret = secret
        self.txt_totp_secret.setText(secret)
        self.txt_totp_uri.setText(build_otpauth_uri(secret))
        self.txt_totp_code.clear()
        self.totp_setup_box.setVisible(True)

    def _handle_confirm_totp(self) -> None:
        if not self._pending_totp_secret:
            return
        code = self.txt_totp_code.text().strip()
        if not verify_totp(self._pending_totp_secret, code):
            QMessageBox.warning(self, t("web_sec.title"), t("web_sec.totp_invalid"))
            return
        self._config.totp_secret = self._pending_totp_secret
        self._config.totp_enabled = True
        self._pending_totp_secret = None
        self.totp_setup_box.setVisible(False)
        self._sync_ui_state()

    def _handle_disable_totp(self) -> None:
        self._config.totp_enabled = False
        self._config.totp_secret = None
        self._pending_totp_secret = None
        self.totp_setup_box.setVisible(False)
        self._sync_ui_state()

    def _handle_save(self) -> None:
        auth_on = bool(self.chk_auth_enabled.isChecked())
        pw = self.txt_password.text()
        pw_confirm = self.txt_password_confirm.text()

        if auth_on:
            if pw:
                if pw != pw_confirm:
                    QMessageBox.warning(self, t("web_sec.title"), t("web_sec.password_mismatch"))
                    return
                self._config.password_hash = hash_password(pw)
            elif not self._config.password_hash:
                QMessageBox.warning(self, t("web_sec.title"), t("web_sec.password_required"))
                return
        else:
            self._config.totp_enabled = False
            self._config.totp_secret = None

        self._config.auth_enabled = auth_on

        if not web_security.save_web_security_config(self._config):
            QMessageBox.warning(self, t("web_sec.title"), t("web_sec.save_error"))
            return

        desired_svc = bool(self.chk_service_enabled.isChecked())
        if desired_svc != self._service_status.enabled:
            ok, detail = web_security.set_web_service_enabled(desired_svc, mock=self.mock)
            if not ok:
                QMessageBox.warning(self, t("web_sec.title"), detail)
                return

        self._service_status = web_security.get_web_service_status(mock=self.mock)
        self._on_saved()

    def _on_saved(self) -> None:
        """Hook called after a successful save (dialog wrapper closes itself)."""

    def retranslate(self) -> None:
        self.lbl_service_status.setText(
            t("web_sec.service_active" if self._service_status.active else "web_sec.service_inactive")
        )
        self.chk_service_enabled.setText(t("web_sec.service_enabled"))
        self.chk_auth_enabled.setText(t("web_sec.auth_enabled"))
        self.lbl_password.setText(t("web_sec.password_label"))
        self.txt_password.setPlaceholderText(
            t("web_sec.password_keep_placeholder")
            if self._config.password_hash
            else t("web_sec.password_new_placeholder")
        )
        self.lbl_password_confirm.setText(t("web_sec.password_confirm_label"))
        self.btn_setup_totp.setText(t("web_sec.totp_setup_btn"))
        self.btn_disable_totp.setText(t("web_sec.totp_disable_btn"))
        self.lbl_totp_secret.setText(t("web_sec.totp_secret_label"))
        self.lbl_totp_uri.setText(t("web_sec.totp_uri_label"))
        self.btn_confirm_totp.setText(t("web_sec.totp_confirm_btn"))
        self.btn_save.setText(t("web_sec.btn_save"))
        self._sync_ui_state()


class WebSecurityDialog(QtWidgets.QDialog):
    """Standalone window wrapping WebSecurityPanel (compatibility wrapper)."""

    def __init__(self, mock: bool = False, parent=None):
        super().__init__(parent)
        self.mock = mock
        self.setWindowTitle(t("web_sec.title"))
        self.setMinimumWidth(480)
        self.panel = WebSecurityPanel(mock=mock, parent=self)
        layout = QVBoxLayout(self)
        layout.addWidget(self.panel)
        self.panel._on_saved = self.accept

    def __getattr__(self, name: str):
        """Delegate panel widget/handler access (dlg.chk_*, dlg._handle_save, ...).

        While __init__ is still running (panel not yet assigned, e.g. QDialog
        method calls in MockQt mode), fall back to a mock stub instead of
        raising, so wrapper init does not crash before the panel exists.
        """
        try:
            panel = object.__getattribute__(self, "panel")
        except AttributeError:
            if QT_BACKEND == "MockQt":
                return _MockQtObject()
            raise AttributeError(name) from None
        return getattr(panel, name)


if __name__ == "__main__":  # pragma: no cover
    app = QtWidgets.QApplication([])
    dlg = WebSecurityDialog()
    dlg.exec()

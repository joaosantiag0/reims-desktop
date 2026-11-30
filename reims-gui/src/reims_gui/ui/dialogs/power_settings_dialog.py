"""Power & display settings: embeddable panel plus dialog wrapper.

The panel (PowerSettingsPanel) is embedded directly in the Settings dialog
"Energia e Tela" tab. The dialog wrapper (PowerSettingsDialog) keeps the
standalone-window behavior for compatibility.
"""
from __future__ import annotations

import logging

from reims_gui.core import power_settings
from reims_gui.core.power_settings import (
    MAX_TIMEOUT_MINUTES,
    MIN_TIMEOUT_MINUTES,
    PowerSettings,
)
from reims_gui.i18n.translator import t
from reims_gui.qt_compat import QT_BACKEND, QtWidgets

if QT_BACKEND == "MockQt":  # pragma: no cover - mock-only helper
    from reims_gui.qt_compat import _MockQtObject

QCheckBox = QtWidgets.QCheckBox
QFrame = QtWidgets.QFrame
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QSpinBox = QtWidgets.QSpinBox
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

logger = logging.getLogger(__name__)


class PowerSettingsPanel(QWidget):
    """Screensaver enable/timeout and lid-close shutdown controls."""

    def __init__(self, mock: bool = False, parent=None):
        super().__init__(parent)
        self.mock = mock
        self._settings: PowerSettings = power_settings.load_power_settings()
        self._init_ui()
        self._sync_ui_state()

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(14)

        lbl_subtitle = QLabel(t("power.subtitle"))
        lbl_subtitle.setWordWrap(True)
        lbl_subtitle.setStyleSheet("color: #94A3B8; font-size: 12px;")
        layout.addWidget(lbl_subtitle)

        # Screensaver section
        ss_frame = QFrame()
        ss_layout = QVBoxLayout(ss_frame)
        ss_layout.setSpacing(8)

        self.chk_screensaver_enabled = QCheckBox(t("power.screensaver_enabled"))
        self.chk_screensaver_enabled.setChecked(self._settings.screensaver_enabled)
        self.chk_screensaver_enabled.stateChanged.connect(self._sync_ui_state)
        ss_layout.addWidget(self.chk_screensaver_enabled)

        timeout_row = QHBoxLayout()
        self.lbl_timeout = QLabel(t("power.screensaver_timeout"))
        self.spn_screensaver_timeout = QSpinBox()
        self.spn_screensaver_timeout.setRange(MIN_TIMEOUT_MINUTES, MAX_TIMEOUT_MINUTES)
        self.spn_screensaver_timeout.setValue(self._settings.screensaver_timeout_minutes)
        self.spn_screensaver_timeout.setSuffix(f" {t('power.minutes_suffix')}")
        timeout_row.addWidget(self.lbl_timeout)
        timeout_row.addStretch()
        timeout_row.addWidget(self.spn_screensaver_timeout)
        ss_layout.addLayout(timeout_row)

        layout.addWidget(ss_frame)

        # Lid close section
        lid_frame = QFrame()
        lid_layout = QVBoxLayout(lid_frame)
        lid_layout.setSpacing(6)

        self.chk_shutdown_lid = QCheckBox(t("power.shutdown_on_lid_close"))
        self.chk_shutdown_lid.setChecked(self._settings.shutdown_on_lid_close)
        lid_layout.addWidget(self.chk_shutdown_lid)

        lbl_lid_hint = QLabel(t("power.shutdown_on_lid_hint"))
        lbl_lid_hint.setWordWrap(True)
        lbl_lid_hint.setStyleSheet("color: #94A3B8; font-size: 11px;")
        lid_layout.addWidget(lbl_lid_hint)

        layout.addWidget(lid_frame)

        # Actions (inline, like the VM Services tab)
        btn_row = QHBoxLayout()
        btn_row.addStretch()

        self.btn_save = QPushButton(t("power.save"))
        self.btn_save.setObjectName("primaryBtn")
        self.btn_save.clicked.connect(self._handle_save)
        btn_row.addWidget(self.btn_save)

        layout.addLayout(btn_row)

    def _sync_ui_state(self) -> None:
        enabled = self.chk_screensaver_enabled.isChecked()
        self.lbl_timeout.setEnabled(enabled)
        self.spn_screensaver_timeout.setEnabled(enabled)

    def get_settings(self) -> PowerSettings:
        return PowerSettings(
            screensaver_enabled=self.chk_screensaver_enabled.isChecked(),
            screensaver_timeout_minutes=self.spn_screensaver_timeout.value(),
            shutdown_on_lid_close=self.chk_shutdown_lid.isChecked(),
        )

    def _handle_save(self) -> None:
        settings = self.get_settings()
        ok, err = power_settings.apply_power_settings(settings, mock=self.mock)
        if not ok:
            QMessageBox.warning(self, t("power.title"), err or t("power.save_error"))
            return
        self._on_saved()

    def _on_saved(self) -> None:
        """Hook called after a successful save (dialog wrapper closes itself)."""

    def retranslate(self) -> None:
        lbl_subtitle = self.findChild(QLabel)
        if lbl_subtitle is not None:
            lbl_subtitle.setText(t("power.subtitle"))
        self.chk_screensaver_enabled.setText(t("power.screensaver_enabled"))
        self.lbl_timeout.setText(t("power.screensaver_timeout"))
        self.spn_screensaver_timeout.setSuffix(f" {t('power.minutes_suffix')}")
        self.chk_shutdown_lid.setText(t("power.shutdown_on_lid_close"))
        self.btn_save.setText(t("power.save"))


class PowerSettingsDialog(QtWidgets.QDialog):
    """Standalone window wrapping PowerSettingsPanel (compatibility wrapper)."""

    def __init__(self, mock: bool = False, parent=None):
        super().__init__(parent)
        self.mock = mock
        self.setWindowTitle(t("power.title"))
        self.setMinimumWidth(440)
        self.panel = PowerSettingsPanel(mock=mock, parent=self)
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
    dlg = PowerSettingsDialog()
    dlg.exec()

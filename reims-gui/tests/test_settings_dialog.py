from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.qt_compat import QtWidgets
from reims_gui.ui.dialogs.settings_dialog import SettingsDialog
from reims_gui.ui.main_window import MainWindow


def _get_app() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv)
    return app


def test_main_window_header_only_has_settings_and_new_vm() -> None:
    _get_app()
    client = ReimsCtlClient(mock=True)
    win = MainWindow(client=client)

    assert "btn_new_vm" in win.__dict__
    assert "btn_settings" in win.__dict__
    assert "btn_power_settings" not in win.__dict__
    assert "btn_web_settings" not in win.__dict__
    assert "btn_refresh" not in win.__dict__
    assert "btn_update" not in win.__dict__
    assert "cmb_lang" not in win.__dict__
    win.close()


def test_settings_dialog_tabs_and_retranslate() -> None:
    _get_app()
    dlg = SettingsDialog(mock=True)
    assert dlg.tabs is not None
    dlg.retranslate()
    dlg.close()

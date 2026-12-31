from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.qt_compat import QtWidgets
from reims_gui.ui.dialogs.power_settings_dialog import PowerSettingsPanel
from reims_gui.ui.dialogs.settings_dialog import SettingsDialog
from reims_gui.ui.dialogs.web_security_dialog import WebSecurityPanel
from reims_gui.ui.main_window import MainWindow


def _get_app() -> QtWidgets.QApplication:
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication(sys.argv)
    return app


def test_main_window_header_only_has_settings_about_and_new_vm() -> None:
    _get_app()
    client = ReimsCtlClient(mock=True)
    win = MainWindow(client=client)

    assert "btn_new_vm" in win.__dict__
    assert "btn_settings" in win.__dict__
    assert "btn_about" in win.__dict__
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


def test_settings_dialog_about_tab_has_credits_and_disclaimer() -> None:
    _get_app()
    dlg = SettingsDialog(mock=True)
    try:
        credit_text = "\n".join(str(lbl.text()) for lbl in dlg.about_credit_labels)
        assert "https://github.com/steelbrain/reims-vgpu" in credit_text
        assert "https://github.com/tqmane/reims-vgpu" in credit_text
        assert "https://github.com/tqmane/qemu-reims-vgpu" in credit_text
        assert "https://github.com/tqmane/reims-golden-gate" in credit_text
        assert "https://github.com/nullmoth/liberator" in credit_text
        assert "PolyForm Noncommercial" in credit_text
        assert "tqmane/reims-golden-gate" in credit_text
        assert len(dlg.about_credit_labels) == len(SettingsDialog.ABOUT_CREDITS)
        disclaimer = str(dlg.lbl_about_disclaimer.text())
        assert "Apple Inc." in disclaimer
        assert "steelbrain/reims-vgpu" in disclaimer
        # Retranslating must rebuild the rich credit HTML, not leave keys raw.
        dlg.retranslate()
        refreshed = "\n".join(str(lbl.text()) for lbl in dlg.about_credit_labels)
        assert "https://github.com/tqmane/reims-golden-gate" in refreshed
        assert "about.credit" not in refreshed
        assert str(dlg.lbl_about_disclaimer.text()) != "about.disclaimer"
    finally:
        dlg.close()


def test_main_window_about_button_opens_the_about_tab(monkeypatch) -> None:
    import reims_gui.ui.main_window as mw

    _get_app()
    captured = {}

    class FakeSettingsDialog:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def exec(self):
            return 0

    monkeypatch.setattr(mw, "SettingsDialog", FakeSettingsDialog)
    win = MainWindow(client=ReimsCtlClient(mock=True))
    try:
        win._handle_about()
        assert captured.get("initial_tab") == 4
    finally:
        win.close()


def test_settings_dialog_embeds_power_and_web_panels() -> None:
    _get_app()
    dlg = SettingsDialog(mock=True)
    try:
        # Panels live inside the tabs (no nested windows opened).
        assert isinstance(dlg.power_panel, PowerSettingsPanel)
        assert isinstance(dlg.web_panel, WebSecurityPanel)
        assert dlg.power_panel.parent() is dlg.tabs.widget(1)
        assert dlg.web_panel.parent() is dlg.tabs.widget(2)
        # Inline panels have a save button and no "open dialog" buttons.
        assert not hasattr(dlg, "btn_open_power")
        assert not hasattr(dlg, "btn_open_web")
        assert dlg.power_panel.btn_save is not None
        assert dlg.web_panel.btn_save is not None
    finally:
        dlg.close()


def test_settings_dialog_services_list_includes_ai_workers() -> None:
    _get_app()
    dlg = SettingsDialog(mock=True)
    try:
        labels = [
            dlg.list_vm_services.item(i).text()
            for i in range(dlg.list_vm_services.count())
        ]
        assert any("qwen-satellite.service" in txt for txt in labels)
        assert any("comfyui.service" in txt for txt in labels)
        # Protected services stay listed as always protected.
        assert any("ssh.service" in txt for txt in labels)
    finally:
        dlg.close()


def test_language_selection_is_persisted(tmp_path, monkeypatch) -> None:
    _get_app()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from reims_gui.core import prefs
    from reims_gui.i18n.translator import Translator

    translator = Translator.get_instance()
    original = translator.current_language
    dlg = SettingsDialog(mock=True)
    try:
        index = dlg.cmb_lang.findData("en_US")
        assert index >= 0
        # The mock Qt backend returns dummy objects from itemData(); feed the
        # handler a real language code so persistence is testable here.
        dlg.cmb_lang.itemData = lambda _index: "en_US"
        dlg._handle_language_selection(0)
        assert translator.current_language == "en_US"
        # The explicit choice survives a restart instead of being replaced by
        # the OS-detected language.
        assert prefs.get_language() == "en_US"
    finally:
        translator.set_language(original)
        dlg.close()
        prefs.clear_language()


def test_language_system_option_clears_override(tmp_path, monkeypatch) -> None:
    _get_app()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(var, raising=False)
    from reims_gui.core import prefs
    from reims_gui.i18n.translator import Translator

    translator = Translator.get_instance()
    original = translator.current_language
    prefs.set_language("pt_BR")
    dlg = SettingsDialog(mock=True)
    try:
        assert dlg.cmb_lang.findData("system") >= 0
        dlg.cmb_lang.itemData = lambda _index: "system"
        dlg._handle_language_selection(0)
        assert prefs.get_language() is None
        assert translator.current_language == "en_US"
    finally:
        translator.set_language(original)
        dlg.close()
        prefs.clear_language()

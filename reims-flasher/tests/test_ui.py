"""UI smoke tests for FlasherMainWindow."""
from __future__ import annotations

from pathlib import Path

from reims_flasher.i18n import Translator
from reims_flasher.qt_compat import QT_BACKEND, QtWidgets
from reims_flasher.ui.main_window import FlasherMainWindow


def _ensure_qapp() -> object:
    if QT_BACKEND == "MockQt":
        return None
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def test_main_window_mock_drives_and_local_iso(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    _ensure_qapp()

    win = FlasherMainWindow()
    assert len(win._drives) == 1
    assert win.selected_drive() is not None
    assert not win.flash_btn.isEnabled()

    iso = tmp_path / "reims.iso"
    iso.write_bytes(b"ISO-CONTENT" * 100)
    win.set_local_iso(iso)
    assert win.flash_btn.isEnabled()

    Translator.get_instance().set_language("en_US")
    assert "Flash" in win.flash_btn.text() or QT_BACKEND == "MockQt"
    assert "Apple" in win.disclaimer_label.text() or QT_BACKEND == "MockQt"

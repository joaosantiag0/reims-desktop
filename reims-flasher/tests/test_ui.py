"""UI smoke tests for FlasherMainWindow."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, List, Optional

from reims_flasher.core.models import FlashProgress, FlashStage, IsoRelease
from reims_flasher.i18n import Translator
from reims_flasher.qt_compat import QT_BACKEND, QtWidgets
from reims_flasher.ui.main_window import FlasherMainWindow
from reims_flasher.ui.theme import DARK_THEME_QSS


def _ensure_qapp() -> object:
    if QT_BACKEND == "MockQt":
        return None
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _pump(app: object, predicate: Callable[[], bool], timeout: float = 3.0) -> bool:
    """Spin the Qt event loop until `predicate` holds (worker signals are queued)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()  # type: ignore[attr-defined]
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class _FakeIsoManager:
    """IsoManager stub: no network, in-memory releases."""

    def __init__(
        self, releases: Optional[List[IsoRelease]] = None, error: Optional[str] = None
    ) -> None:
        self.releases = list(releases or [])
        self.error = error
        self.calls = 0
        self.force_flags: List[bool] = []

    def fetch_releases(self, force_refresh: bool = False) -> List[IsoRelease]:
        self.calls += 1
        self.force_flags.append(force_refresh)
        if self.error is not None:
            raise RuntimeError(self.error)
        return list(self.releases)


def _release() -> IsoRelease:
    return IsoRelease(
        tag_name="v1.0.0",
        name="Reims Desktop 1.0.0",
        asset_name="reims-os-1.0.0-amd64.iso",
        download_url="https://example.invalid/reims-os-1.0.0-amd64.iso",
        size_bytes=1024,
    )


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
    win.close()


def test_window_fetches_releases_when_shown(monkeypatch) -> None:
    """Opening the app must already load the available versions."""
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    app = _ensure_qapp()
    fake = _FakeIsoManager([_release()])
    win = FlasherMainWindow(iso_manager=fake)
    try:
        # Before showing: only the placeholder, no network request.
        assert fake.calls == 0
        assert win.release_combo.count() == 1

        win.show()
        assert _pump(app, lambda: len(win._releases) == 1)

        assert fake.calls == 1
        assert win.release_combo.count() == 1
        assert "reims-os-1.0.0-amd64.iso" in win.release_combo.itemText(0)
        assert win.download_btn.isEnabled()
    finally:
        win.close()


def test_release_fetch_failure_keeps_placeholder_and_unlocks_refresh(monkeypatch) -> None:
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    app = _ensure_qapp()
    fake = _FakeIsoManager(error="boom")
    win = FlasherMainWindow(iso_manager=fake)
    try:
        win.show()
        assert _pump(app, lambda: fake.calls == 1 and not win._loading_releases)

        assert win.release_combo.count() == 1  # placeholder, never empty
        assert win.refresh_releases_btn.isEnabled()
        assert "boom" in win.status_label.text()
    finally:
        win.close()


def test_refresh_button_forces_a_network_refresh(monkeypatch) -> None:
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    app = _ensure_qapp()
    fake = _FakeIsoManager([_release()])
    win = FlasherMainWindow(iso_manager=fake)
    try:
        win.show()
        assert _pump(app, lambda: len(win._releases) == 1)
        assert fake.force_flags == [False]  # startup prefers the cache

        win.refresh_releases_btn.click()
        assert _pump(app, lambda: len(fake.force_flags) == 2)
        assert fake.force_flags[-1] is True
    finally:
        win.close()


def test_release_watchdog_unlocks_a_hung_fetch(monkeypatch) -> None:
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    _ensure_qapp()
    win = FlasherMainWindow(iso_manager=_FakeIsoManager())
    try:
        win._loading_releases = True
        win._on_release_fetch_timeout()

        assert win._loading_releases is False
        assert win.refresh_releases_btn.isEnabled()
        assert win.status_label.text() != ""
    finally:
        win.close()


def test_iso_mode_radio_switches_the_visible_panel(monkeypatch) -> None:
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    _ensure_qapp()
    win = FlasherMainWindow(iso_manager=_FakeIsoManager())
    try:
        assert win.radio_download.isChecked()
        assert win.download_panel.isVisibleTo(win)
        assert not win.local_panel.isVisibleTo(win)

        win.radio_local.setChecked(True)

        assert win.local_panel.isVisibleTo(win)
        assert not win.download_panel.isVisibleTo(win)
    finally:
        win.close()


def test_syncing_stage_shows_a_busy_bar_and_writing_caps_at_99(monkeypatch) -> None:
    """A flash that jumps to 100% while the stick is still flushing looks hung."""
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    _ensure_qapp()
    win = FlasherMainWindow(iso_manager=_FakeIsoManager())
    try:
        win._on_progress_updated(
            FlashProgress(stage=FlashStage.WRITING, bytes_done=100, bytes_total=100)
        )
        assert win.progress_bar.maximum() == 100
        assert win.progress_bar.value() == 99

        win._on_progress_updated(
            FlashProgress(stage=FlashStage.SYNCING, bytes_done=100, bytes_total=100)
        )
        assert win.progress_bar.minimum() == 0
        assert win.progress_bar.maximum() == 0  # indeterminate busy bar

        win._on_progress_updated(
            FlashProgress(stage=FlashStage.VERIFYING_WRITE, bytes_done=50, bytes_total=100)
        )
        assert win.progress_bar.maximum() == 100
        assert win.progress_bar.value() == 50
    finally:
        win.close()


def test_theme_styles_the_combo_popup_and_the_radio_indicators() -> None:
    """Regression guard: the release popup was white text on a white background."""
    popup_rule = DARK_THEME_QSS.split("QComboBox QAbstractItemView {", 1)[1].split("}", 1)[0]
    assert "background-color" in popup_rule
    assert "color:" in popup_rule
    assert "QRadioButton::indicator:checked" in DARK_THEME_QSS
    assert "QListWidget::item:selected" in DARK_THEME_QSS


def test_window_stops_listening_to_language_changes_after_close(monkeypatch) -> None:
    monkeypatch.setenv("REIMS_FLASHER_MOCK", "1")
    _ensure_qapp()
    win = FlasherMainWindow(iso_manager=_FakeIsoManager())
    calls: List[str] = []
    win.retranslate_ui = lambda: calls.append("retranslated")  # type: ignore[method-assign]

    win.close()
    Translator.get_instance().set_language("en_US")

    assert calls == []


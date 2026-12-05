"""Main GUI window for Reims USB Flasher."""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import List, Optional

from reims_flasher.core.drive_manager import DriveManager
from reims_flasher.core.flasher import ImageFlasher
from reims_flasher.core.iso_manager import IsoManager
from reims_flasher.core.models import (
    FlashProgress,
    FlashResult,
    FlashStage,
    IsoRelease,
    UsbDrive,
    format_bytes,
)
from reims_flasher.i18n import Translator, t
from reims_flasher.qt_compat import QT_BACKEND, QtCore, QtWidgets, Signal, Slot
from reims_flasher.ui.theme import DARK_THEME_QSS

logger = logging.getLogger(__name__)

# Keep the refresh button usable even if DNS hangs (getaddrinfo has no timeout).
RELEASE_FETCH_TIMEOUT_MS = 30_000


class _WorkerBridge(QtCore.QObject if QT_BACKEND != "MockQt" else object):  # type: ignore[misc]
    """Thread-safe Qt signal bridge for background download and flash tasks."""

    releases_loaded = Signal(list)
    releases_failed = Signal(str)
    progress_updated = Signal(object)
    download_finished = Signal(str, str)
    download_failed = Signal(str)
    flash_finished = Signal(object)
    flash_failed = Signal(str)


class FlasherMainWindow(QtWidgets.QMainWindow):  # type: ignore[misc]
    """Three-step bootable USB creator window."""

    def __init__(
        self,
        iso_manager: Optional[IsoManager] = None,
        drive_manager: Optional[DriveManager] = None,
        flasher: Optional[ImageFlasher] = None,
        download_dir: Optional[Path] = None,
    ) -> None:
        super().__init__()
        self.iso_manager = iso_manager or IsoManager()
        self.drive_manager = drive_manager or DriveManager()
        self.flasher = flasher or ImageFlasher()
        self.download_dir = download_dir or (Path.home() / "Downloads" / "reims-isos")

        self._releases: List[IsoRelease] = []
        self._drives: List[UsbDrive] = []
        self._selected_iso_path: Optional[Path] = None
        self._selected_iso_sha256: str = ""
        self._selected_iso_size: int = 0
        self._last_flashed_drive: Optional[UsbDrive] = None
        self._flash_after_download = False
        self._busy = False
        self._loading_releases = False
        self._releases_requested = False

        self._bridge = _WorkerBridge()
        self._bridge.releases_loaded.connect(self._on_releases_loaded)
        self._bridge.releases_failed.connect(self._on_releases_failed)
        self._bridge.progress_updated.connect(self._on_progress_updated)
        self._bridge.download_finished.connect(self._on_download_finished)
        self._bridge.download_failed.connect(self._on_download_failed)
        self._bridge.flash_finished.connect(self._on_flash_finished)
        self._bridge.flash_failed.connect(self._on_flash_failed)

        self._release_watchdog = QtCore.QTimer(self)
        self._release_watchdog.setSingleShot(True)
        self._release_watchdog.timeout.connect(self._on_release_fetch_timeout)

        self._translator_callback = lambda _lang: self.retranslate_ui()
        Translator.get_instance().subscribe(self._translator_callback)

        self.setMinimumSize(720, 760)
        self.setStyleSheet(DARK_THEME_QSS)
        self._build_ui()
        self.retranslate_ui()
        self.refresh_drives()

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt override
        """Load the release list as soon as the window is displayed.

        Kept out of __init__ so the window paints first and so tests that never
        show the window do not touch the network.
        """
        super().showEvent(event)  # type: ignore[arg-type]
        if not self._releases_requested:
            self._releases_requested = True
            QtCore.QTimer.singleShot(0, self.fetch_releases)

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt override
        """Drop the translator subscription so closed windows can be collected."""
        Translator.get_instance().unsubscribe(self._translator_callback)
        super().closeEvent(event)  # type: ignore[arg-type]

    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QtWidgets.QWidget()
        header.setObjectName("appHeader")
        h_lay = QtWidgets.QHBoxLayout(header)
        title_col = QtWidgets.QVBoxLayout()
        self.title_label = QtWidgets.QLabel()
        self.title_label.setObjectName("brandTitle")
        self.subtitle_label = QtWidgets.QLabel()
        self.subtitle_label.setObjectName("brandSubtitle")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)
        h_lay.addLayout(title_col, 1)

        self.lang_label = QtWidgets.QLabel()
        self.lang_combo = QtWidgets.QComboBox()
        for code in ("pt_BR", "en_US", "es_ES"):
            self.lang_combo.addItem(code, code)
        cur_lang = Translator.get_instance().current_language
        idx = self.lang_combo.findData(cur_lang)
        if idx >= 0:
            self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        h_lay.addWidget(self.lang_label)
        h_lay.addWidget(self.lang_combo)
        root.addWidget(header)

        # Body
        body = QtWidgets.QWidget()
        body_lay = QtWidgets.QVBoxLayout(body)
        body_lay.setContentsMargins(18, 16, 18, 16)
        body_lay.setSpacing(14)

        # Step 1: ISO Selection
        step1 = QtWidgets.QFrame()
        step1.setObjectName("stepCard")
        s1_lay = QtWidgets.QVBoxLayout(step1)
        self.step1_title = QtWidgets.QLabel()
        self.step1_title.setObjectName("stepTitle")
        s1_lay.addWidget(self.step1_title)

        mode_row = QtWidgets.QHBoxLayout()
        self.radio_download = QtWidgets.QRadioButton()
        self.radio_local = QtWidgets.QRadioButton()
        self.radio_download.setChecked(True)
        self.radio_download.toggled.connect(self._update_iso_mode_ui)
        mode_row.addWidget(self.radio_download)
        mode_row.addWidget(self.radio_local)
        mode_row.addStretch()
        s1_lay.addLayout(mode_row)

        # Download panel
        self.download_panel = QtWidgets.QWidget()
        dl_lay = QtWidgets.QHBoxLayout(self.download_panel)
        dl_lay.setContentsMargins(0, 4, 0, 0)
        self.release_combo = QtWidgets.QComboBox()
        self.release_combo.addItem(t("step1.release_placeholder"))
        self.refresh_releases_btn = QtWidgets.QPushButton()
        self.refresh_releases_btn.clicked.connect(self._on_refresh_releases_clicked)
        self.download_btn = QtWidgets.QPushButton()
        self.download_btn.clicked.connect(self.start_download)
        dl_lay.addWidget(self.release_combo, 1)
        dl_lay.addWidget(self.refresh_releases_btn)
        dl_lay.addWidget(self.download_btn)
        s1_lay.addWidget(self.download_panel)

        # Local ISO panel
        self.local_panel = QtWidgets.QWidget()
        loc_lay = QtWidgets.QHBoxLayout(self.local_panel)
        loc_lay.setContentsMargins(0, 4, 0, 0)
        self.local_iso_label = QtWidgets.QLabel()
        self.browse_btn = QtWidgets.QPushButton()
        self.browse_btn.clicked.connect(self.browse_local_iso)
        loc_lay.addWidget(self.local_iso_label, 1)
        loc_lay.addWidget(self.browse_btn)
        s1_lay.addWidget(self.local_panel)

        self.sha_label = QtWidgets.QLabel()
        self.sha_label.setObjectName("shaLabel")
        s1_lay.addWidget(self.sha_label)
        body_lay.addWidget(step1)

        # Step 2: USB Drive Selection
        step2 = QtWidgets.QFrame()
        step2.setObjectName("stepCard")
        s2_lay = QtWidgets.QVBoxLayout(step2)
        s2_hdr = QtWidgets.QHBoxLayout()
        self.step2_title = QtWidgets.QLabel()
        self.step2_title.setObjectName("stepTitle")
        self.refresh_drives_btn = QtWidgets.QPushButton()
        self.refresh_drives_btn.clicked.connect(self.refresh_drives)
        s2_hdr.addWidget(self.step2_title, 1)
        s2_hdr.addWidget(self.refresh_drives_btn)
        s2_lay.addLayout(s2_hdr)

        self.drive_list = QtWidgets.QListWidget()
        self.drive_list.setMaximumHeight(120)
        self.drive_list.currentRowChanged.connect(lambda _row: self._update_action_buttons())
        s2_lay.addWidget(self.drive_list)

        self.safety_note = QtWidgets.QLabel()
        self.safety_note.setObjectName("mutedNote")
        s2_lay.addWidget(self.safety_note)
        body_lay.addWidget(step2)

        # Step 3: Flash & Progress
        step3 = QtWidgets.QFrame()
        step3.setObjectName("stepCard")
        s3_lay = QtWidgets.QVBoxLayout(step3)
        self.step3_title = QtWidgets.QLabel()
        self.step3_title.setObjectName("stepTitle")
        s3_lay.addWidget(self.step3_title)

        self.verify_checkbox = QtWidgets.QCheckBox()
        self.verify_checkbox.setChecked(True)
        s3_lay.addWidget(self.verify_checkbox)

        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        s3_lay.addWidget(self.progress_bar)

        self.status_label = QtWidgets.QLabel()
        self.status_label.setObjectName("mutedNote")
        s3_lay.addWidget(self.status_label)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addStretch()
        self.eject_btn = QtWidgets.QPushButton()
        self.eject_btn.setEnabled(False)
        self.eject_btn.clicked.connect(self.eject_last_drive)
        self.flash_btn = QtWidgets.QPushButton()
        self.flash_btn.setObjectName("primaryBtn")
        self.flash_btn.clicked.connect(self.confirm_and_flash)
        btn_row.addWidget(self.eject_btn)
        btn_row.addWidget(self.flash_btn)
        s3_lay.addLayout(btn_row)
        body_lay.addWidget(step3)

        self.disclaimer_label = QtWidgets.QLabel()
        self.disclaimer_label.setObjectName("mutedNote")
        self.disclaimer_label.setWordWrap(True)
        body_lay.addWidget(self.disclaimer_label)

        root.addWidget(body, 1)
        self._update_iso_mode_ui()
        self._update_action_buttons()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(t("app.title"))
        self.title_label.setText(t("app.title"))
        self.subtitle_label.setText(t("app.subtitle"))
        self.lang_label.setText(t("lang.label"))
        self.step1_title.setText(t("step1.title"))
        self.radio_download.setText(t("step1.mode_download"))
        self.radio_local.setText(t("step1.mode_local"))
        self.refresh_releases_btn.setText(t("step1.refresh_releases"))
        self.download_btn.setText(t("step1.download_btn"))
        self.browse_btn.setText(t("step1.browse_btn"))
        if not self._selected_iso_path:
            self.local_iso_label.setText(t("step1.no_file"))
        else:
            self.local_iso_label.setText(
                t(
                    "step1.selected_file",
                    name=self._selected_iso_path.name,
                    size=format_bytes(self._selected_iso_size),
                )
            )
        if self._selected_iso_sha256:
            self.sha_label.setText(t("step1.sha256", digest=self._selected_iso_sha256))
        else:
            self.sha_label.setText("")

        self.step2_title.setText(t("step2.title"))
        self.refresh_drives_btn.setText(t("step2.refresh_drives"))
        self.safety_note.setText(t("step2.safety_note"))
        if not self._releases:
            self._set_release_placeholder(loading=self._loading_releases)
        self.step3_title.setText(t("step3.title"))
        self.verify_checkbox.setText(t("step3.verify_checkbox"))
        self._update_flash_button_text()
        self.eject_btn.setText(t("step3.eject_btn"))
        if not self._busy:
            self.status_label.setText(t("step3.status_idle"))
        self.disclaimer_label.setText(t("app.disclaimer"))

    def _on_language_changed(self) -> None:
        code = self.lang_combo.currentData()
        if isinstance(code, str):
            Translator.get_instance().set_language(code)

    def _update_iso_mode_ui(self) -> None:
        is_dl = bool(self.radio_download.isChecked())
        self.download_panel.setVisible(is_dl)
        self.local_panel.setVisible(not is_dl)
        self._update_action_buttons()

    def _update_flash_button_text(self) -> None:
        needs_download = (
            self.radio_download.isChecked()
            and self._selected_iso_path is None
            and len(self._releases) > 0
        )
        key = "step3.download_and_flash_btn" if needs_download else "step3.flash_btn"
        self.flash_btn.setText(t(key))

    def _update_action_buttons(self) -> None:
        has_iso = self._selected_iso_path is not None
        has_release = self.radio_download.isChecked() and len(self._releases) > 0
        has_drive = self.selected_drive() is not None
        self.flash_btn.setEnabled(not self._busy and (has_iso or has_release) and has_drive)
        self.download_btn.setEnabled(not self._busy and len(self._releases) > 0)
        self.refresh_releases_btn.setEnabled(not self._busy and not self._loading_releases)
        self.refresh_drives_btn.setEnabled(not self._busy)
        self.browse_btn.setEnabled(not self._busy)
        self._update_flash_button_text()

    def selected_drive(self) -> Optional[UsbDrive]:
        row = self.drive_list.currentRow()
        if 0 <= row < len(self._drives):
            return self._drives[row]
        return None

    def refresh_drives(self) -> None:
        self._drives = self.drive_manager.list_usb_drives()
        self.drive_list.clear()
        if not self._drives:
            self.drive_list.addItem(t("step2.no_drives"))
        else:
            for drv in self._drives:
                self.drive_list.addItem(
                    t(
                        "step2.drive_item",
                        model=drv.model,
                        size=drv.human_size,
                        device=drv.device_path,
                    )
                )
            self.drive_list.setCurrentRow(0)
        self._update_action_buttons()

    def _set_release_placeholder(self, loading: bool) -> None:
        """Show why the version list is empty (loading vs. nothing fetched yet)."""
        key = "step1.loading_releases" if loading else "step1.release_placeholder"
        self.release_combo.clear()
        self.release_combo.addItem(t(key))

    def _on_refresh_releases_clicked(self) -> None:
        self.fetch_releases(force_refresh=True)

    def fetch_releases(self, force_refresh: bool = False) -> None:
        if self._loading_releases:
            return
        self._loading_releases = True
        self._release_watchdog.start(RELEASE_FETCH_TIMEOUT_MS)
        if not self._releases:
            self._set_release_placeholder(loading=True)
        self._update_action_buttons()

        def _run() -> None:
            try:
                releases = self.iso_manager.fetch_releases(force_refresh=force_refresh)
                self._bridge.releases_loaded.emit(releases)
            except Exception as exc:
                self._bridge.releases_failed.emit(str(exc))

        threading.Thread(target=_run, daemon=True).start()

    @Slot()
    def _on_release_fetch_timeout(self) -> None:
        if not self._loading_releases:
            return
        self._loading_releases = False
        self.status_label.setText(
            t("step3.status_error", error=t("step1.release_timeout"))
        )
        self._update_action_buttons()

    @Slot(list)
    def _on_releases_loaded(self, releases: List[IsoRelease]) -> None:
        self._release_watchdog.stop()
        self._loading_releases = False
        self._releases = releases
        self.release_combo.clear()
        if not releases:
            self._set_release_placeholder(loading=False)
        for rel in releases:
            self.release_combo.addItem(f"{rel.name} — {rel.asset_name} ({rel.human_size})")
        if releases and getattr(self.iso_manager, "last_fetch_from_cache", False):
            self.status_label.setText(t("step1.releases_from_cache"))
        self._update_action_buttons()

    @Slot(str)
    def _on_releases_failed(self, err: str) -> None:
        self._release_watchdog.stop()
        self._loading_releases = False
        self._set_release_placeholder(loading=False)
        self.status_label.setText(t("step3.status_error", error=err))
        self._update_action_buttons()

    def start_download(self) -> None:
        idx = self.release_combo.currentIndex()
        if not (0 <= idx < len(self._releases)):
            return
        release = self._releases[idx]
        self._busy = True
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._update_action_buttons()

        def _run() -> None:
            try:
                path, sha = self.iso_manager.download_iso(
                    release,
                    self.download_dir,
                    progress_cb=lambda p: self._bridge.progress_updated.emit(p),
                )
                self._bridge.download_finished.emit(str(path), sha)
            except Exception as exc:
                self._bridge.download_failed.emit(str(exc))

        threading.Thread(target=_run, daemon=True).start()

    @Slot(str, str)
    def _on_download_finished(self, path_str: str, sha: str) -> None:
        self._busy = False
        path = Path(path_str)
        self._selected_iso_path = path
        self._selected_iso_size = path.stat().st_size if path.exists() else 0
        self._selected_iso_sha256 = sha
        self.progress_bar.setValue(100)
        self.status_label.setText(t("step1.download_complete", path=path_str))
        self.retranslate_ui()
        self._update_action_buttons()
        if self._flash_after_download:
            self._flash_after_download = False
            self.confirm_and_flash()

    @Slot(str)
    def _on_download_failed(self, err: str) -> None:
        self._busy = False
        self._flash_after_download = False
        self.status_label.setText(t("step1.download_error", error=err))
        self._update_action_buttons()

    def browse_local_iso(self) -> None:
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            t("step1.mode_local"),
            str(Path.home()),
            t("dialog.file_filter"),
        )
        if not file_path:
            return
        self.set_local_iso(Path(file_path))

    def set_local_iso(self, iso_path: Path) -> None:
        size, digest = self.iso_manager.validate_local_iso(iso_path)
        self._selected_iso_path = iso_path
        self._selected_iso_size = size
        self._selected_iso_sha256 = digest
        self.retranslate_ui()
        self._update_action_buttons()

    def confirm_and_flash(self) -> None:
        drive = self.selected_drive()
        if not drive:
            return
        if not self._selected_iso_path:
            if self.radio_download.isChecked() and len(self._releases) > 0:
                self._flash_after_download = True
                self.start_download()
            return

        reply = QtWidgets.QMessageBox.warning(
            self,
            t("dialog.confirm_title"),
            t(
                "dialog.confirm_body",
                model=drive.model,
                device=drive.device_path,
                size=drive.human_size,
                iso=self._selected_iso_path.name,
            ),
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if reply != QtWidgets.QMessageBox.StandardButton.Yes:
            return

        self._busy = True
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.eject_btn.setEnabled(False)
        self._update_action_buttons()

        iso_path = self._selected_iso_path
        verify = bool(self.verify_checkbox.isChecked())

        def _run() -> None:
            try:
                res = self.flasher.flash_with_elevation(
                    iso_path=iso_path,
                    drive=drive,
                    verify=verify,
                    progress_cb=lambda p: self._bridge.progress_updated.emit(p),
                )
                self._bridge.flash_finished.emit(res)
            except Exception as exc:
                self._bridge.flash_failed.emit(str(exc))

        threading.Thread(target=_run, daemon=True).start()

    @Slot(object)
    def _on_progress_updated(self, progress: FlashProgress) -> None:
        if progress.stage == FlashStage.SYNCING:
            # fsync reports no progress: a busy bar beats a fake "100%".
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            # Device writes are buffered by the kernel, so the write loop reaches the
            # last byte long before the stick does. 100% is only shown on DONE.
            value = (
                min(progress.percent, 99)
                if progress.stage == FlashStage.WRITING
                else progress.percent
            )
            self.progress_bar.setValue(value)

        speed_str = f"{format_bytes(int(progress.speed_bps))}/s"
        if progress.stage == FlashStage.DOWNLOADING:
            self.status_label.setText(
                t("step3.status_downloading", percent=progress.percent, speed=speed_str)
            )
        elif progress.stage == FlashStage.UNMOUNTING:
            self.status_label.setText(t("step3.status_unmounting", device=progress.message))
        elif progress.stage == FlashStage.WRITING:
            self.status_label.setText(
                t("step3.status_writing", percent=progress.percent, speed=speed_str)
            )
        elif progress.stage == FlashStage.SYNCING:
            self.status_label.setText(t("step3.status_syncing"))
        elif progress.stage == FlashStage.VERIFYING_WRITE:
            self.status_label.setText(t("step3.status_verifying", percent=progress.percent))
        elif progress.stage == FlashStage.DONE:
            self.status_label.setText(t("step3.status_done"))

    @Slot(object)
    def _on_flash_finished(self, result: FlashResult) -> None:
        self._busy = False
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.status_label.setText(t("step3.status_done"))
        self._last_flashed_drive = self.selected_drive()
        self.eject_btn.setEnabled(self._last_flashed_drive is not None)
        self._update_action_buttons()
        QtWidgets.QMessageBox.information(self, t("dialog.success_title"), t("dialog.success_body"))

    @Slot(str)
    def _on_flash_failed(self, err: str) -> None:
        self._busy = False
        self.status_label.setText(t("step3.status_error", error=err))
        self._update_action_buttons()
        QtWidgets.QMessageBox.critical(self, t("dialog.error_title"), err)

    def eject_last_drive(self) -> None:
        if self._last_flashed_drive is None:
            return
        try:
            self.flasher.eject_drive(self._last_flashed_drive)
            self.eject_btn.setEnabled(False)
            self.refresh_drives()
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, t("dialog.error_title"), str(exc))

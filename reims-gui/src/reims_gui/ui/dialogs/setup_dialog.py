"""First-run setup window: connect to Wi-Fi and download the upstream stack.

The ISO cannot carry the ~1.5 GB ``reims-vgpu`` stack, so it ships a fallback
and the real one is fetched later. Until now that only happened through a
systemd unit at boot, with no Wi-Fi prompt and no progress: a machine without a
saved network waited 60 s, gave up, and the user was left running our bash
``reims-ctl`` (which never downloads the macOS recovery image).

This window does it in the open: list the Wi-Fi networks around, join one, and
download/install with a progress bar and the live log.
"""
from __future__ import annotations

import logging
from typing import List, Optional

from reims_gui.core import setup_assistant
from reims_gui.core.setup_assistant import WifiNetwork
from reims_gui.i18n.translator import t
from reims_gui.qt_compat import QT_BACKEND, QtCore, QtWidgets, Signal

QDialog = QtWidgets.QDialog
QVBoxLayout = QtWidgets.QVBoxLayout
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QPushButton = QtWidgets.QPushButton
QProgressBar = QtWidgets.QProgressBar
QTextEdit = QtWidgets.QTextEdit
QListWidget = QtWidgets.QListWidget
QLineEdit = QtWidgets.QLineEdit
QListWidgetItem = QtWidgets.QListWidgetItem
QFrame = QtWidgets.QFrame
QMessageBox = QtWidgets.QMessageBox

logger = logging.getLogger(__name__)


class SetupWorker(QtCore.QThread):
    """Runs the privileged download/install without freezing the window."""

    progress_signal = Signal(int)
    log_signal = Signal(str)
    finished_signal = Signal(bool, str)  # (ok, error code or "")

    def __init__(self, mock: bool = False, parent=None):
        super().__init__(parent)
        self.mock = mock

    def run(self):
        def on_progress(pct: int) -> None:
            if hasattr(self.progress_signal, "emit"):
                self.progress_signal.emit(pct)

        def on_log(line: str) -> None:
            if hasattr(self.log_signal, "emit"):
                self.log_signal.emit(line)

        try:
            result = setup_assistant.run_setup(on_progress=on_progress, on_log=on_log, mock=self.mock)
        except Exception as e:  # noqa: BLE001 - reported in the window
            logger.error("setup worker crashed: %s", e)
            result = setup_assistant.SetupResult(ok=False, log=str(e), error="failed")
        if hasattr(self.finished_signal, "emit"):
            self.finished_signal.emit(result.ok, result.error or "")


class WifiWorker(QtCore.QThread):
    """Scans for networks off the UI thread (nmcli can take seconds)."""

    done_signal = Signal(list)

    def __init__(self, mock: bool = False, parent=None):
        super().__init__(parent)
        self.mock = mock

    def run(self):
        try:
            networks = setup_assistant.list_wifi_networks(mock=self.mock)
        except Exception as e:  # noqa: BLE001
            logger.warning("wifi scan failed: %s", e)
            networks = []
        if hasattr(self.done_signal, "emit"):
            self.done_signal.emit(list(networks))


class WifiConnectWorker(QtCore.QThread):
    """Joins a network off the UI thread (WPA handshake can take seconds)."""

    done_signal = Signal(bool, str, str)  # (ok, ssid, message)

    def __init__(self, ssid: str, password: Optional[str], mock: bool = False, parent=None):
        super().__init__(parent)
        self.ssid = ssid
        self.password = password
        self.mock = mock

    def run(self):
        ok, message = setup_assistant.connect_wifi(self.ssid, self.password, mock=self.mock)
        if hasattr(self.done_signal, "emit"):
            self.done_signal.emit(ok, self.ssid, message)


class SetupDialog(QDialog):
    """Wi-Fi + download window shown when the upstream stack is missing."""

    install_finished = Signal(bool)

    def __init__(self, parent=None, mock: bool = False):
        super().__init__(parent)
        self.mock = mock
        self._wifi_worker: Optional[WifiWorker] = None
        self._connect_worker: Optional[WifiConnectWorker] = None
        self._setup_worker: Optional[SetupWorker] = None
        self._networks: List[WifiNetwork] = []
        self._installed = False
        self._reboot_required = False

        self.setWindowTitle(t("setup.title"))
        self.resize(640, 620)
        self.setMinimumSize(560, 520)
        self.setStyleSheet("background-color: #121418; color: #F1F5F9;")

        self._init_ui()
        self.refresh_wifi()

    # -- UI -----------------------------------------------------------------
    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(14)

        title = QLabel(t("setup.title"))
        title.setStyleSheet("font-size: 18px; font-weight: bold; color: #38BDF8;")
        layout.addWidget(title)

        desc = QLabel(t("setup.description"))
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #94A3B8; font-size: 13px;")
        layout.addWidget(desc)

        # 1) Internet
        net_box = QFrame()
        net_layout = QVBoxLayout(net_box)
        net_layout.setContentsMargins(0, 6, 0, 0)
        net_layout.setSpacing(8)

        net_header = QHBoxLayout()
        net_title = QLabel(t("setup.wifi.section"))
        net_title.setStyleSheet("font-weight: 700; color: #E2E8F0;")
        net_header.addWidget(net_title)
        net_header.addStretch()
        self.btn_rescan = QPushButton(t("setup.wifi.rescan"))
        self.btn_rescan.clicked.connect(self.refresh_wifi)
        net_header.addWidget(self.btn_rescan)
        net_layout.addLayout(net_header)

        self.list_wifi = QListWidget()
        self.list_wifi.setMinimumHeight(140)
        self.list_wifi.currentRowChanged.connect(self._on_network_selected)
        net_layout.addWidget(self.list_wifi)

        pass_row = QHBoxLayout()
        self.txt_password = QLineEdit()
        self.txt_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_password.setPlaceholderText(t("setup.wifi.password_placeholder"))
        self.txt_password.setEnabled(False)
        pass_row.addWidget(self.txt_password, 1)
        self.btn_toggle_password = QPushButton(t("setup.wifi.show_password"))
        self.btn_toggle_password.setCheckable(True)
        self.btn_toggle_password.setEnabled(False)
        self.btn_toggle_password.setToolTip(t("setup.wifi.show_password_tooltip"))
        self.btn_toggle_password.toggled.connect(self._toggle_password_visibility)
        pass_row.addWidget(self.btn_toggle_password)
        self.btn_connect = QPushButton(t("setup.wifi.connect"))
        self.btn_connect.clicked.connect(self._connect_selected)
        self.btn_connect.setEnabled(False)
        pass_row.addWidget(self.btn_connect)
        net_layout.addLayout(pass_row)

        self.lbl_net_status = QLabel(t("setup.wifi.checking"))
        self.lbl_net_status.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.lbl_net_status.setWordWrap(True)
        net_layout.addWidget(self.lbl_net_status)
        layout.addWidget(net_box)

        # 2) Download
        dl_box = QFrame()
        dl_layout = QVBoxLayout(dl_box)
        dl_layout.setContentsMargins(0, 6, 0, 0)
        dl_layout.setSpacing(8)

        dl_header = QHBoxLayout()
        dl_title = QLabel(t("setup.download.section"))
        dl_title.setStyleSheet("font-weight: 700; color: #E2E8F0;")
        dl_header.addWidget(dl_title)
        dl_header.addStretch()
        self.btn_install = QPushButton(t("setup.download.start"))
        self.btn_install.clicked.connect(self.start_install)
        dl_header.addWidget(self.btn_install)
        dl_layout.addLayout(dl_header)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        dl_layout.addWidget(self.progress)

        self.lbl_progress = QLabel(t("setup.download.idle"))
        self.lbl_progress.setStyleSheet("color: #94A3B8; font-size: 12px;")
        dl_layout.addWidget(self.lbl_progress)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(150)
        self.log_view.setStyleSheet(
            "background-color: #0B0F14; color: #CBD5E1; font-family: monospace; font-size: 11px;"
            "border: 1px solid #1E293B; border-radius: 6px;"
        )
        dl_layout.addWidget(self.log_view)
        layout.addWidget(dl_box)

        layout.addStretch()
        footer = QHBoxLayout()
        footer.addStretch()
        self.btn_close = QPushButton(t("setup.close"))
        self.btn_close.clicked.connect(self.reject)
        footer.addWidget(self.btn_close)
        layout.addLayout(footer)

    def _toggle_password_visibility(self, visible: bool) -> None:
        if hasattr(self.txt_password, "setEchoMode"):
            self.txt_password.setEchoMode(
                QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
            )
        if hasattr(self.btn_toggle_password, "setText"):
            self.btn_toggle_password.setText(
                t("setup.wifi.hide_password") if visible else t("setup.wifi.show_password")
            )

    # -- Wi-Fi --------------------------------------------------------------
    def refresh_wifi(self) -> None:
        self.lbl_net_status.setText(t("setup.wifi.checking"))
        if hasattr(self.btn_rescan, "setEnabled"):
            self.btn_rescan.setEnabled(False)
        self._wifi_worker = WifiWorker(mock=self.mock, parent=self)
        self._wifi_worker.done_signal.connect(self._on_wifi_scanned)
        self._wifi_worker.start()

    def _on_wifi_scanned(self, networks: List[WifiNetwork]) -> None:
        self._networks = list(networks)
        self.list_wifi.clear()
        for net in self._networks:
            bars = "▂▄▆█"[: max(1, min(4, round(net.signal / 25)))]
            lock = "🔒" if net.secured else "🔓"
            mark = "✓ " if net.in_use else ""
            item = QListWidgetItem(f"{mark}{net.ssid}   {bars}   {lock}")
            self.list_wifi.addItem(item)
        if hasattr(self.btn_rescan, "setEnabled"):
            self.btn_rescan.setEnabled(True)
        online = setup_assistant.is_online(mock=self.mock)
        if hasattr(self.btn_install, "setEnabled"):
            self.btn_install.setEnabled(online and not self._installed)
        if not self._networks:
            self.lbl_net_status.setText(t("setup.wifi.none"))
        elif online:
            self.lbl_net_status.setText(t("setup.wifi.online"))
        else:
            self.lbl_net_status.setText(t("setup.wifi.select"))

    def _on_network_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._networks):
            if hasattr(self.txt_password, "setEnabled"):
                self.txt_password.setEnabled(False)
            if hasattr(self.btn_toggle_password, "setEnabled"):
                self.btn_toggle_password.setEnabled(False)
            if hasattr(self.btn_connect, "setEnabled"):
                self.btn_connect.setEnabled(False)
            return
        net = self._networks[row]
        password_enabled = net.secured and not net.in_use
        if hasattr(self.txt_password, "setEnabled"):
            self.txt_password.setEnabled(password_enabled)
        if hasattr(self.btn_toggle_password, "setEnabled"):
            self.btn_toggle_password.setEnabled(password_enabled)
        if hasattr(self.btn_toggle_password, "setChecked"):
            self.btn_toggle_password.setChecked(False)
        if hasattr(self.txt_password, "setEchoMode"):
            self.txt_password.setEchoMode(QLineEdit.EchoMode.Password)
        if hasattr(self.txt_password, "setText"):
            self.txt_password.setText("")
        if hasattr(self.btn_connect, "setEnabled"):
            self.btn_connect.setEnabled(not net.in_use)

    def _connect_selected(self) -> None:
        row = self.list_wifi.currentRow()
        if row < 0 or row >= len(self._networks):
            return
        net = self._networks[row]
        password = self.txt_password.text() if net.secured else None
        if hasattr(self.btn_connect, "setEnabled"):
            self.btn_connect.setEnabled(False)
        self.lbl_net_status.setText(t("setup.wifi.connecting", ssid=net.ssid))
        self._connect_worker = WifiConnectWorker(net.ssid, password, mock=self.mock, parent=self)
        self._connect_worker.done_signal.connect(self._on_wifi_connected)
        self._connect_worker.start()

    def _on_wifi_connected(self, ok: bool, ssid: str, message: str) -> None:
        if hasattr(self.btn_connect, "setEnabled"):
            self.btn_connect.setEnabled(True)
        if ok:
            self.lbl_net_status.setText(t("setup.wifi.connected_starting", ssid=ssid))
            if hasattr(self.btn_install, "setEnabled"):
                self.btn_install.setEnabled(True)
            # Depois de conectar, o download começa sozinho: sem o stack
            # upstream o Reims não baixa a recuperação do macOS nem inicia VMs.
            self.start_install()
        else:
            self.lbl_net_status.setText(t("setup.wifi.failed", message=message[-300:]))

    # -- Download -----------------------------------------------------------
    def start_install(self) -> None:
        if self._setup_worker is not None and self._setup_worker.isRunning():
            return
        if hasattr(self.btn_install, "setEnabled"):
            self.btn_install.setEnabled(False)
        if hasattr(self.progress, "setValue"):
            self.progress.setValue(0)
        if hasattr(self.log_view, "clear"):
            self.log_view.clear()
        self.lbl_progress.setText(t("setup.download.running"))

        self._setup_worker = SetupWorker(mock=self.mock, parent=self)
        self._setup_worker.progress_signal.connect(self._on_progress)
        self._setup_worker.log_signal.connect(self._append_log)
        self._setup_worker.finished_signal.connect(self._on_finished)
        self._setup_worker.start()

    def _on_progress(self, pct: int) -> None:
        if hasattr(self.progress, "setValue"):
            self.progress.setValue(int(pct))
        self.lbl_progress.setText(t("setup.download.progress", pct=int(pct)))

    def _append_log(self, line: str) -> None:
        if hasattr(self.log_view, "append"):
            self.log_view.append(line)
        if setup_assistant.line_requires_reboot(line):
            self._reboot_required = True

    def _on_finished(self, ok: bool, error: str) -> None:
        if hasattr(self.btn_install, "setEnabled"):
            self.btn_install.setEnabled(not ok and setup_assistant.is_online(mock=self.mock))
        if ok:
            self._installed = True
            if hasattr(self.install_finished, "emit"):
                self.install_finished.emit(True)
            if hasattr(self.progress, "setValue"):
                self.progress.setValue(100)
            if self._reboot_required:
                self.lbl_progress.setText(t("setup.download.done_reboot"))
                self._ask_reboot()
            else:
                self.lbl_progress.setText(t("setup.download.done"))
            self.btn_close.setText(t("setup.finish"))
        else:
            key = {
                "no_privilege": "setup.error.no_privilege",
                "no_script": "setup.error.no_script",
            }.get(error, "setup.error.failed")
            self.lbl_progress.setText(t(key))

    def _ask_reboot(self) -> None:
        """Avisa que o kernel/driver NVIDIA só vale depois de reiniciar."""
        buttons = QMessageBox.StandardButton.Yes
        if QT_BACKEND != "MockQt":
            buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        answer = QMessageBox.question(
            self,
            t("setup.reboot.title"),
            t("setup.reboot.message"),
            buttons,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            if setup_assistant.reboot_system(mock=self.mock):
                return
            QMessageBox.warning(
                self,
                t("setup.reboot.title"),
                t("setup.reboot.failed"),
            )
        self.lbl_progress.setText(t("setup.reboot.later"))

    def reject(self) -> None:
        """Avisa antes de fechar sem instalar: sem o stack o Reims não funciona."""
        if not self._installed:
            running = bool(self._setup_worker is not None and self._setup_worker.isRunning())
            key = "setup.confirm_close_running" if running else "setup.confirm_close"
            buttons = QMessageBox.StandardButton.Yes
            if QT_BACKEND != "MockQt":
                buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            answer = QMessageBox.question(
                self,
                t("setup.confirm_close_title"),
                t(key),
                buttons,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        if hasattr(super(), "reject"):
            super().reject()

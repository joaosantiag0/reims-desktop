from __future__ import annotations
import logging
from typing import Any, Dict, List, Optional

from reims_gui.qt_compat import QtWidgets
QDialog = QtWidgets.QDialog
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QListWidget = QtWidgets.QListWidget
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QVBoxLayout = QtWidgets.QVBoxLayout

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.i18n.translator import t

logger = logging.getLogger(__name__)


class DownloadsDialog(QDialog):
    """Manage cached macOS installers / IPSWs via `reims-ctl downloads`."""

    def __init__(self, client: ReimsCtlClient, parent=None):
        super().__init__(parent)
        self.client = client
        self._items: List[Dict[str, Any]] = []
        self.setWindowTitle(t("downloads.title"))
        self.setMinimumWidth(460)
        self.resize(500, 340)
        self._init_ui()
        self._reload()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        title = QLabel(t("downloads.title"))
        title.setStyleSheet("font-size: 15px; font-weight: 700; color: #FFFFFF;")
        root.addWidget(title)

        desc = QLabel(t("downloads.description"))
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 11px; color: #94A3B8;")
        root.addWidget(desc)

        self.list_downloads = QListWidget()
        root.addWidget(self.list_downloads)

        row = QHBoxLayout()
        self.btn_delete = QPushButton(t("downloads.btn_delete"))
        self.btn_delete.clicked.connect(self._handle_delete)
        row.addWidget(self.btn_delete)
        self.btn_refresh = QPushButton(t("downloads.btn_refresh"))
        self.btn_refresh.clicked.connect(self._reload)
        row.addWidget(self.btn_refresh)
        row.addStretch()
        self.btn_close = QPushButton(t("common.close"))
        self.btn_close.clicked.connect(self.accept)
        row.addWidget(self.btn_close)
        root.addLayout(row)

    def _reload(self) -> None:
        try:
            self._items = list(self.client.list_downloads())
        except Exception as e:
            self._items = []
            logger.debug("Could not list downloads: %s", e)
        self.list_downloads.clear()
        if not self._items:
            self.list_downloads.addItem(t("downloads.empty"))
            return
        for item in self._items:
            name = str(item.get("name", ""))
            size = str(item.get("size", ""))
            what = str(item.get("what", ""))
            label = name
            if size:
                label += f" — {size}"
            if what:
                label += f" ({what})"
            self.list_downloads.addItem(label)

    def _selected_item(self) -> Optional[Dict[str, Any]]:
        if not self._items:
            return None
        try:
            idx = int(self.list_downloads.currentRow())
        except Exception:
            idx = 0
        if 0 <= idx < len(self._items):
            return self._items[idx]
        return self._items[0]

    def _handle_delete(self) -> None:
        item = self._selected_item()
        if not item:
            return
        name = str(item.get("name", ""))
        if not name:
            return
        try:
            self.client.delete_download(name)
        except Exception as e:
            QMessageBox.warning(self, t("downloads.title"), str(e))
        self._reload()

from __future__ import annotations
import logging
from typing import Callable, Dict, List, Optional

from reims_gui.qt_compat import Qt, QtWidgets
QDialog = QtWidgets.QDialog
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QLineEdit = QtWidgets.QLineEdit
QListWidget = QtWidgets.QListWidget
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QVBoxLayout = QtWidgets.QVBoxLayout

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.i18n.translator import t

logger = logging.getLogger(__name__)


class SnapshotsDialog(QDialog):
    """List, create, restore and delete snapshots via `reims-ctl snapshot`."""

    def __init__(
        self,
        vm_name: str,
        client: ReimsCtlClient,
        parent=None,
    ):
        super().__init__(parent)
        self.vm_name = vm_name
        self.client = client
        self._snapshots: List[Dict[str, str]] = []
        self._busy = False
        self.setWindowTitle(t("snapshots.title", name=vm_name))
        self.setMinimumWidth(480)
        self.resize(520, 380)
        self._init_ui()
        self._reload()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        title = QLabel(t("snapshots.title", name=self.vm_name))
        title.setStyleSheet("font-size: 15px; font-weight: 700; color: #FFFFFF;")
        root.addWidget(title)

        desc = QLabel(t("snapshots.description"))
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 11px; color: #94A3B8;")
        root.addWidget(desc)

        self.list_snapshots = QListWidget()
        root.addWidget(self.list_snapshots)

        name_row = QHBoxLayout()
        self.txt_snapshot_name = QLineEdit()
        self.txt_snapshot_name.setPlaceholderText(t("snapshots.name_placeholder"))
        name_row.addWidget(self.txt_snapshot_name)
        self.btn_create = QPushButton(t("snapshots.btn_create"))
        self.btn_create.clicked.connect(self._handle_create)
        name_row.addWidget(self.btn_create)
        root.addLayout(name_row)

        action_row = QHBoxLayout()
        self.btn_restore = QPushButton(t("snapshots.btn_restore"))
        self.btn_restore.clicked.connect(self._handle_restore)
        action_row.addWidget(self.btn_restore)
        self.btn_delete = QPushButton(t("snapshots.btn_delete"))
        self.btn_delete.clicked.connect(self._handle_delete)
        action_row.addWidget(self.btn_delete)
        self.btn_refresh = QPushButton(t("snapshots.btn_refresh"))
        self.btn_refresh.clicked.connect(self._reload)
        action_row.addWidget(self.btn_refresh)
        action_row.addStretch()
        self.btn_close = QPushButton(t("common.close"))
        self.btn_close.clicked.connect(self.accept)
        action_row.addWidget(self.btn_close)
        root.addLayout(action_row)

    def _populate_list(self) -> None:
        self.list_snapshots.clear()
        if not self._snapshots:
            self.list_snapshots.addItem(t("snapshots.empty"))
            return
        for snap in self._snapshots:
            taken = snap.get("taken", "")
            space = snap.get("space", "")
            label = snap.get("name", "")
            if taken:
                label += f" — {taken}"
            if space:
                label += f" ({space})"
            self.list_snapshots.addItem(label)

    def _reload(self) -> None:
        try:
            self._snapshots = list(self.client.list_snapshots(self.vm_name))
        except Exception as e:
            self._snapshots = []
            logger.debug("Could not list snapshots: %s", e)
        self._populate_list()

    def _selected_snapshot(self) -> Optional[Dict[str, str]]:
        if not self._snapshots:
            return None
        try:
            idx = int(self.list_snapshots.currentRow())
        except Exception:
            idx = 0
        if 0 <= idx < len(self._snapshots):
            return self._snapshots[idx]
        return self._snapshots[0]

    def _run(self, action: Callable[[], str], title_key: str) -> None:
        try:
            msg = action()
            QMessageBox.information(self, t("snapshots.title", name=self.vm_name), msg or "OK")
        except Exception as e:
            QMessageBox.warning(self, t(title_key), str(e))
        self._reload()

    def _handle_create(self) -> None:
        name = (self.txt_snapshot_name.text() or "").strip()
        def _take() -> str:
            msg = self.client.create_snapshot(self.vm_name, name or None)
            if hasattr(self.txt_snapshot_name, "setText"):
                self.txt_snapshot_name.setText("")
            return msg
        self._run(_take, "snapshots.title")

    def _handle_restore(self) -> None:
        snap = self._selected_snapshot()
        if not snap:
            return
        snap_name = str(snap.get("name") or "")
        if not snap_name:
            return
        confirm = QMessageBox.question(
            self,
            t("snapshots.restore_title"),
            t("snapshots.restore_confirm", name=self.vm_name, snapshot=snap_name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self._run(
            lambda: self.client.restore_snapshot(self.vm_name, snap_name),
            "snapshots.restore_title",
        )

    def _handle_delete(self) -> None:
        snap = self._selected_snapshot()
        if not snap:
            return
        snap_name = str(snap.get("name") or "")
        if not snap_name:
            return
        confirm = QMessageBox.question(
            self,
            t("snapshots.delete_title"),
            t("snapshots.delete_confirm", name=self.vm_name, snapshot=snap_name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self._run(
            lambda: self.client.delete_snapshot(self.vm_name, snap_name),
            "snapshots.delete_title",
        )

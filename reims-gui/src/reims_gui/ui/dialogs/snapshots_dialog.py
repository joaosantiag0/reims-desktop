from __future__ import annotations
import logging
from typing import Any, Callable, Dict, List, Optional

from reims_gui.qt_compat import Qt, QtWidgets
QDialog = QtWidgets.QDialog
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QLineEdit = QtWidgets.QLineEdit
QListWidget = QtWidgets.QListWidget
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QTabWidget = QtWidgets.QTabWidget
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.i18n.translator import t

logger = logging.getLogger(__name__)


class SnapshotsDialog(QDialog):
    """List, create, restore and delete snapshots and full backups."""

    def __init__(
        self,
        vm_name: str,
        client: ReimsCtlClient,
        parent=None,
    ):
        super().__init__(parent)
        self.vm_name = vm_name
        self.client = client
        self._snapshots: List[Dict[str, Any]] = []
        self._backups: List[Dict[str, Any]] = []
        self._busy = False
        self.setWindowTitle(t("snapshots.title", name=vm_name))
        self.setMinimumWidth(560)
        self.resize(640, 460)
        self._init_ui()
        self._reload()
        self._reload_backups()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        title = QLabel(t("snapshots.title", name=self.vm_name))
        title.setStyleSheet("font-size: 15px; font-weight: 700; color: #FFFFFF;")
        root.addWidget(title)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_snapshots_tab(), t("snapshots.tab_snapshots"))
        self.tabs.addTab(self._build_backups_tab(), t("snapshots.tab_backups"))
        root.addWidget(self.tabs, 1)

        close_row = QHBoxLayout()
        close_row.addStretch()
        self.btn_close = QPushButton(t("common.close"))
        self.btn_close.clicked.connect(self.accept)
        close_row.addWidget(self.btn_close)
        root.addLayout(close_row)

    def _build_snapshots_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(10)

        desc = QLabel(t("snapshots.description"))
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 11px; color: #94A3B8;")
        layout.addWidget(desc)

        self.list_snapshots = QListWidget()
        layout.addWidget(self.list_snapshots, 1)

        name_row = QHBoxLayout()
        self.txt_snapshot_name = QLineEdit()
        self.txt_snapshot_name.setPlaceholderText(t("snapshots.name_placeholder"))
        name_row.addWidget(self.txt_snapshot_name)
        self.btn_create = QPushButton(t("snapshots.btn_create"))
        self.btn_create.clicked.connect(self._handle_create)
        name_row.addWidget(self.btn_create)
        layout.addLayout(name_row)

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
        layout.addLayout(action_row)
        return tab

    def _build_backups_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(10, 12, 10, 10)
        layout.setSpacing(10)

        desc = QLabel(t("snapshots.backups_description"))
        desc.setWordWrap(True)
        desc.setStyleSheet("font-size: 11px; color: #94A3B8;")
        layout.addWidget(desc)

        self.list_backups = QListWidget()
        layout.addWidget(self.list_backups, 1)

        label_row = QHBoxLayout()
        self.txt_backup_label = QLineEdit()
        self.txt_backup_label.setPlaceholderText(t("snapshots.backup_label_placeholder"))
        label_row.addWidget(self.txt_backup_label)
        self.btn_create_backup = QPushButton(t("snapshots.btn_create_backup"))
        self.btn_create_backup.clicked.connect(self._handle_create_backup)
        label_row.addWidget(self.btn_create_backup)
        layout.addLayout(label_row)

        action_row = QHBoxLayout()
        self.btn_restore_backup = QPushButton(t("snapshots.btn_restore"))
        self.btn_restore_backup.clicked.connect(self._handle_restore_backup)
        action_row.addWidget(self.btn_restore_backup)
        self.btn_delete_backup = QPushButton(t("snapshots.btn_delete"))
        self.btn_delete_backup.clicked.connect(self._handle_delete_backup)
        action_row.addWidget(self.btn_delete_backup)
        self.btn_refresh_backups = QPushButton(t("snapshots.btn_refresh"))
        self.btn_refresh_backups.clicked.connect(self._reload_backups)
        action_row.addWidget(self.btn_refresh_backups)
        action_row.addStretch()
        layout.addLayout(action_row)
        return tab

    def _populate_list(self) -> None:
        self.list_snapshots.clear()
        if not self._snapshots:
            self.list_snapshots.addItem(t("snapshots.empty"))
            return
        for snap in self._snapshots:
            taken = snap.get("taken", "") or snap.get("created_at", "")
            space = snap.get("space", "")
            label = snap.get("name", "")
            if taken:
                label += f" — {taken}"
            if space:
                label += f" ({space})"
            self.list_snapshots.addItem(label)

    def _populate_backups(self) -> None:
        self.list_backups.clear()
        if not self._backups:
            self.list_backups.addItem(t("snapshots.backups_empty"))
            return
        for backup in self._backups:
            label = str(backup.get("label") or backup.get("id") or "")
            created = str(backup.get("created_at") or "")
            size = backup.get("size_gb")
            line = label
            if created:
                line += f" — {created}"
            if size is not None:
                line += f" ({size} GB)"
            self.list_backups.addItem(line)

    def _reload(self) -> None:
        try:
            self._snapshots = list(self.client.list_snapshots(self.vm_name))
        except Exception as e:
            self._snapshots = []
            logger.debug("Could not list snapshots: %s", e)
        self._populate_list()

    def _reload_backups(self) -> None:
        try:
            self._backups = list(self.client.list_backups(self.vm_name))
        except Exception as e:
            self._backups = []
            logger.debug("Could not list backups: %s", e)
        self._populate_backups()

    def _selected_snapshot(self) -> Optional[Dict[str, Any]]:
        if not self._snapshots:
            return None
        try:
            idx = int(self.list_snapshots.currentRow())
        except Exception:
            idx = 0
        if 0 <= idx < len(self._snapshots):
            return self._snapshots[idx]
        return self._snapshots[0]

    def _selected_backup(self) -> Optional[Dict[str, Any]]:
        if not self._backups:
            return None
        try:
            idx = int(self.list_backups.currentRow())
        except Exception:
            idx = 0
        if 0 <= idx < len(self._backups):
            return self._backups[idx]
        return self._backups[0]

    def _run(self, action: Callable[[], str], title_key: str) -> None:
        try:
            msg = action()
            QMessageBox.information(self, t(title_key), msg or "OK")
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

    def _handle_create_backup(self) -> None:
        label = (self.txt_backup_label.text() or "").strip()
        try:
            created = self.client.create_backup(self.vm_name, label)
            if hasattr(self.txt_backup_label, "setText"):
                self.txt_backup_label.setText("")
            QMessageBox.information(
                self,
                t("snapshots.backup_title"),
                t("snapshots.backup_created", label=created.get("label", label), path=created.get("path", "")),
            )
        except Exception as e:
            QMessageBox.warning(self, t("snapshots.backup_title"), str(e))
        self._reload_backups()

    def _handle_restore_backup(self) -> None:
        backup = self._selected_backup()
        if not backup:
            return
        backup_id = str(backup.get("id") or "")
        if not backup_id:
            return
        label = str(backup.get("label") or backup_id)
        confirm = QMessageBox.question(
            self,
            t("snapshots.restore_title"),
            t("snapshots.backup_restore_confirm", name=self.vm_name, backup=label),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            self.client.restore_backup(self.vm_name, backup_id)
            QMessageBox.information(
                self,
                t("snapshots.restore_title"),
                t("snapshots.backup_restored", name=self.vm_name, backup=label),
            )
        except Exception as e:
            QMessageBox.warning(self, t("snapshots.restore_title"), str(e))
        self._reload_backups()

    def _handle_delete_backup(self) -> None:
        backup = self._selected_backup()
        if not backup:
            return
        backup_id = str(backup.get("id") or "")
        if not backup_id:
            return
        label = str(backup.get("label") or backup_id)
        confirm = QMessageBox.question(
            self,
            t("snapshots.delete_title"),
            t("snapshots.backup_delete_confirm", name=self.vm_name, backup=label),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            self.client.delete_backup(self.vm_name, backup_id)
        except Exception as e:
            QMessageBox.warning(self, t("snapshots.delete_title"), str(e))
        self._reload_backups()

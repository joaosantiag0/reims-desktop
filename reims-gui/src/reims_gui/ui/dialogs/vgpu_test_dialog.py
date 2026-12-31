"""Dialog to test several reims-vgpu versions against a Golden Gate VM."""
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
QSpinBox = QtWidgets.QSpinBox
QTextEdit = QtWidgets.QTextEdit
QVBoxLayout = QtWidgets.QVBoxLayout

from reims_gui.i18n.translator import t

logger = logging.getLogger(__name__)


class VgpuTestDialog(QDialog):
    """Select candidate versions, boot them headless, and pin the winner."""

    def __init__(self, vm_name: str, client: Any, parent=None):
        super().__init__(parent)
        self.vm_name = vm_name
        self.client = client
        self.versions: List[Dict[str, Any]] = []
        self.report: Optional[Dict[str, Any]] = None
        self.setWindowTitle(t("vgpu.test.title", name=vm_name))
        self.setMinimumWidth(620)
        self.resize(680, 560)
        self._init_ui()
        self._reload_versions()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.addWidget(QLabel(t("vgpu.test.hint")))

        self.list_versions = QListWidget()
        root.addWidget(self.list_versions, 1)

        wait_row = QHBoxLayout()
        wait_row.addWidget(QLabel(t("vgpu.test.boot_wait")))
        self.spin_wait = QSpinBox()
        self.spin_wait.setRange(0, 300)
        self.spin_wait.setValue(25)
        self.spin_wait.setSuffix(" s")
        wait_row.addWidget(self.spin_wait)
        wait_row.addStretch()
        root.addLayout(wait_row)

        self.txt_results = QTextEdit()
        self.txt_results.setReadOnly(True)
        self.txt_results.setMaximumHeight(150)
        root.addWidget(self.txt_results)

        buttons = QHBoxLayout()
        self.btn_run = QPushButton(t("vgpu.test.btn_run"))
        self.btn_run.clicked.connect(self._handle_run)
        buttons.addWidget(self.btn_run)

        self.btn_pin_best = QPushButton(t("vgpu.test.btn_pin_best"))
        self.btn_pin_best.setEnabled(False)
        self.btn_pin_best.clicked.connect(self._handle_pin_best)
        buttons.addWidget(self.btn_pin_best)

        self.btn_default = QPushButton(t("vgpu.test.btn_set_default"))
        self.btn_default.setEnabled(False)
        self.btn_default.clicked.connect(self._handle_set_default)
        buttons.addWidget(self.btn_default)

        buttons.addStretch()
        self.btn_close = QPushButton(t("common.close"))
        self.btn_close.clicked.connect(self.accept)
        buttons.addWidget(self.btn_close)
        root.addLayout(buttons)

    def _reload_versions(self) -> None:
        try:
            self.versions = list(self.client.list_vgpu_versions())
        except Exception as exc:
            logger.warning("Could not list reims-vgpu versions: %s", exc)
            self.versions = []
        current = None
        try:
            current = self.client.get_vm_vgpu_version(self.vm_name)
        except Exception:
            current = None
        list_widget = self.list_versions
        try:
            list_widget.clear()
        except Exception:
            pass
        for version in self.versions:
            vid = str(version.get("id") or "")
            label = str(version.get("label") or vid)
            text = f"{label} ({vid})" if label != vid else vid
            try:
                list_widget.addItem(text)
                item = list_widget.item(list_widget.count() - 1)
                item.setFlags(item.flags() | 0x10)  # ItemIsUserCheckable
                checked = (current == vid) if current else (vid != "system")
                item.setCheckState(2 if checked else 0)  # Qt.Checked / Unchecked
            except Exception:
                logger.debug("Mock Qt list item setup skipped")

    def _selected_ids(self) -> List[str]:
        selected: List[str] = []
        for index, version in enumerate(self.versions):
            vid = str(version.get("id") or "")
            try:
                item = self.list_versions.item(index)
                checked = int(item.checkState()) == 2
            except Exception:
                checked = bool(vid)
            if checked and vid:
                selected.append(vid)
        return selected

    def _handle_run(self) -> None:
        versions = self._selected_ids()
        if not versions:
            QMessageBox.warning(self, t("vgpu.test.title", name=self.vm_name), t("vgpu.test.no_versions"))
            return
        self.btn_run.setEnabled(False)
        self.txt_results.setPlainText(t("vgpu.test.running"))
        try:
            report = self.client.test_golden_gate_versions(
                self.vm_name,
                versions,
                boot_wait=float(self.spin_wait.value()),
                headless=True,
                pin_best=False,
            )
            self.report = report
            lines: List[str] = []
            for result in report.get("results", []):
                status = "OK" if result.get("ok") else "FAIL"
                lines.append(f"{result.get('version')}: {status} - {result.get('detail', '')}")
            winner = report.get("winner")
            if winner:
                lines.append("")
                lines.append(t("vgpu.test.winner", version=winner))
            if report.get("report_path"):
                lines.append(t("vgpu.test.report_path", path=report["report_path"]))
            self.txt_results.setPlainText("\n".join(lines))
            self.btn_pin_best.setEnabled(bool(winner))
            self.btn_default.setEnabled(bool(winner))
        except Exception as exc:
            self.txt_results.setPlainText(str(exc))
            QMessageBox.warning(self, t("vgpu.test.title", name=self.vm_name), str(exc))
        finally:
            self.btn_run.setEnabled(True)

    def _winner(self) -> Optional[str]:
        if not self.report:
            return None
        winner = self.report.get("winner")
        return str(winner) if winner else None

    def _handle_pin_best(self) -> None:
        winner = self._winner()
        if not winner:
            return
        try:
            self.client.set_vm_vgpu_version(self.vm_name, winner)
            QMessageBox.information(
                self,
                t("vgpu.test.title", name=self.vm_name),
                t("vgpu.test.pinned", version=winner, name=self.vm_name),
            )
        except Exception as exc:
            QMessageBox.warning(self, t("vgpu.test.title", name=self.vm_name), str(exc))

    def _handle_set_default(self) -> None:
        winner = self._winner()
        if not winner:
            return
        try:
            self.client.set_golden_gate_default_version(winner)
            QMessageBox.information(
                self,
                t("vgpu.test.title", name=self.vm_name),
                t("vgpu.test.default_set", version=winner),
            )
        except Exception as exc:
            QMessageBox.warning(self, t("vgpu.test.title", name=self.vm_name), str(exc))

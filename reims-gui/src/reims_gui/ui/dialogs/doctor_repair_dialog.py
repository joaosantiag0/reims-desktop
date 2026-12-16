"""Diálogo de diagnóstico do host com botão "Consertar" acionável."""
from __future__ import annotations

import logging
import os
from typing import List, Optional

from reims_gui.core.doctor_repair import (
    RepairResult,
    build_repair_script,
    failing_items,
    unfixable_items,
)
from reims_gui.core.models import DoctorHealth
from reims_gui.i18n.translator import t
from reims_gui.qt_compat import QT_BACKEND, QtCore, QtWidgets, Signal

QDialog = QtWidgets.QDialog
QVBoxLayout = QtWidgets.QVBoxLayout
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QPushButton = QtWidgets.QPushButton
QTextEdit = QtWidgets.QTextEdit

logger = logging.getLogger(__name__)


class DoctorRepairWorker(QtCore.QThread):
    """Roda o reparo em segundo plano (pkexec pode abrir um diálogo de senha)."""

    finished_signal = Signal(bool, str, str)  # (ok, log, error_code)

    def __init__(self, health: DoctorHealth, parent=None):
        super().__init__(parent)
        self.health = health

    def run(self):
        from reims_gui.core.doctor_repair import run_doctor_repair

        try:
            result: RepairResult = run_doctor_repair(self.health)
            ok, log, error = result.ok, result.log, result.error or ""
        except Exception as e:  # noqa: BLE001 - mostra ao usuário
            logger.error("Exceção no reparo do host: %s", e)
            ok, log, error = False, str(e), "failed"
        if hasattr(self.finished_signal, "emit"):
            self.finished_signal.emit(ok, log, error)


class DoctorRepairDialog(QDialog):
    """Mostra os itens que falharam e oferece "Consertar" em vez de pedir
    ao usuário para rodar o comando manualmente."""

    def __init__(self, health: DoctorHealth, parent=None):
        super().__init__(parent)
        self.health = health
        self.repaired = False
        self.reboot_needed = False
        self._worker: Optional[DoctorRepairWorker] = None

        self.setWindowTitle(t("doctor.warning_title"))
        self.resize(560, 420)
        self.setMinimumSize(480, 360)
        self.setStyleSheet("background-color: #121418; color: #F1F5F9;")

        self._failing = failing_items(health)
        self._unfixable = unfixable_items(health)
        self._init_ui()

    # ------------------------------------------------------------------ UI
    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(12)

        self.lbl_title = QLabel(t("doctor.warning_title"))
        self.lbl_title.setStyleSheet("font-size: 17px; font-weight: 700; color: #F87171;")
        layout.addWidget(self.lbl_title)

        body = t("doctor.warning_body", items=self._format_items())
        self.lbl_body = QLabel(body)
        self.lbl_body.setWordWrap(True)
        self.lbl_body.setStyleSheet("font-size: 13px; color: #CBD5E1;")
        layout.addWidget(self.lbl_body)

        self.lbl_status = QLabel()
        self.lbl_status.setStyleSheet("font-size: 13px; color: #94A3B8;")
        layout.addWidget(self.lbl_status)

        self.txt_log = QTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setVisible(False)
        self.txt_log.setStyleSheet(
            "background-color: #0B0F17; color: #38BDF8; border: 1px solid #1E293B; "
            "border-radius: 6px; padding: 8px; font-family: monospace; font-size: 12px;"
        )
        layout.addWidget(self.txt_log)

        layout.addStretch()

        btn_row = QHBoxLayout()
        btn_row.addStretch()

        self.btn_close = QPushButton(t("doctor.fix.close"))
        self.btn_close.setStyleSheet(
            "background-color: #1E293B; color: #E2E8F0; border: 1px solid #334155; "
            "border-radius: 6px; padding: 8px 16px; font-weight: 500;"
        )
        self.btn_close.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_close)

        self.btn_fix = QPushButton(t("doctor.fix.action"))
        self.btn_fix.setStyleSheet(
            "background-color: #2563EB; color: white; font-weight: bold; "
            "border-radius: 6px; padding: 8px 20px; border: none;"
        )
        self.btn_fix.clicked.connect(self._on_fix_clicked)
        btn_row.addWidget(self.btn_fix)

        layout.addLayout(btn_row)
        self._update_availability()

    def _format_items(self) -> str:
        lines: List[str] = []
        for key in self._failing:
            entry = f"• {t(f'doctor.{key}')}"
            entry += f"\n  {t(f'doctor.hint.{key}')}"
            lines.append(entry)
        return "\n\n".join(lines)

    def _update_availability(self) -> None:
        """Esconde/esmalta o botão quando não há nada que o script resolva."""
        fixable = [k for k in self._failing if k not in self._unfixable]
        if hasattr(self.btn_fix, "setVisible"):
            self.btn_fix.setVisible(bool(fixable))
        if not fixable and self._unfixable:
            if hasattr(self.lbl_status, "setText"):
                self.lbl_status.setText(t("doctor.fix.manual_only"))

    # --------------------------------------------------------------- actions

    def _on_fix_clicked(self) -> None:
        if hasattr(self.btn_fix, "setEnabled"):
            self.btn_fix.setEnabled(False)
        if hasattr(self.btn_close, "setEnabled"):
            self.btn_close.setEnabled(False)
        if hasattr(self.lbl_status, "setText"):
            self.lbl_status.setText(t("doctor.fix.running"))
        if hasattr(self.txt_log, "setVisible"):
            self.txt_log.setVisible(True)
        if hasattr(self.txt_log, "append"):
            self.txt_log.append(build_repair_script(self.health))

        if QT_BACKEND == "MockQt" or os.environ.get("REIMS_GUI_TEST_MODE"):
            # Sem event loop de threads: aplica o resultado direto.
            from reims_gui.core.doctor_repair import run_doctor_repair

            result = run_doctor_repair(self.health, mock=True)
            self._on_finished(result.ok, result.log, result.error or "")
            return

        self._worker = DoctorRepairWorker(self.health, parent=self)
        self._worker.finished_signal.connect(self._on_finished)
        self._worker.start()

    def _on_finished(self, ok: bool, log: str, error: str) -> None:
        self._worker = None
        if hasattr(self.btn_close, "setEnabled"):
            self.btn_close.setEnabled(True)
        if hasattr(self.btn_close, "setText"):
            self.btn_close.setText(t("doctor.fix.close"))

        if hasattr(self.txt_log, "setVisible") and log:
            self.txt_log.setVisible(True)
            if hasattr(self.txt_log, "append"):
                self.txt_log.append(log)

        if ok:
            self.repaired = True
            # Instalar um kernel só vale depois de reiniciar: avisa em vez de
            # fechar silenciosamente como se tudo já estivesse resolvido.
            self.reboot_needed = not self.health.kernel_ok or not self.health.vulkan_ok
            if hasattr(self.lbl_status, "setText"):
                if self.reboot_needed:
                    self.lbl_status.setText(t("doctor.fix.reboot_needed"))
                else:
                    self.lbl_status.setText(t("doctor.fix.done"))
                self.lbl_status.setStyleSheet("font-size: 13px; font-weight: 600; color: #34D399;")
            if self.reboot_needed:
                # Deixa a mensagem visível; o usuário fecha quando quiser.
                if hasattr(self.btn_fix, "setVisible"):
                    self.btn_fix.setVisible(False)
                return
            # O reparo já foi aplicado: fechar e deixar a janela reavaliar.
            self.accept()
            return

        if hasattr(self.lbl_status, "setStyleSheet"):
            self.lbl_status.setStyleSheet("font-size: 13px; font-weight: 600; color: #F87171;")
        if hasattr(self.lbl_status, "setText"):
            if error == "no_privilege":
                self.lbl_status.setText(t("doctor.fix.no_privilege"))
            else:
                self.lbl_status.setText(t("doctor.fix.failed"))
        if hasattr(self.btn_fix, "setEnabled"):
            self.btn_fix.setEnabled(True)

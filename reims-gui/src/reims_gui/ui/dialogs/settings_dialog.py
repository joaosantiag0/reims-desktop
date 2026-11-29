from __future__ import annotations

import logging
from typing import Callable, Optional

from reims_gui.core.prefs import (
    PROTECTED_VM_SERVICES,
    VM_STOPPABLE_SERVICES,
    get_keep_services,
    set_keep_services,
)
from reims_gui.core.updater import SystemUpdater
from reims_gui.i18n.translator import Translator, t
from reims_gui.qt_compat import QtCore, QtWidgets
from reims_gui.ui.dialogs.power_settings_dialog import PowerSettingsDialog
from reims_gui.ui.dialogs.update_dialog import UpdateDialog
from reims_gui.ui.dialogs.web_security_dialog import WebSecurityDialog

logger = logging.getLogger(__name__)


class SettingsDialog(QtWidgets.QDialog):
    """Unified settings dialog for general, power, and web interface preferences."""

    def __init__(
        self,
        *,
        mock: bool = False,
        updater: Optional[SystemUpdater] = None,
        on_refresh: Optional[Callable[[], None]] = None,
        parent: Optional[QtWidgets.QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.mock = mock
        self.updater = updater or SystemUpdater()
        self.on_refresh = on_refresh
        self.translator = Translator.get_instance()

        self.setWindowTitle(t("settings.dialog.title"))
        self.setMinimumWidth(480)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(12)

        self.tabs = QtWidgets.QTabWidget()

        # --- Tab 1: General ---
        general_tab = QtWidgets.QWidget()
        general_layout = QtWidgets.QVBoxLayout(general_tab)
        general_layout.setSpacing(12)

        # Language group
        self.grp_lang = QtWidgets.QGroupBox(t("settings.dialog.language_group"))
        lang_layout = QtWidgets.QVBoxLayout(self.grp_lang)
        self.cmb_lang = QtWidgets.QComboBox()
        self.cmb_lang.addItem("🇧🇷 Português (BR)", "pt_BR")
        self.cmb_lang.addItem("🇺🇸 English (US)", "en_US")
        self.cmb_lang.addItem("🇪🇸 Español", "es_ES")
        curr_idx = self.cmb_lang.findData(self.translator.current_language)
        if isinstance(curr_idx, int) and curr_idx >= 0:
            self.cmb_lang.setCurrentIndex(curr_idx)
        self.cmb_lang.currentIndexChanged.connect(self._handle_language_selection)
        lang_layout.addWidget(self.cmb_lang)
        general_layout.addWidget(self.grp_lang)

        # Updates & Actions group
        self.grp_system = QtWidgets.QGroupBox(t("settings.dialog.system_group"))
        sys_layout = QtWidgets.QVBoxLayout(self.grp_system)

        self.btn_update = QtWidgets.QPushButton(t("header.check_updates"))
        self.btn_update.clicked.connect(self._handle_check_updates)
        sys_layout.addWidget(self.btn_update)

        if self.on_refresh is not None:
            self.btn_refresh = QtWidgets.QPushButton(t("header.refresh"))
            self.btn_refresh.clicked.connect(self.on_refresh)
            sys_layout.addWidget(self.btn_refresh)
        else:
            self.btn_refresh = None

        general_layout.addWidget(self.grp_system)
        general_layout.addStretch()
        self.tabs.addTab(general_tab, t("settings.dialog.tab_general"))

        # --- Tab 2: Power & Display ---
        power_tab = QtWidgets.QWidget()
        power_layout = QtWidgets.QVBoxLayout(power_tab)
        power_layout.setSpacing(12)
        self.lbl_power_desc = QtWidgets.QLabel(t("settings.dialog.power_desc"))
        self.lbl_power_desc.setWordWrap(True)
        power_layout.addWidget(self.lbl_power_desc)
        self.btn_open_power = QtWidgets.QPushButton(t("header.power_settings"))
        self.btn_open_power.clicked.connect(self._handle_open_power)
        power_layout.addWidget(self.btn_open_power)
        power_layout.addStretch()
        self.tabs.addTab(power_tab, t("settings.dialog.tab_power"))

        # --- Tab 3: Web Interface ---
        web_tab = QtWidgets.QWidget()
        web_layout = QtWidgets.QVBoxLayout(web_tab)
        web_layout.setSpacing(12)
        self.lbl_web_desc = QtWidgets.QLabel(t("settings.dialog.web_desc"))
        self.lbl_web_desc.setWordWrap(True)
        web_layout.addWidget(self.lbl_web_desc)
        self.btn_open_web = QtWidgets.QPushButton(t("header.web_settings"))
        self.btn_open_web.clicked.connect(self._handle_open_web)
        web_layout.addWidget(self.btn_open_web)
        web_layout.addStretch()
        self.tabs.addTab(web_tab, t("settings.dialog.tab_web"))

        # --- Tab 4: VM Services ---
        services_tab = QtWidgets.QWidget()
        services_layout = QtWidgets.QVBoxLayout(services_tab)
        services_layout.setSpacing(8)
        self.lbl_vm_services_desc = QtWidgets.QLabel(t("settings.dialog.vm_services_desc"))
        self.lbl_vm_services_desc.setWordWrap(True)
        services_layout.addWidget(self.lbl_vm_services_desc)

        self.list_vm_services = QtWidgets.QListWidget()
        self._populate_vm_services()
        self.list_vm_services.itemChanged.connect(self._handle_vm_service_toggled)
        services_layout.addWidget(self.list_vm_services)
        self.tabs.addTab(services_tab, t("settings.dialog.tab_vm_services"))

        layout.addWidget(self.tabs)

        # Close button
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addStretch()
        self.btn_close = QtWidgets.QPushButton(t("common.close"))
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        layout.addLayout(btn_row)

    def _populate_vm_services(self) -> None:
        self.list_vm_services.blockSignals(True)
        self.list_vm_services.clear()
        kept = set(get_keep_services())

        for svc in PROTECTED_VM_SERVICES:
            item = QtWidgets.QListWidgetItem(
                t("settings.dialog.vm_services_protected", service=svc)
            )
            item.setData(QtCore.Qt.ItemDataRole.UserRole, svc)
            item.setCheckState(QtCore.Qt.CheckState.Checked)
            item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEnabled)
            self.list_vm_services.addItem(item)

        for svc in VM_STOPPABLE_SERVICES:
            item = QtWidgets.QListWidgetItem(svc)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, svc)
            item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            state = (
                QtCore.Qt.CheckState.Checked
                if svc in kept
                else QtCore.Qt.CheckState.Unchecked
            )
            item.setCheckState(state)
            self.list_vm_services.addItem(item)

        self.list_vm_services.blockSignals(False)

    def _handle_vm_service_toggled(self, _item: QtWidgets.QListWidgetItem) -> None:
        selected: list[str] = []
        for idx in range(self.list_vm_services.count()):
            it = self.list_vm_services.item(idx)
            if it is None or not (it.flags() & QtCore.Qt.ItemFlag.ItemIsEnabled):
                continue
            if it.checkState() == QtCore.Qt.CheckState.Checked:
                svc = it.data(QtCore.Qt.ItemDataRole.UserRole)
                if svc:
                    selected.append(str(svc))
        set_keep_services(selected)

    def _handle_language_selection(self, index: int) -> None:
        lang_code = self.cmb_lang.itemData(index)
        if lang_code:
            self.translator.set_language(lang_code)
            self.retranslate()

    def _handle_check_updates(self) -> None:
        logger.info("Verificando atualizações no GitHub...")
        release = self.updater.check_for_updates()
        if release:
            dlg = UpdateDialog(release=release, updater=self.updater, parent=self)
            dlg.exec()
        else:
            QtWidgets.QMessageBox.information(
                self,
                t("update.dialog.up_to_date_title"),
                t("update.dialog.up_to_date_msg", version=self.updater.current_version),
            )

    def _handle_open_power(self) -> None:
        dlg = PowerSettingsDialog(mock=self.mock, parent=self)
        dlg.exec()

    def _handle_open_web(self) -> None:
        dlg = WebSecurityDialog(mock=self.mock, parent=self)
        dlg.exec()

    def retranslate(self) -> None:
        self.setWindowTitle(t("settings.dialog.title"))
        self.tabs.setTabText(0, t("settings.dialog.tab_general"))
        self.tabs.setTabText(1, t("settings.dialog.tab_power"))
        self.tabs.setTabText(2, t("settings.dialog.tab_web"))
        self.tabs.setTabText(3, t("settings.dialog.tab_vm_services"))
        self.lbl_vm_services_desc.setText(t("settings.dialog.vm_services_desc"))
        self._populate_vm_services()
        self.grp_lang.setTitle(t("settings.dialog.language_group"))
        self.grp_system.setTitle(t("settings.dialog.system_group"))
        self.btn_update.setText(t("header.check_updates"))
        if self.btn_refresh is not None:
            self.btn_refresh.setText(t("header.refresh"))
        self.lbl_power_desc.setText(t("settings.dialog.power_desc"))
        self.btn_open_power.setText(t("header.power_settings"))
        self.lbl_web_desc.setText(t("settings.dialog.web_desc"))
        self.btn_open_web.setText(t("header.web_settings"))
        self.btn_close.setText(t("common.close"))

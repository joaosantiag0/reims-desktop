from __future__ import annotations

import logging
from typing import Callable, Optional

from reims_gui.core.prefs import (
    PROTECTED_VM_SERVICES,
    VM_STOPPABLE_SERVICES,
    get_keep_services,
    set_keep_services,
)
from reims_gui.core import prefs
from reims_gui.core.updater import SystemUpdater
from reims_gui.i18n.translator import (
    Translator,
    detect_system_language,
    normalize_language_tag,
    t,
)
from reims_gui.qt_compat import QtCore, QtWidgets
from reims_gui.ui.dialogs.downloads_dialog import DownloadsDialog
from reims_gui.ui.dialogs.power_settings_dialog import PowerSettingsPanel
from reims_gui.ui.dialogs.update_dialog import UpdateDialog
from reims_gui.ui.dialogs.web_security_dialog import WebSecurityPanel

logger = logging.getLogger(__name__)


class SettingsDialog(QtWidgets.QDialog):
    """Unified settings dialog for general, power, and web interface preferences."""

    def __init__(
        self,
        *,
        mock: bool = False,
        updater: Optional[SystemUpdater] = None,
        on_refresh: Optional[Callable[[], None]] = None,
        client=None,
        parent: Optional[QtWidgets.QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.mock = mock
        self.client = client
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
        self.cmb_lang.addItem(t("settings.dialog.language_system"), "system")
        self.cmb_lang.addItem("🇧🇷 Português (BR)", "pt_BR")
        self.cmb_lang.addItem("🇺🇸 English (US)", "en_US")
        self.cmb_lang.addItem("🇪🇸 Español", "es_ES")
        stored = normalize_language_tag(prefs.get_language() or "")
        selected = stored or "system"
        curr_idx = self.cmb_lang.findData(selected)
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

        if self.client is not None:
            self.btn_downloads = QtWidgets.QPushButton(t("header.downloads"))
            self.btn_downloads.clicked.connect(self._handle_downloads)
            sys_layout.addWidget(self.btn_downloads)
        else:
            self.btn_downloads = None

        general_layout.addWidget(self.grp_system)
        general_layout.addStretch()
        self.tabs.addTab(general_tab, t("settings.dialog.tab_general"))

        # --- Tab 2: Power & Display (inline panel, like the Services tab) ---
        power_tab = QtWidgets.QWidget()
        power_layout = QtWidgets.QVBoxLayout(power_tab)
        power_layout.setSpacing(12)
        self.power_panel = PowerSettingsPanel(mock=self.mock)
        power_layout.addWidget(self.power_panel)
        self.tabs.addTab(power_tab, t("settings.dialog.tab_power"))

        # --- Tab 3: Web Interface (inline panel, like the Services tab) ---
        web_tab = QtWidgets.QWidget()
        web_layout = QtWidgets.QVBoxLayout(web_tab)
        web_layout.setSpacing(12)
        self.web_panel = WebSecurityPanel(mock=self.mock)
        web_layout.addWidget(self.web_panel)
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
        if not lang_code:
            return
        if lang_code == "system":
            # Follow the operating system again: drop the stored override and
            # re-detect instead of persisting the currently detected language.
            prefs.clear_language()
            self.translator.set_language(detect_system_language())
        else:
            self.translator.set_language(lang_code)
            # Persist the explicit choice so it survives a restart instead of
            # being overwritten by the OS language detection on next launch.
            prefs.set_language(lang_code)
        self.retranslate()

    def _handle_downloads(self) -> None:
        if self.client is None:
            return
        try:
            dlg = DownloadsDialog(client=self.client, parent=self)
            dlg.exec()
        except Exception as e:
            logger.debug("Could not open downloads dialog: %s", e)

    def _handle_check_updates(self) -> None:
        logger.info("Verificando atualizações no GitHub...")
        release = self.updater.check_for_updates()
        components = self.updater.check_component_updates(release)
        pending = [c for c in components if c.needs_update]
        if release:
            dlg = UpdateDialog(
                release=release,
                updater=self.updater,
                parent=self,
                components=pending,
            )
            dlg.exec()
        elif pending:
            lines = "\n".join(
                t(
                    "update.dialog.components_line",
                    package=c.package,
                    installed=c.installed or "—",
                    available=c.available or "—",
                )
                for c in pending
            )
            QtWidgets.QMessageBox.information(
                self,
                t("update.dialog.components_title"),
                t("update.dialog.components_available", items=lines),
            )
        else:
            QtWidgets.QMessageBox.information(
                self,
                t("update.dialog.up_to_date_title"),
                t("update.dialog.up_to_date_msg", version=self.updater.current_version),
            )

    def retranslate(self) -> None:
        self.setWindowTitle(t("settings.dialog.title"))
        self.tabs.setTabText(0, t("settings.dialog.tab_general"))
        self.tabs.setTabText(1, t("settings.dialog.tab_power"))
        self.tabs.setTabText(2, t("settings.dialog.tab_web"))
        self.tabs.setTabText(3, t("settings.dialog.tab_vm_services"))
        self.lbl_vm_services_desc.setText(t("settings.dialog.vm_services_desc"))
        self._populate_vm_services()
        self.grp_lang.setTitle(t("settings.dialog.language_group"))
        sys_idx = self.cmb_lang.findData("system")
        if isinstance(sys_idx, int) and sys_idx >= 0:
            self.cmb_lang.setItemText(sys_idx, t("settings.dialog.language_system"))
        self.grp_system.setTitle(t("settings.dialog.system_group"))
        self.btn_update.setText(t("header.check_updates"))
        if self.btn_refresh is not None:
            self.btn_refresh.setText(t("header.refresh"))
        if self.btn_downloads is not None:
            self.btn_downloads.setText(t("header.downloads"))
        self.power_panel.retranslate()
        self.web_panel.retranslate()
        self.btn_close.setText(t("common.close"))

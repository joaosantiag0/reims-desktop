from __future__ import annotations
import logging
from pathlib import Path
from typing import List, Optional

from reims_gui.qt_compat import QtGui, Qt, QTimer, QtWidgets
QCheckBox = QtWidgets.QCheckBox
QComboBox = QtWidgets.QComboBox
QFrame = QtWidgets.QFrame
QGridLayout = QtWidgets.QGridLayout
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QMainWindow = QtWidgets.QMainWindow
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QScrollArea = QtWidgets.QScrollArea
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

from reims_gui.core import prefs
from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import DoctorHealth, GpuDevice, VmInfo, VmStatus
from reims_gui.core.updater import SystemUpdater
from reims_gui.i18n.translator import Translator, t
from reims_gui.ui.dialogs.new_vm_dialog import NewVmDialog
from reims_gui.ui.dialogs.update_dialog import UpdateDialog
from reims_gui.ui.dialogs.vm_creation_dialog import VmCreationDialog
from reims_gui.ui.widgets.doctor_bar import DoctorBar
from reims_gui.ui.widgets.resource_chart import ResourceMonitorBar
from reims_gui.ui.widgets.vm_card import VmCard

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    """Main Application Window for Reims Control Center."""

    def __init__(self, client: ReimsCtlClient, parent=None, open_last_vm: bool = False):
        super().__init__(parent)
        self.client = client
        self.updater = SystemUpdater()
        self.translator = Translator.get_instance()
        self.cards: List[VmCard] = []
        self._active_vm_name: Optional[str] = None
        # CLI override: when True, start the last VM without prompting.
        self.open_last_vm_flag = bool(open_last_vm)

        self.setWindowTitle(t("app.title"))
        self.resize(880, 620)
        self.setMinimumSize(700, 500)

        # Set application window icon
        icon_path = Path(__file__).resolve().parent.parent / "assets" / "reims-logo.png"
        if not icon_path.exists():
            sys_icon = Path("/usr/share/pixmaps/reims-logo.png")
            if sys_icon.exists():
                icon_path = sys_icon
        if icon_path.exists():
            self.setWindowIcon(QtGui.QIcon(str(icon_path)))

        self._init_ui()
        self.translator.subscribe(self._on_language_changed)

        # Initial data load
        self.refresh_data()

        # After the window appears, offer (or automatically) open the last VM
        QTimer.singleShot(400, self._maybe_open_last_vm)

        # Periodic refresh timer (every 4 seconds)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_data)
        self.timer.start(4000)

    def _init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        root_layout = QVBoxLayout(central_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 1. Top Header
        header_frame = QFrame()
        header_frame.setObjectName("appHeader")
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(18, 12, 18, 12)

        # Brand / Logo
        brand_box = QVBoxLayout()
        brand_box.setSpacing(2)
        self.lbl_brand_title = QLabel(t("app.title"))
        self.lbl_brand_title.setObjectName("brandTitle")
        self.lbl_brand_subtitle = QLabel(t("app.subtitle"))
        self.lbl_brand_subtitle.setObjectName("brandSubtitle")
        brand_box.addWidget(self.lbl_brand_title)
        brand_box.addWidget(self.lbl_brand_subtitle)
        header_layout.addLayout(brand_box)

        header_layout.addStretch()

        # Language Selector
        self.cmb_lang = QComboBox()
        self.cmb_lang.addItem("🇧🇷 Português (BR)", "pt_BR")
        self.cmb_lang.addItem("🇺🇸 English (US)", "en_US")
        self.cmb_lang.addItem("🇪🇸 Español", "es_ES")

        # Set active index based on current language
        curr_idx = self.cmb_lang.findData(self.translator.current_language)
        if isinstance(curr_idx, int) and curr_idx >= 0:
            self.cmb_lang.setCurrentIndex(curr_idx)
        self.cmb_lang.currentIndexChanged.connect(self._handle_language_selection)
        header_layout.addWidget(self.cmb_lang)

        # Refresh Button
        self.btn_refresh = QPushButton(t("header.refresh"))
        self.btn_refresh.clicked.connect(self.refresh_data)
        header_layout.addWidget(self.btn_refresh)

        # Update Button
        self.btn_update = QPushButton(t("header.check_updates"))
        self.btn_update.setObjectName("updateBtn")
        self.btn_update.clicked.connect(self._handle_check_updates)
        header_layout.addWidget(self.btn_update)

        # New VM Button
        self.btn_new_vm = QPushButton(t("header.new_vm"))
        self.btn_new_vm.setObjectName("primaryBtn")
        self.btn_new_vm.clicked.connect(self._handle_new_vm)
        header_layout.addWidget(self.btn_new_vm)

        root_layout.addWidget(header_frame)

        # 2. Main Content Area
        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(20, 16, 20, 16)
        content_layout.setSpacing(16)

        # Doctor Bar
        self.doctor_bar = DoctorBar()
        content_layout.addWidget(self.doctor_bar)

        # Resource Monitor (CPU/RAM live charts)
        self.resource_bar = ResourceMonitorBar()
        content_layout.addWidget(self.resource_bar)

        # Scroll Area for VMs
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_content = QWidget()
        self.vm_grid = QGridLayout(self.scroll_content)
        self.vm_grid.setContentsMargins(0, 0, 0, 0)
        self.vm_grid.setSpacing(14)

        # Empty State Widget
        self.empty_widget = QFrame()
        empty_layout = QVBoxLayout(self.empty_widget)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty_title = QLabel(t("vm.empty.title"))
        self.lbl_empty_title.setStyleSheet("font-size: 16px; font-weight: 700; color: #94A3B8; margin-bottom: 8px;")
        self.lbl_empty_desc = QLabel(t("vm.empty.desc"))
        self.lbl_empty_desc.setStyleSheet("color: #64748B; font-size: 13px; max-width: 480px;")
        self.lbl_empty_desc.setWordWrap(True)
        self.lbl_empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.lbl_empty_title, alignment=Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.lbl_empty_desc, alignment=Qt.AlignmentFlag.AlignCenter)

        self.scroll_area.setWidget(self.scroll_content)
        content_layout.addWidget(self.scroll_area)

        root_layout.addWidget(content_widget)

    def refresh_data(self):
        # 1. Update Doctor Health
        health = self.client.run_doctor()
        self.doctor_bar.update_health(health)

        # 2. Update host CPU/RAM charts
        try:
            self.resource_bar.refresh()
        except Exception as e:
            logger.debug(f"resource sample failed: {e}")

        # 3. Update VMs
        vms = self.client.list_vms()
        self._render_vms(vms)

        # 4. Restore window (and desktop, as a safety net if watch-pid missed it)
        # when the started VM exits
        if self._active_vm_name:
            active_vm = next((v for v in vms if v.name == self._active_vm_name), None)
            if active_vm is None or active_vm.status != VmStatus.RUNNING:
                self._active_vm_name = None
                if not getattr(self.client, "mock", False):
                    import threading
                    from reims_gui.core.ctl_client import resume_desktop_after_vm
                    threading.Thread(target=resume_desktop_after_vm, daemon=True).start()
                if hasattr(self, "showNormal"):
                    self.showNormal()
                if hasattr(self, "raise_"):
                    self.raise_()
                if hasattr(self, "activateWindow"):
                    self.activateWindow()

    def _render_vms(self, vms: List[VmInfo]):
        # Clear existing items in grid
        for card in self.cards:
            card.setParent(None)
            card.deleteLater()
        self.cards.clear()
        self.empty_widget.setParent(None)

        if not vms:
            self.vm_grid.addWidget(self.empty_widget, 0, 0, Qt.AlignmentFlag.AlignCenter)
            return

        cols = 2
        for i, vm in enumerate(vms):
            card = VmCard(
                vm=vm,
                on_start=self._handle_start_vm,
                on_stop=self._handle_stop_vm,
                on_view=self._handle_view_vm,
                on_delete=self._handle_delete_vm,
            )
            self.cards.append(card)
            row = i // cols
            col = i % cols
            self.vm_grid.addWidget(card, row, col)

    def _handle_start_vm(self, name: str):
        success = self.client.start_vm(name)
        if success:
            # Remember it so Reims Desktop can offer to reopen it next boot.
            prefs.set_last_vm(name)
            self._active_vm_name = name
            self.refresh_data()
            if hasattr(self, "showMinimized"):
                self.showMinimized()

    def _handle_stop_vm(self, name: str):
        success = self.client.stop_vm(name)
        if success:
            self.refresh_data()

    def _handle_view_vm(self, name: str):
        logger.info(f"Opening view for VM: {name}")

    def _handle_delete_vm(self, name: str):
        confirm = QMessageBox.question(
            self,
            t("dialog.confirm_delete_title"),
            t("dialog.confirm_delete", name=name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            self.client.delete_vm(name)
            self.refresh_data()

    def _maybe_open_last_vm(self, vms: Optional[List[VmInfo]] = None):
        """At startup, offer (or automatically) open the last VM the user ran.

        Behavior depends on the persisted `last_vm_policy`:
          - "always": start it right away, without asking;
          - "ask":    show a prompt with a "remember my choice" checkbox;
          - "never":  do nothing.
        The `--open-last-vm` CLI flag forces the automatic behavior.
        """
        try:
            last_name = prefs.get_last_vm()
            if not last_name:
                return
            policy = prefs.POLICY_ALWAYS if self.open_last_vm_flag else prefs.get_last_vm_policy()
            if policy == prefs.POLICY_NEVER:
                return

            if vms is None:
                vms = self.client.list_vms()
            vm = next((v for v in vms if v.name == last_name), None)
            if vm is None:
                logger.info(f"Last VM '{last_name}' no longer exists; skipping auto-open")
                return
            if vm.status == VmStatus.RUNNING:
                logger.info(f"Last VM '{last_name}' is already running")
                return

            if policy == prefs.POLICY_ALWAYS:
                logger.info(f"Auto-opening last VM: {last_name}")
                self._handle_start_vm(last_name)
                return

            # policy == "ask"
            choice = self._prompt_open_last_vm(last_name)
            if choice == "always":
                prefs.set_last_vm_policy(prefs.POLICY_ALWAYS)
                self._handle_start_vm(last_name)
            elif choice == "open":
                self._handle_start_vm(last_name)
            elif choice == "never":
                prefs.set_last_vm_policy(prefs.POLICY_NEVER)
        except Exception as e:
            # Never block the desktop just because the auto-open check failed.
            logger.warning(f"Failed to check last VM: {e}")

    def _prompt_open_last_vm(self, name: str) -> str:
        """Ask the user whether to open the last VM.

        Returns one of: "open", "always", "never", "skip".
        """
        box = QMessageBox(self)
        box.setWindowTitle(t("vm.last.title"))
        box.setText(t("vm.last.question", name=name))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.Yes)
        btn_open = box.button(QMessageBox.StandardButton.Yes)
        if btn_open is not None and hasattr(btn_open, "setText"):
            btn_open.setText(t("vm.last.btn_open"))
        btn_later = box.button(QMessageBox.StandardButton.No)
        if btn_later is not None and hasattr(btn_later, "setText"):
            btn_later.setText(t("vm.last.btn_later"))
        checkbox = QCheckBox(t("vm.last.remember"))
        box.setCheckBox(checkbox)
        result = box.exec()
        said_yes = result == QMessageBox.StandardButton.Yes
        remember = bool(checkbox.isChecked())
        if said_yes:
            return "always" if remember else "open"
        return "never" if remember else "skip"

    def _handle_new_vm(self):
        gpus = self.client.list_gpus()
        dlg = NewVmDialog(available_gpus=gpus, parent=self)
        if dlg.exec():
            req = dlg.get_request()
            creation_dlg = VmCreationDialog(req=req, client=self.client, parent=self)
            if creation_dlg.exec():
                self.refresh_data()

    def _handle_check_updates(self):
        logger.info("Verificando atualizações no GitHub...")
        release = self.updater.check_for_updates()
        if release:
            dlg = UpdateDialog(release=release, updater=self.updater, parent=self)
            dlg.exec()
        else:
            QMessageBox.information(
                self,
                t("update.dialog.up_to_date_title"),
                t("update.dialog.up_to_date_msg", version=self.updater.current_version),
            )

    def _handle_language_selection(self, index: int):
        lang_code = self.cmb_lang.itemData(index)
        if lang_code:
            self.translator.set_language(lang_code)

    def _on_language_changed(self, lang_code: str):
        self.setWindowTitle(t("app.title"))
        self.lbl_brand_title.setText(t("app.title"))
        self.lbl_brand_subtitle.setText(t("app.subtitle"))
        self.btn_refresh.setText(t("header.refresh"))
        self.btn_update.setText(t("header.check_updates"))
        self.btn_new_vm.setText(t("header.new_vm"))
        self.lbl_empty_title.setText(t("vm.empty.title"))
        self.lbl_empty_desc.setText(t("vm.empty.desc"))
        self.doctor_bar.retranslate()
        self.resource_bar.retranslate()
        for card in self.cards:
            card.retranslate()

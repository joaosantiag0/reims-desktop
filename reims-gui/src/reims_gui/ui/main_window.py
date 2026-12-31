from __future__ import annotations
import logging
import os
import threading
import time
from pathlib import Path
from typing import List, Optional

from reims_gui.qt_compat import QtGui, Qt, QTimer, QtWidgets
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

from reims_gui.core import prefs, power_settings, setup_assistant
from reims_gui.core.ctl_client import (
    DESKTOP_STATE_RUNNING,
    DESKTOP_STATE_SUSPENDED,
    ReimsCtlClient,
    desktop_vm_mode_status,
    ensure_desktop_restored,
)
from reims_gui.core.models import DoctorHealth, GpuDevice, VmInfo, VmStatus
from reims_gui.core.updater import SystemUpdater
from reims_gui.i18n.translator import Translator, t
from reims_gui.qt_compat import QT_BACKEND, QtCore, QtGui, Qt, QTimer, QtWidgets, Signal
from reims_gui.ui.dialogs.doctor_repair_dialog import DoctorRepairDialog
from reims_gui.ui.dialogs.new_vm_dialog import NewVmDialog
from reims_gui.ui.dialogs.settings_dialog import SettingsDialog
from reims_gui.ui.dialogs.setup_dialog import SetupDialog
from reims_gui.ui.dialogs.vm_creation_dialog import VmCreationDialog
from reims_gui.ui.dialogs.vm_settings_dialog import VmSettingsDialog
from reims_gui.ui.widgets.doctor_bar import DoctorBar
from reims_gui.ui.widgets.resource_chart import ResourceMonitorBar
from reims_gui.ui.widgets.setup_bar import SetupBar
from reims_gui.ui.widgets.usb_panel import UsbPanel
from reims_gui.ui.widgets.vm_card import VmCard

logger = logging.getLogger(__name__)


class VmStartWorker(QtCore.QThread):
    """Thread em segundo plano que inicia a VM sem travar a interface."""

    finished_signal = Signal(bool, str)  # (sucesso, nome_da_vm)

    def __init__(self, client: ReimsCtlClient, name: str, parent=None):
        super().__init__(parent)
        self.client = client
        self.name = name

    def run(self):
        try:
            success = bool(self.client.start_vm(self.name))
        except Exception as e:
            logger.error("Exceção na thread de inicialização da VM: %s", e)
            success = False
        if hasattr(self.finished_signal, "emit"):
            self.finished_signal.emit(success, self.name)


class MainWindow(QMainWindow):
    """Main Application Window for Reims Control Center."""

    def __init__(self, client: ReimsCtlClient, parent=None, open_last_vm: bool = False):
        super().__init__(parent)
        self.client = client
        self.updater = SystemUpdater()
        self.translator = Translator.get_instance()
        self.cards: List[VmCard] = []
        self._active_vm_name: Optional[str] = None
        self._starting_vm_name: Optional[str] = None
        self._start_worker: Optional["VmStartWorker"] = None
        self._last_health: Optional[DoctorHealth] = None
        self._warned_doctor_issues: Optional[tuple] = None
        # While True, refresh_data must not schedule another doctor dialog
        # (used right after a successful repair to avoid an immediate re-pop).
        self._suppress_doctor_warning = False
        # Background desktop-restore guard: avoids stacking restore threads.
        self._desktop_check_running = False
        # Whether the "restore desktop" button should be showing (plain bool).
        self._desktop_button_visible = False
        # CLI override: when True, start the last VM without prompting.
        self.open_last_vm_flag = bool(open_last_vm)
        # Throttle for the "upstream stack missing" check (it spawns a process).
        self._setup_checked_at: Optional[float] = None
        self._last_vms: List[VmInfo] = []
        self._vm_columns = 2

        self.setWindowTitle(t("app.title"))
        self.resize(1060, 700)
        self.setMinimumSize(820, 560)

        # Set application window icon
        icon_path = Path(__file__).resolve().parent.parent / "assets" / "reims-logo.png"
        if not icon_path.exists():
            sys_icon = Path("/usr/share/pixmaps/reims-logo.png")
            if sys_icon.exists():
                icon_path = sys_icon
        self._icon_path = icon_path
        if icon_path.exists():
            self.setWindowIcon(QtGui.QIcon(str(icon_path)))

        self._init_ui()
        self.translator.subscribe(self._on_language_changed)

        # Initial data load
        self.refresh_data()

        # After the window appears, offer (or automatically) open the last VM.
        # Skipped in test mode: the timer fires unpredictably during event-loop
        # spins in tests and can open a modal prompt.
        if not os.environ.get("REIMS_GUI_TEST_MODE"):
            QTimer.singleShot(400, self._maybe_open_last_vm)
            # Re-apply screen/energy options saved by the user (screensaver,
            # DPMS) — the X server resets them at every session start.
            QTimer.singleShot(100, self._reapply_power_session)

        # Periodic refresh timer (every 4 seconds)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_data)
        self.timer.start(4000)

    def _init_ui(self):
        central_widget = QWidget()
        central_widget.setObjectName("contentRoot")
        self.setCentralWidget(central_widget)

        root_layout = QVBoxLayout(central_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 1. Top Header (brand + quick stats + actions)
        header_frame = QFrame()
        header_frame.setObjectName("appHeader")
        header_layout = QVBoxLayout(header_frame)
        header_layout.setContentsMargins(22, 16, 22, 16)
        header_layout.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setSpacing(12)

        self._logo_label = QLabel()
        self._logo_label.setObjectName("brandLogo")
        self._logo_label.setFixedSize(46, 46)
        if QT_BACKEND != "MockQt" and self._icon_path.exists():
            try:
                pixmap = QtGui.QPixmap(str(self._icon_path))
                if not pixmap.isNull():
                    self._logo_label.setPixmap(
                        pixmap.scaled(
                            44,
                            44,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
            except Exception as e:
                logger.debug("Could not load brand logo: %s", e)
        top_row.addWidget(self._logo_label)

        # Brand / Logo text
        brand_box = QVBoxLayout()
        brand_box.setSpacing(2)
        self.lbl_brand_title = QLabel(t("app.title"))
        self.lbl_brand_title.setObjectName("brandTitle")
        self.lbl_brand_subtitle = QLabel(t("app.subtitle"))
        self.lbl_brand_subtitle.setObjectName("brandSubtitle")
        brand_box.addWidget(self.lbl_brand_title)
        brand_box.addWidget(self.lbl_brand_subtitle)
        top_row.addLayout(brand_box)

        top_row.addStretch()

        # Restore desktop button: only visible while VM mode left the desktop
        # suspended (e.g. the VM ended while the host was shutting down).
        self.btn_restore_desktop = QPushButton(t("desktop.restore.button"))
        self.btn_restore_desktop.setObjectName("primaryBtn")
        self.btn_restore_desktop.setToolTip(t("desktop.restore.tooltip"))
        self.btn_restore_desktop.clicked.connect(self._handle_restore_desktop)
        self.btn_restore_desktop.setVisible(False)
        top_row.addWidget(self.btn_restore_desktop)

        # About button (opens the About tab in Settings directly)
        self.btn_about = QPushButton(t("header.about"))
        self.btn_about.setObjectName("ghostBtn")
        self.btn_about.setToolTip(t("about.tooltip"))
        self.btn_about.clicked.connect(self._handle_about)
        top_row.addWidget(self.btn_about)

        # Settings Button
        self.btn_settings = QPushButton(t("header.settings"))
        self.btn_settings.setObjectName("secondaryBtn")
        self.btn_settings.clicked.connect(self._handle_settings)
        top_row.addWidget(self.btn_settings)

        # New VM Button
        self.btn_new_vm = QPushButton(t("header.new_vm"))
        self.btn_new_vm.setObjectName("primaryBtn")
        self.btn_new_vm.clicked.connect(self._handle_new_vm)
        top_row.addWidget(self.btn_new_vm)

        header_layout.addLayout(top_row)

        # Summary chips (refreshed with data)
        stats_row = QHBoxLayout()
        stats_row.setSpacing(8)
        self.lbl_stat_vms = QLabel()
        self.lbl_stat_vms.setObjectName("statChip")
        self.lbl_stat_health = QLabel()
        self.lbl_stat_health.setObjectName("statChip")
        stats_row.addWidget(self.lbl_stat_vms)
        stats_row.addWidget(self.lbl_stat_health)
        stats_row.addStretch()
        header_layout.addLayout(stats_row)

        root_layout.addWidget(header_frame)

        # 2. Main Content Area
        content_widget = QWidget()
        content_widget.setObjectName("contentArea")
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(20, 14, 20, 18)
        content_layout.setSpacing(12)

        # Banner: the ISO ships a fallback CLI and the upstream stack is
        # downloaded later. Without this the user only found out through the
        # terminal ("reims-ctl shows our program").
        self.setup_bar = SetupBar()
        self.setup_bar.install_requested.connect(self.open_setup_dialog)
        content_layout.addWidget(self.setup_bar)

        # Doctor Bar
        self.doctor_bar = DoctorBar()
        content_layout.addWidget(self.doctor_bar)

        # Resource Monitor (CPU/RAM live charts)
        self.resource_bar = ResourceMonitorBar()
        content_layout.addWidget(self.resource_bar)

        # Dashboard body: VM list on the left, USB panel on the right
        body_row = QHBoxLayout()
        body_row.setSpacing(14)

        left_column = QWidget()
        left_column.setObjectName("vmColumn")
        left_layout = QVBoxLayout(left_column)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)

        section_row = QHBoxLayout()
        section_row.setSpacing(8)
        self.lbl_section_vms = QLabel(t("main.vms.title"))
        self.lbl_section_vms.setObjectName("sectionTitle")
        section_row.addWidget(self.lbl_section_vms)
        self.lbl_vms_count = QLabel(t("main.vms.count", count=len(self.cards)))
        self.lbl_vms_count.setObjectName("sectionBadge")
        section_row.addWidget(self.lbl_vms_count)
        section_row.addStretch()
        left_layout.addLayout(section_row)

        # Scroll Area for VMs
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("vmScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_content = QWidget()
        self.scroll_content.setObjectName("vmScrollContent")
        self.vm_grid = QGridLayout(self.scroll_content)
        self.vm_grid.setContentsMargins(0, 0, 4, 0)
        self.vm_grid.setSpacing(12)
        try:
            self.vm_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        except Exception:
            pass

        # Empty State Widget
        self.empty_widget = QFrame()
        self.empty_widget.setObjectName("emptyState")
        empty_layout = QVBoxLayout(self.empty_widget)
        empty_layout.setContentsMargins(32, 38, 32, 38)
        empty_layout.setSpacing(10)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty_icon = QLabel("◈")
        self.lbl_empty_icon.setStyleSheet(
            "font-size: 34px; color: #8B5CF6; background: transparent;"
        )
        empty_layout.addWidget(self.lbl_empty_icon, alignment=Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty_title = QLabel(t("vm.empty.title"))
        self.lbl_empty_title.setObjectName("emptyTitle")
        empty_layout.addWidget(self.lbl_empty_title, alignment=Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty_desc = QLabel(t("vm.empty.desc"))
        self.lbl_empty_desc.setObjectName("emptyDesc")
        self.lbl_empty_desc.setWordWrap(True)
        self.lbl_empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.lbl_empty_desc, alignment=Qt.AlignmentFlag.AlignCenter)
        self.btn_empty_create = QPushButton(t("main.empty.cta"))
        self.btn_empty_create.setObjectName("primaryBtn")
        self.btn_empty_create.clicked.connect(self._handle_new_vm)
        empty_layout.addWidget(self.btn_empty_create, alignment=Qt.AlignmentFlag.AlignCenter)

        self.scroll_area.setWidget(self.scroll_content)
        left_layout.addWidget(self.scroll_area, 1)
        body_row.addWidget(left_column, 1)

        # USB passthrough panel directly on the home screen
        self.usb_panel = UsbPanel(self.client)
        body_row.addWidget(self.usb_panel, 0)

        content_layout.addLayout(body_row, 1)

        root_layout.addWidget(content_widget, 1)

    def refresh_data(self):
        # 1. Update Doctor Health
        health = self.client.run_doctor()
        self._last_health = health
        self.doctor_bar.update_health(health)
        self._maybe_warn_doctor_health(health)

        # 1b. Offer the upstream stack download when it is missing
        self._check_setup_state()

        # 2. Update host CPU/RAM charts
        try:
            self.resource_bar.refresh()
        except Exception as e:
            logger.debug(f"resource sample failed: {e}")

        # 3. Update VMs and overview summary
        vms = self.client.list_vms()
        self._last_vms = list(vms)
        self._update_overview(vms, health)
        self._render_vms(vms)
        self.usb_panel.set_vms(vms)

        # 4. Restore window (and desktop) when the started VM exits. The VM can
        # leave without a clean stop (host shutdown / QEMU crash / kill), so the
        # desktop is checked and restored here instead of trusting watch-pid.
        if self._active_vm_name:
            active_vm = next((v for v in vms if v.name == self._active_vm_name), None)
            if active_vm is None or active_vm.status != VmStatus.RUNNING:
                self._active_vm_name = None
                self._restore_desktop_async()
                if hasattr(self, "showNormal"):
                    self.showNormal()
                if hasattr(self, "raise_"):
                    self.raise_()
                if hasattr(self, "activateWindow"):
                    self.activateWindow()

        # 5. Safety net: whenever no VM is running, make sure VM mode did not
        # leave the LXQt desktop suspended (e.g. the GUI was closed while a VM
        # ran and the VM ended on its own). While a VM runs the desktop is
        # expected to be suspended, so the helper is not even queried.
        if not getattr(self.client, "mock", False):
            if self._desktop_check_running:
                pass
            elif any(v.status == VmStatus.RUNNING for v in vms):
                self._update_desktop_button(DESKTOP_STATE_RUNNING)
            else:
                desktop_state = desktop_vm_mode_status()
                self._update_desktop_button(desktop_state)
                if desktop_state == DESKTOP_STATE_SUSPENDED:
                    self._restore_desktop_async()

    def _restore_desktop_async(self) -> None:
        """Bring the desktop back in the background and refresh the UI after."""
        if getattr(self.client, "mock", False):
            return
        if getattr(self, "_desktop_check_running", False):
            return
        self._desktop_check_running = True

        def _worker() -> None:
            try:
                ensure_desktop_restored()
            finally:
                self._desktop_check_running = False

        threading.Thread(target=_worker, daemon=True).start()

    def _update_desktop_button(self, state: str) -> None:
        """Show the 'restore desktop' button only when it has something to do."""
        # Keep the decision in plain Python state: MockQt's isVisible() returns
        # a truthy stub, so tests must not introspect the widget.
        self._desktop_button_visible = state == DESKTOP_STATE_SUSPENDED
        btn = getattr(self, "btn_restore_desktop", None)
        if btn is None:
            return
        visible = self._desktop_button_visible
        if hasattr(btn, "setVisible"):
            btn.setVisible(visible)
        if hasattr(btn, "setEnabled"):
            btn.setEnabled(visible)

    def _handle_restore_desktop(self) -> None:
        """Restore the desktop now, or reopen it if it is already back."""
        state = desktop_vm_mode_status()
        if state == DESKTOP_STATE_SUSPENDED:
            self._restore_desktop_async()
            return
        if state == DESKTOP_STATE_RUNNING:
            # Already restored: keep the GUI usable instead of doing nothing.
            if hasattr(self, "showNormal"):
                self.showNormal()
            if hasattr(self, "raise_"):
                self.raise_()
            if hasattr(self, "activateWindow"):
                self.activateWindow()
            self._update_desktop_button(state)
            return
        QMessageBox.information(
            self, t("desktop.restore.title"), t("desktop.restore.unavailable")
        )

    def _update_overview(self, vms: List[VmInfo], health: Optional[DoctorHealth]) -> None:
        running = sum(1 for vm in vms if vm.status == VmStatus.RUNNING)
        try:
            self.lbl_stat_vms.setText(
                t("main.stats.vms", running=running, total=len(vms))
            )
            healthy = bool(health and health.all_ok)
            self.lbl_stat_health.setText(
                t("main.stats.host_ok") if healthy else t("main.stats.host_warn")
            )
            self.lbl_stat_health.setStyleSheet(
                "background-color: rgba(18, 20, 32, 0.82);"
                " border: 1px solid #292D40; border-radius: 11px;"
                " padding: 5px 12px; font-size: 11px; font-weight: 600;"
                + (" color: #34D399;" if healthy else " color: #F59E0B;")
            )
        except Exception as e:
            logger.debug("Could not update overview chips: %s", e)

    def _render_vms(self, vms: List[VmInfo]):
        # Clear existing items in grid
        for card in self.cards:
            card.setParent(None)
            card.deleteLater()
        self.cards.clear()
        self.empty_widget.setParent(None)

        try:
            self.lbl_vms_count.setText(t("main.vms.count", count=len(vms)))
        except Exception:
            pass

        if not vms:
            self.vm_grid.addWidget(self.empty_widget, 0, 0, Qt.AlignmentFlag.AlignCenter)
            return

        cols = self._grid_columns()
        self._vm_columns = cols
        for i, vm in enumerate(vms):
            card = VmCard(
                vm=vm,
                on_start=self._handle_start_vm,
                on_stop=self._handle_stop_vm,
                on_view=self._handle_view_vm,
                on_delete=self._handle_delete_vm,
                on_settings=self._handle_settings_vm,
            )
            self.cards.append(card)
            row = i // cols
            col = i % cols
            self.vm_grid.addWidget(card, row, col)
            # Re-aplica o indicador de "iniciando" aos cards reconstruídos no refresh.
            if self._starting_vm_name == vm.name:
                card.set_starting(True)

    def _grid_columns(self) -> int:
        """Use two columns only when the window is wide enough for both cards."""
        try:
            width = int(self.width())
        except (TypeError, ValueError):
            return 2
        return 2 if width >= 1010 else 1

    def resizeEvent(self, event):
        try:
            super().resizeEvent(event)
        except Exception:
            pass
        if QT_BACKEND == "MockQt":
            return
        if getattr(self, "_last_vms", None) and self._grid_columns() != self._vm_columns:
            self._render_vms(self._last_vms)

    @staticmethod
    def _failing_doctor_items(health: DoctorHealth) -> List[tuple]:
        """Return (key, detail) pairs for every failing host diagnostic item."""
        checks = [
            ("kvm", health.kvm_ok, health.kvm_details),
            ("udmabuf", health.udmabuf_ok, health.udmabuf_details),
            ("vulkan", health.vulkan_ok, health.vulkan_details),
            ("qemu", health.qemu_ok, health.qemu_details),
            ("kernel", health.kernel_ok, health.kernel_details),
        ]
        return [(key, detail) for key, ok, detail in checks if not ok]

    def _format_doctor_warning(self, health: DoctorHealth) -> str:
        """Build localized warning text listing failing host checks and fix hints."""
        lines = []
        for key, detail in self._failing_doctor_items(health):
            label = t(f"doctor.{key}")
            hint = t(f"doctor.hint.{key}")
            entry = f"• {label}"
            if detail:
                entry += f" ({detail})"
            entry += f"\n  {hint}"
            lines.append(entry)
        return t("doctor.warning_body", items="\n\n".join(lines))

    # How often the "upstream stack missing" banner re-checks the binary: the
    # check spawns `reims-ctl --help`, so it must not run on every 4s refresh.
    SETUP_CHECK_SECONDS = 60.0

    def _check_setup_state(self, force: bool = False) -> None:
        """Show or hide the banner that offers to download the upstream stack."""
        now = time.monotonic()
        if (
            not force
            and self._setup_checked_at is not None
            and now - self._setup_checked_at < self.SETUP_CHECK_SECONDS
        ):
            return
        self._setup_checked_at = now
        try:
            needed = setup_assistant.setup_needed()
        except Exception as e:  # noqa: BLE001 - a broken check must not crash the UI
            logger.debug("setup check failed: %s", e)
            needed = False
        self.setup_bar.update_state(needed)

    def open_setup_dialog(self) -> None:
        """Open the Wi-Fi + download window offered by the setup banner."""
        dialog = SetupDialog(parent=self)
        dialog.install_finished.connect(self._on_setup_install_finished)
        dialog.exec()
        # The binary may have appeared while the dialog was open, even if the
        # install finished in another process. Re-detect so this running window
        # stops sending the bash flags to the Rust reims-ctl.
        self.client.refresh_backend()
        self._setup_checked_at = None
        self._check_setup_state(force=True)

    def _on_setup_install_finished(self, ok: bool) -> None:
        """Adopt the freshly installed upstream CLI without restarting the app."""
        if not ok:
            return
        self.client.refresh_backend()
        self._setup_checked_at = None
        self._check_setup_state(force=True)

    def _show_doctor_warning(self, health: DoctorHealth) -> None:
        """Display a warning dialog explaining failing ticks, with a
        "Consertar" button that runs the repair instead of telling the user to
        run the shell command themselves."""
        if QT_BACKEND == "MockQt":
            return
        dialog = DoctorRepairDialog(health, parent=self)
        dialog.exec()
        if not getattr(dialog, "repaired", False):
            return
        # Re-check the host and refresh the banner right away. Suppress the
        # "new failing set" popup during this refresh: anything the script
        # could not fix (for example Vulkan drivers) must not reopen the dialog
        # the user just dismissed.
        self._suppress_doctor_warning = True
        try:
            self.refresh_data()
        finally:
            self._suppress_doctor_warning = False
        if self._last_health is not None:
            self._warned_doctor_issues = tuple(
                key for key, _ in self._failing_doctor_items(self._last_health)
            )

    def _maybe_warn_doctor_health(self, health: DoctorHealth) -> None:
        """Warn once whenever the set of failing host diagnostic items changes."""
        failing = tuple(key for key, _ in self._failing_doctor_items(health))
        if self._suppress_doctor_warning:
            return
        if not failing:
            self._warned_doctor_issues = None
            return
        if failing == self._warned_doctor_issues:
            return
        self._warned_doctor_issues = failing
        if os.environ.get("REIMS_GUI_TEST_MODE") or QT_BACKEND == "MockQt":
            return
        QTimer.singleShot(200, lambda h=health: self._show_doctor_warning(h))

    def _handle_start_vm(self, name: str):
        # Guarda: já existe um start em andamento (evita duplo clique / start concorrente).
        if self._starting_vm_name is not None:
            logger.info(f"Ignoring start request for '{name}': '{self._starting_vm_name}' is already starting")
            return
        if self._last_health is not None and not self._last_health.all_ok:
            self._show_doctor_warning(self._last_health)
            return
        self._starting_vm_name = name
        self._apply_starting_state()

        if QT_BACKEND == "MockQt" or os.environ.get("REIMS_GUI_TEST_MODE"):
            # Sem event loop de threads no modo mock (ou em modo de teste):
            # roda síncrono e sinaliza direto — evita corrida de QThread +
            # processEvents nos testes, que é intermitente sob carga.
            try:
                success = bool(self.client.start_vm(name))
            except Exception as e:
                logger.error("Falha ao iniciar VM '%s': %s", name, e)
                success = False
            self._on_start_finished(success, name)
            return

        self._start_worker = VmStartWorker(client=self.client, name=name, parent=self)
        self._start_worker.finished_signal.connect(self._on_start_finished)
        self._start_worker.start()

    def _on_start_finished(self, success: bool, name: str):
        self._starting_vm_name = None
        self._start_worker = None
        self._apply_starting_state()

        if success:
            # Remember it so Reims Desktop can offer to reopen it next boot.
            prefs.set_last_vm(name)
            self._active_vm_name = name
            self.refresh_data()
            if hasattr(self, "showMinimized"):
                self.showMinimized()
        else:
            logger.error(f"Failed to start VM: {name}")
            detail = str(getattr(self.client, "last_start_error", "") or "").strip()
            if hasattr(self, "parent") and QT_BACKEND != "MockQt":
                message = (
                    t("vm.start.failed_detail", name=name, detail=detail)
                    if detail
                    else t("vm.start.failed", name=name)
                )
                QMessageBox.warning(self, t("vm.actions.start"), message)

    def _apply_starting_state(self):
        """Propagate the current 'starting' state to the visible VM cards.

        Cards are rebuilt on every periodic refresh, so the state is re-applied
        both to existing cards and inside _render_vms for new ones.
        """
        for card in self.cards:
            card.set_starting(self._starting_vm_name == card.vm.name)

    def _handle_stop_vm(self, name: str):
        success = self.client.stop_vm(name)
        if success:
            self.refresh_data()

    def _handle_view_vm(self, name: str):
        logger.info(f"Opening view for VM: {name}")

    def _handle_settings_vm(self, name: str):
        try:
            current = self.client.get_vm_settings(name)
            gpus = self.client.list_gpus()
            vm_match = next((v for v in self.client.list_vms() if v.name == name), None)
            dlg = VmSettingsDialog(
                vm_name=name,
                settings=current,
                available_gpus=gpus,
                client=self.client,
                parent=self,
                disk_size_gb=vm_match.disk_size_gb if vm_match else None,
            )
            if dlg.exec():
                updated = dlg.get_settings()
                self.client.update_vm_settings(name, updated)
                self.refresh_data()
            elif getattr(dlg, "disk_resized", False):
                self.refresh_data()
        except Exception as e:
            QMessageBox.warning(self, t("vm.actions.settings"), str(e))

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

    def _reapply_power_session(self) -> None:
        """Re-aplica opções de tela/energia da sessão X atual (best-effort)."""
        try:
            power_settings.reapply_session_settings(
                mock=getattr(self.client, "mock", False)
            )
        except Exception as e:  # pragma: no cover - defensive
            logger.debug(f"Could not reapply session power settings: {e}")

    def _maybe_open_last_vm(self, vms: Optional[List[VmInfo]] = None):
        """At startup, offer (or automatically) open the last VM the user ran.

        Behavior depends on the persisted `last_vm_policy`:
          - "always": start it right away, without asking;
          - "never":  do nothing.
        The `--open-last-vm` CLI flag forces the automatic behavior.

        There used to be a third, "ask", which opened a modal dialog every time
        Control started from the desktop. That dialog was removed: launching the
        Control must not block on a question, and a modal on every launch is
        noise. An "ask" saved by an older version, or no value at all, now
        behaves as "never" (never start anything behind the user's back).
        """
        try:
            last_name = prefs.get_last_vm()
            if not last_name:
                return
            policy = prefs.POLICY_ALWAYS if self.open_last_vm_flag else prefs.get_last_vm_policy()
            if policy != prefs.POLICY_ALWAYS:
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

            logger.info(f"Auto-opening last VM: {last_name}")
            self._handle_start_vm(last_name)
        except Exception as e:
            # Never block the desktop just because the auto-open check failed.
            logger.warning(f"Failed to check last VM: {e}")

    def _handle_new_vm(self):
        gpus = self.client.list_gpus()
        dlg = NewVmDialog(available_gpus=gpus, parent=self, client=self.client)
        if dlg.exec():
            try:
                req = dlg.get_request()
            except ValueError as exc:
                QMessageBox.warning(self, t("wizard.title"), str(exc))
                return
            creation_dlg = VmCreationDialog(req=req, client=self.client, parent=self)
            if creation_dlg.exec():
                self.refresh_data()

    def _handle_about(self):
        dlg = SettingsDialog(
            mock=getattr(self.client, "mock", False),
            updater=self.updater,
            on_refresh=self.refresh_data,
            client=self.client,
            parent=self,
            initial_tab=4,
        )
        dlg.exec()

    def _handle_settings(self):
        dlg = SettingsDialog(
            mock=getattr(self.client, "mock", False),
            updater=self.updater,
            on_refresh=self.refresh_data,
            client=self.client,
            parent=self,
        )
        dlg.exec()

    def _on_language_changed(self, lang_code: str):
        self.setWindowTitle(t("app.title"))
        self.lbl_brand_title.setText(t("app.title"))
        self.lbl_brand_subtitle.setText(t("app.subtitle"))
        self.btn_about.setText(t("header.about"))
        self.btn_about.setToolTip(t("about.tooltip"))
        self.btn_settings.setText(t("header.settings"))
        self.btn_new_vm.setText(t("header.new_vm"))
        self.btn_restore_desktop.setText(t("desktop.restore.button"))
        self.btn_restore_desktop.setToolTip(t("desktop.restore.tooltip"))
        self.lbl_empty_title.setText(t("vm.empty.title"))
        self.lbl_empty_desc.setText(t("vm.empty.desc"))
        self.btn_empty_create.setText(t("main.empty.cta"))
        self.lbl_section_vms.setText(t("main.vms.title"))
        self.lbl_vms_count.setText(t("main.vms.count", count=len(self._last_vms)))
        self._update_overview(self._last_vms, self._last_health)
        self.doctor_bar.retranslate()
        self.resource_bar.retranslate()
        self.usb_panel.retranslate()
        for card in self.cards:
            card.retranslate()

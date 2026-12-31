from __future__ import annotations
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from reims_gui.qt_compat import QtWidgets

QCheckBox = QtWidgets.QCheckBox
QComboBox = QtWidgets.QComboBox
QDialog = QtWidgets.QDialog
QFileDialog = QtWidgets.QFileDialog
QFormLayout = QtWidgets.QFormLayout
QFrame = QtWidgets.QFrame
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QLineEdit = QtWidgets.QLineEdit
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QScrollArea = QtWidgets.QScrollArea
QSpinBox = QtWidgets.QSpinBox
QTabWidget = QtWidgets.QTabWidget
QTextEdit = QtWidgets.QTextEdit
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import GpuDevice, VmSettings
from reims_gui.i18n.translator import t
from reims_gui.ui.dialogs.snapshots_dialog import SnapshotsDialog
from reims_gui.ui.dialogs.vgpu_test_dialog import VgpuTestDialog

logger = logging.getLogger(__name__)


def _parse_env_text(raw: str) -> Dict[str, str]:
    env: Dict[str, str] = {}
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        k = k.strip()
        if k:
            env[k] = v.strip()
    return env


def _format_env_text(env: Dict[str, str]) -> str:
    return "\n".join(f"{k}={v}" for k, v in env.items())


class VmSettingsDialog(QDialog):
    """Tabbed dialog to edit all `reims-ctl set` settings and maintenance actions."""

    def __init__(
        self,
        vm_name: str,
        settings: VmSettings,
        available_gpus: List[GpuDevice],
        client: ReimsCtlClient,
        parent=None,
        disk_size_gb: Optional[float] = None,
    ):
        super().__init__(parent)
        self.vm_name = vm_name
        self.settings = settings
        self.available_gpus = available_gpus
        self.client = client
        self.disk_size_gb = disk_size_gb
        self.disk_resized = False
        self._usb_devices: List[Dict] = []
        self._host_disks: List[Dict] = []
        self._vgpu_caps: Dict[str, Dict] = {}
        self.setWindowTitle(t("vm_settings.title", name=vm_name))
        self.setMinimumWidth(680)
        self.resize(760, 760)
        self._init_ui()

    # ------------------------------------------------------------------ UI
    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        header = QFrame()
        header.setObjectName("vmSettingsHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(22, 18, 22, 16)
        header_layout.setSpacing(12)

        icon = QLabel("⚙")
        icon.setObjectName("settingsIconBadge")
        icon.setFixedSize(42, 42)
        header_layout.addWidget(icon)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel(t("vm_settings.header_title"))
        title.setObjectName("vmSettingsTitle")
        subtitle = QLabel(t("vm_settings.subtitle"))
        subtitle.setObjectName("vmSettingsSubtitle")
        subtitle.setWordWrap(True)
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header_layout.addLayout(title_box, 1)

        badge = QLabel(self.vm_name)
        badge.setObjectName("settingsVmBadge")
        header_layout.addWidget(badge)
        root.addWidget(header)

        # Tabs
        self.tabs = QTabWidget()
        self.tabs.setObjectName("vmSettingsTabs")
        self.tabs.setDocumentMode(True)
        root.addWidget(self.tabs, 1)

        self.tabs.addTab(self._build_resources_tab(), t("vm_settings.tab.resources"))
        self.tabs.addTab(self._build_display_tab(), t("vm_settings.tab.display"))
        self.tabs.addTab(self._build_network_tab(), t("vm_settings.tab.network"))
        self.tabs.addTab(self._build_devices_tab(), t("vm_settings.tab.devices"))
        self.tabs.addTab(self._build_advanced_tab(), t("vm_settings.tab.advanced"))
        self.tabs.addTab(self._build_vgpu_tab(), t("vm_settings.tab.vgpu"))
        self.tabs.addTab(self._build_maintenance_tab(), t("vm_settings.tab.maintenance"))
        self._apply_vgpu_capabilities(self._caps_for_version(self._selected_vgpu_version()))

        self._reload_usb_devices()
        self._reload_host_disks()

        # Footer
        footer = QFrame()
        footer.setObjectName("vmSettingsFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 12, 20, 16)
        footer_layout.setSpacing(8)
        footer_layout.addStretch()

        self.btn_cancel = QPushButton(t("wizard.btn.cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        footer_layout.addWidget(self.btn_cancel)

        self.btn_save = QPushButton(t("vm_settings.btn_save"))
        self.btn_save.setObjectName("primaryBtn")
        self.btn_save.clicked.connect(self._handle_save)
        footer_layout.addWidget(self.btn_save)
        root.addWidget(footer)

    def _make_tab(self) -> Tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        try:
            scroll.viewport().setStyleSheet("background: transparent;")
        except Exception:
            pass
        container = QWidget()
        container.setObjectName("settingsPage")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)
        scroll.setWidget(container)
        return scroll, layout

    def _add_card(
        self,
        layout: QVBoxLayout,
        title_key: str,
        hint_key: Optional[str] = None,
        object_name: str = "settingsCard",
    ) -> QFormLayout:
        card = QFrame()
        card.setObjectName(object_name)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(8)

        title = QLabel(t(title_key))
        title.setObjectName("settingsCardTitle")
        outer.addWidget(title)

        if hint_key:
            hint = QLabel(t(hint_key))
            hint.setObjectName("settingsHint")
            hint.setWordWrap(True)
            outer.addWidget(hint)

        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(16)
        outer.addLayout(form)
        layout.addWidget(card)
        return form

    def _add_inline_hint(self, form: QFormLayout, text_key: str) -> QLabel:
        hint = QLabel(t(text_key))
        hint.setObjectName("settingsHint")
        hint.setWordWrap(True)
        form.addRow("", hint)
        return hint

    def _build_resources_tab(self) -> QWidget:
        scroll, layout = self._make_tab()

        form = self._add_card(
            layout,
            "vm_settings.card.resources",
            "vm_settings.hint.resources",
        )

        self.spin_cpus = QSpinBox()
        self.spin_cpus.setRange(1, 256)
        self.spin_cpus.setValue(self.settings.cpus)
        self.spin_cpus.setSuffix(" vCPU")
        form.addRow(t("vm_settings.cpus"), self.spin_cpus)

        self.spin_memory = QSpinBox()
        self.spin_memory.setRange(2048, 262144)
        self.spin_memory.setSingleStep(1024)
        self.spin_memory.setSuffix(" MiB")
        self.spin_memory.setValue(max(2048, self.settings.memory_mib))
        form.addRow(t("vm_settings.memory_mib"), self.spin_memory)

        form = self._add_card(
            layout,
            "vm_settings.card.storage",
            "vm_settings.hint.storage",
        )

        disk_frame = QFrame()
        disk_layout = QHBoxLayout(disk_frame)
        disk_layout.setContentsMargins(0, 0, 0, 0)
        disk_layout.setSpacing(8)

        size_str = f"{self.disk_size_gb:.0f} GB" if self.disk_size_gb else "Auto"
        self.lbl_disk_size = QLabel(size_str)
        self.lbl_disk_size.setStyleSheet("color: #E2E8F0; font-weight: 700;")
        disk_layout.addWidget(self.lbl_disk_size)

        self.spin_expand_gb = QSpinBox()
        self.spin_expand_gb.setRange(1, 4096)
        self.spin_expand_gb.setValue(50)
        self.spin_expand_gb.setPrefix(t("vm_settings.expand_gb_prefix"))
        self.spin_expand_gb.setSuffix(" GB")
        disk_layout.addWidget(self.spin_expand_gb)

        self.btn_expand_disk = QPushButton(t("vm_settings.btn_expand_disk"))
        self.btn_expand_disk.clicked.connect(self._handle_expand_disk)
        disk_layout.addWidget(self.btn_expand_disk)
        disk_layout.addStretch()
        form.addRow(t("vm_settings.disk_size"), disk_frame)

        self.cmb_disk_ctrl = QComboBox()
        for ctrl in ("ahci", "nvme", "virtio"):
            self.cmb_disk_ctrl.addItem(ctrl.upper(), ctrl)
        idx_ctrl = self.cmb_disk_ctrl.findData(self.settings.disk_controller)
        if isinstance(idx_ctrl, int) and idx_ctrl >= 0:
            self.cmb_disk_ctrl.setCurrentIndex(idx_ctrl)
        form.addRow(t("vm_settings.disk_controller"), self.cmb_disk_ctrl)

        layout.addStretch()
        return scroll

    def _build_display_tab(self) -> QWidget:
        scroll, layout = self._make_tab()

        form = self._add_card(layout, "vm_settings.card.display")

        self.cmb_graphics = QComboBox()
        self.cmb_graphics.addItem("reims-vgpu (Vulkan)", "reims-vgpu")
        self.cmb_graphics.addItem("vmware-svga", "vmware-svga")
        idx_gfx = self.cmb_graphics.findData(self.settings.graphics)
        if isinstance(idx_gfx, int) and idx_gfx >= 0:
            self.cmb_graphics.setCurrentIndex(idx_gfx)
        form.addRow(t("vm_settings.graphics"), self.cmb_graphics)

        self.cmb_gpu = QComboBox()
        self.cmb_gpu.addItem(t("wizard.gpu.auto"), "")
        for gpu in self.available_gpus:
            self.cmb_gpu.addItem(gpu.name, gpu.name)
        if self.settings.gpu_name:
            idx_gpu = self.cmb_gpu.findData(self.settings.gpu_name)
            if isinstance(idx_gpu, int) and idx_gpu >= 0:
                self.cmb_gpu.setCurrentIndex(idx_gpu)
        form.addRow(t("vm_settings.gpu"), self.cmb_gpu)

        self.spin_displays = QSpinBox()
        self.spin_displays.setRange(1, 4)
        self.spin_displays.setValue(max(1, min(4, self.settings.displays)))
        form.addRow(t("vm_settings.displays"), self.spin_displays)

        self.txt_resolution = QLineEdit()
        self.txt_resolution.setText(self.settings.resolution or "1920x1080")
        self.txt_resolution.setPlaceholderText("1920x1080")
        form.addRow(t("vm_settings.resolution"), self.txt_resolution)

        self.txt_refresh_rate = QLineEdit()
        self.txt_refresh_rate.setText(self.settings.refresh_rate or "")
        self.txt_refresh_rate.setPlaceholderText(t("vm_settings.refresh_rate_placeholder"))
        form.addRow(t("vm_settings.refresh_rate"), self.txt_refresh_rate)

        # A VM roda SEMPRE em tela cheia (janela sem bordas cobrindo o monitor):
        # a opção de janela foi removida a pedido — o Modo VM esconde o desktop
        # e o único app da tela é o guest. Não há checkbox; o valor é fixo.
        self.chk_borderless = QCheckBox(t("vm_settings.borderless"))
        self.chk_borderless.setChecked(True)
        self.chk_borderless.setVisible(False)

        self.chk_capture = QCheckBox(t("vm_settings.capture"))
        self.chk_capture.setChecked(self.settings.capture)
        form.addRow("", self.chk_capture)

        form = self._add_card(layout, "vm_settings.card.audio")
        self.chk_audio = QCheckBox(t("vm_settings.audio_enabled"))
        self.chk_audio.setChecked(self.settings.audio_enabled)
        form.addRow("", self.chk_audio)

        self.cmb_audio_backend = QComboBox()
        for backend in ("auto", "pipewire", "pa", "alsa", "none"):
            self.cmb_audio_backend.addItem(backend, backend)
        idx_ab = self.cmb_audio_backend.findData(self.settings.audio_backend or "auto")
        if isinstance(idx_ab, int) and idx_ab >= 0:
            self.cmb_audio_backend.setCurrentIndex(idx_ab)
        form.addRow(t("vm_settings.audio_backend"), self.cmb_audio_backend)

        layout.addStretch()
        return scroll

    def _build_network_tab(self) -> QWidget:
        scroll, layout = self._make_tab()

        form = self._add_card(layout, "vm_settings.card.network")

        self.chk_network = QCheckBox(t("vm_settings.network_enabled"))
        self.chk_network.setChecked(self.settings.network_enabled)
        form.addRow("", self.chk_network)

        self.spin_ssh = QSpinBox()
        self.spin_ssh.setRange(0, 65535)
        self.spin_ssh.setValue(max(0, self.settings.ssh_port))
        form.addRow(t("vm_settings.ssh_port"), self.spin_ssh)

        self.txt_mac = QLineEdit()
        self.txt_mac.setText(self.settings.mac_address)
        self.txt_mac.setPlaceholderText("52:54:00:12:34:56")
        form.addRow(t("vm_settings.mac_address"), self.txt_mac)

        self.txt_forwards = QTextEdit()
        self.txt_forwards.setPlainText("\n".join(self.settings.forwards or []))
        self.txt_forwards.setPlaceholderText(t("vm_settings.forwards_placeholder"))
        self.txt_forwards.setMaximumHeight(90)
        form.addRow(t("vm_settings.forwards"), self.txt_forwards)
        self._add_inline_hint(form, "vm_settings.hint.forwards")

        layout.addStretch()
        return scroll

    def _build_devices_tab(self) -> QWidget:
        scroll, layout = self._make_tab()

        # USB passthrough
        form = self._add_card(
            layout,
            "vm_settings.card.usb",
            "vm_settings.hint.usb",
        )
        usb_frame = QFrame()
        usb_layout = QHBoxLayout(usb_frame)
        usb_layout.setContentsMargins(0, 0, 0, 0)
        usb_layout.setSpacing(8)
        self.cmb_usb = QComboBox()
        usb_layout.addWidget(self.cmb_usb, 1)
        self.btn_usb_toggle = QPushButton(t("vm_settings.btn_usb_toggle"))
        self.btn_usb_toggle.setObjectName("secondaryBtn")
        self.btn_usb_toggle.clicked.connect(self._handle_usb_toggle)
        usb_layout.addWidget(self.btn_usb_toggle)
        self.btn_usb_refresh = QPushButton(t("vm_settings.btn_refresh"))
        self.btn_usb_refresh.setObjectName("ghostBtn")
        self.btn_usb_refresh.clicked.connect(self._reload_usb_devices)
        usb_layout.addWidget(self.btn_usb_refresh)
        form.addRow("", usb_frame)

        # Host disks passthrough
        form = self._add_card(
            layout,
            "vm_settings.card.host_disks",
            "vm_settings.hint.host_disks",
        )
        disks_frame = QFrame()
        disks_layout = QHBoxLayout(disks_frame)
        disks_layout.setContentsMargins(0, 0, 0, 0)
        disks_layout.setSpacing(8)
        self.cmb_host_disks = QComboBox()
        disks_layout.addWidget(self.cmb_host_disks, 1)
        self.btn_disk_toggle = QPushButton(t("vm_settings.btn_disk_toggle"))
        self.btn_disk_toggle.setObjectName("secondaryBtn")
        self.btn_disk_toggle.clicked.connect(self._handle_disk_toggle)
        disks_layout.addWidget(self.btn_disk_toggle)
        self.btn_disk_refresh = QPushButton(t("vm_settings.btn_refresh"))
        self.btn_disk_refresh.setObjectName("ghostBtn")
        self.btn_disk_refresh.clicked.connect(self._reload_host_disks)
        disks_layout.addWidget(self.btn_disk_refresh)
        form.addRow("", disks_frame)

        # Shared host folder (vvfat USB drive)
        form = self._add_card(
            layout,
            "vm_settings.card.shared_folder",
            "vm_settings.hint.shared_folder",
            object_name="folderShareCard",
        )
        folder_frame = QFrame()
        folder_layout = QHBoxLayout(folder_frame)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.setSpacing(8)
        self.txt_shared_folder = QLineEdit()
        self.txt_shared_folder.setText(getattr(self.settings, "shared_folder", "") or "")
        self.txt_shared_folder.setPlaceholderText(
            t("vm_settings.shared_folder_placeholder")
        )
        self.txt_shared_folder.textChanged.connect(self._on_shared_folder_changed)
        folder_layout.addWidget(self.txt_shared_folder, 1)
        self.btn_browse_shared_folder = QPushButton(
            t("vm_settings.btn_browse_folder")
        )
        self.btn_browse_shared_folder.setObjectName("secondaryBtn")
        self.btn_browse_shared_folder.clicked.connect(self._handle_browse_shared_folder)
        folder_layout.addWidget(self.btn_browse_shared_folder)
        self.btn_clear_shared_folder = QPushButton(
            t("vm_settings.btn_clear_folder")
        )
        self.btn_clear_shared_folder.setObjectName("ghostBtn")
        self.btn_clear_shared_folder.clicked.connect(self._handle_clear_shared_folder)
        folder_layout.addWidget(self.btn_clear_shared_folder)
        form.addRow(t("vm_settings.shared_folder_path"), folder_frame)

        self.lbl_shared_folder_status = QLabel()
        self.lbl_shared_folder_status.setObjectName("settingsStatusMuted")
        self.lbl_shared_folder_status.setWordWrap(True)
        form.addRow("", self.lbl_shared_folder_status)
        self._update_shared_folder_status()

        layout.addStretch()
        return scroll

    def _build_advanced_tab(self) -> QWidget:
        scroll, layout = self._make_tab()

        form = self._add_card(
            layout,
            "vm_settings.card.logs",
            "vm_settings.hint.logs",
        )

        self.spin_stop_timeout = QSpinBox()
        self.spin_stop_timeout.setRange(0, 3600)
        self.spin_stop_timeout.setSuffix(" s")
        self.spin_stop_timeout.setValue(max(0, self.settings.stop_timeout_secs))
        form.addRow(t("vm_settings.stop_timeout"), self.spin_stop_timeout)

        self.chk_logs = QCheckBox(t("vm_settings.logs_enabled"))
        self.chk_logs.setChecked(self.settings.logs_enabled)
        form.addRow("", self.chk_logs)

        self.txt_log_level = QLineEdit()
        self.txt_log_level.setText(self.settings.log_level or "info")
        self.txt_log_level.setPlaceholderText("info")
        form.addRow(t("vm_settings.log_level"), self.txt_log_level)

        form = self._add_card(
            layout,
            "vm_settings.card.advanced",
            "vm_settings.hint.advanced",
        )

        self.txt_extra_args = QLineEdit()
        self.txt_extra_args.setText(self.settings.extra_args)
        self.txt_extra_args.setPlaceholderText("-device ...")
        form.addRow(t("vm_settings.extra_args"), self.txt_extra_args)

        self.txt_extra_env = QTextEdit()
        self.txt_extra_env.setPlainText(_format_env_text(self.settings.extra_env))
        self.txt_extra_env.setPlaceholderText("REIMS_VGPU_WINDOW=0")
        self.txt_extra_env.setMaximumHeight(110)
        form.addRow(t("vm_settings.extra_env"), self.txt_extra_env)

        layout.addStretch()
        return scroll

    def _build_vgpu_tab(self) -> QWidget:
        scroll, layout = self._make_tab()

        form = self._add_card(
            layout,
            "vm_settings.card.vgpu",
            "vm_settings.hint.vgpu",
        )

        self.cmb_vgpu_version = QComboBox()
        self.cmb_vgpu_version.addItem(t("vm_settings.vgpu.system"), "")
        try:
            versions = list(self.client.list_vgpu_versions())
        except Exception as exc:
            logger.debug("Could not list reims-vgpu versions: %s", exc)
            versions = []
        for version in versions:
            vid = str(version.get("id") or "")
            caps = version.get("capabilities") if isinstance(version, dict) else None
            if vid == "system":
                if isinstance(caps, dict):
                    self._vgpu_caps[""] = caps
                continue
            if not vid:
                continue
            if isinstance(caps, dict):
                self._vgpu_caps[vid] = caps
            label = str(version.get("label") or vid)
            text = f"{label} ({vid})" if label != vid else vid
            self.cmb_vgpu_version.addItem(text, vid)
        try:
            self.cmb_vgpu_version.currentIndexChanged.connect(self._handle_vgpu_version_changed)
        except Exception:
            pass
        try:
            current = self.client.get_vm_vgpu_version(self.vm_name) or ""
        except Exception:
            current = ""
        idx = self.cmb_vgpu_version.findData(current) if hasattr(self.cmb_vgpu_version, "findData") else -1
        if isinstance(idx, int) and idx >= 0:
            self.cmb_vgpu_version.setCurrentIndex(idx)
        form.addRow(t("vm_settings.vgpu.version"), self.cmb_vgpu_version)

        try:
            gg_default = self.client.get_golden_gate_default_version() or ""
        except Exception:
            gg_default = ""
        self.chk_vgpu_default = QCheckBox(t("vm_settings.vgpu.make_default"))
        self.chk_vgpu_default.setChecked(bool(gg_default and gg_default == current))
        form.addRow("", self.chk_vgpu_default)

        self.lbl_vgpu_default = QLabel(
            t("vm_settings.vgpu.current_default", version=gg_default or t("vm_settings.vgpu.system"))
        )
        self.lbl_vgpu_default.setObjectName("settingsHint")
        self.lbl_vgpu_default.setWordWrap(True)
        form.addRow("", self.lbl_vgpu_default)

        self.lbl_vgpu_caps = QLabel("")
        self.lbl_vgpu_caps.setObjectName("settingsHint")
        self.lbl_vgpu_caps.setWordWrap(True)
        form.addRow("", self.lbl_vgpu_caps)

        self.btn_test_vgpu = QPushButton(t("vm_settings.vgpu.btn_test"))
        self.btn_test_vgpu.setObjectName("secondaryBtn")
        self.btn_test_vgpu.clicked.connect(self._handle_test_vgpu)
        form.addRow("", self.btn_test_vgpu)

        layout.addStretch()
        return scroll

    def _handle_vgpu_version_changed(self, *_args) -> None:
        self._apply_vgpu_capabilities(self._caps_for_version(self._selected_vgpu_version()))

    def _caps_for_version(self, version_id: str) -> Optional[Dict]:
        caps = self._vgpu_caps.get(version_id or "")
        if caps is None:
            caps = self._vgpu_caps.get("")
        return caps

    @staticmethod
    def _set_enabled(widget, enabled: bool) -> None:
        if widget is None:
            return
        try:
            widget.setEnabled(bool(enabled))
        except Exception:
            pass

    def _apply_vgpu_capabilities(self, caps: Optional[Dict]) -> None:
        supports = (caps or {}).get("supports") or {}
        if not supports:
            return
        mapping = {
            "set_gpu": ["cmb_gpu"],
            "set_displays": ["spin_displays"],
            "set_resolution": ["txt_resolution"],
            "set_refresh_rate": ["txt_refresh_rate"],
            "set_capture": ["chk_capture"],
            "set_audio": ["chk_audio"],
            "set_audio_backend": ["cmb_audio_backend"],
            "set_network": ["chk_network"],
            "set_ssh_port": ["spin_ssh"],
            "set_mac": ["txt_mac"],
            "set_forward": ["txt_forwards"],
            "set_disk_controller": ["cmb_disk_ctrl"],
            "set_stop_timeout": ["spin_stop_timeout"],
            "set_logs": ["chk_logs"],
            "set_log_level": ["txt_log_level"],
            "set_extra_args": ["txt_extra_args"],
            "set_env": ["txt_extra_env"],
            "update_opencore": ["btn_opencore"],
            "insert": ["btn_insert"],
            "eject": ["btn_eject"],
            "report": ["btn_report"],
        }
        disabled: List[str] = []
        for key, attr_names in mapping.items():
            supported = bool(supports.get(key, True))
            for attr in attr_names:
                self._set_enabled(getattr(self, attr, None), supported)
            if not supported:
                disabled.append(key)
        if hasattr(self, "lbl_vgpu_caps"):
            try:
                self.lbl_vgpu_caps.setText(
                    t("vm_settings.vgpu.caps_hint") if disabled else ""
                )
            except Exception:
                pass

    def _handle_test_vgpu(self) -> None:
        try:
            dlg = VgpuTestDialog(self.vm_name, self.client, parent=self)
            dlg.exec()
            self._reload_vgpu_combo()
        except Exception as exc:
            QMessageBox.warning(self, t("vm_settings.card.vgpu"), str(exc))

    def _reload_vgpu_combo(self) -> None:
        try:
            current = self.client.get_vm_vgpu_version(self.vm_name) or ""
            idx = self.cmb_vgpu_version.findData(current)
            if isinstance(idx, int) and idx >= 0:
                self.cmb_vgpu_version.setCurrentIndex(idx)
            gg_default = self.client.get_golden_gate_default_version() or ""
            self.lbl_vgpu_default.setText(
                t("vm_settings.vgpu.current_default", version=gg_default or t("vm_settings.vgpu.system"))
            )
            self._apply_vgpu_capabilities(self._caps_for_version(self._selected_vgpu_version()))
        except Exception as exc:
            logger.debug("Could not refresh reims-vgpu version controls: %s", exc)

    def _selected_vgpu_version(self) -> str:
        try:
            data = self.cmb_vgpu_version.currentData()
            return str(data) if data else ""
        except Exception:
            return ""

    def _build_maintenance_tab(self) -> QWidget:
        scroll, layout = self._make_tab()

        form = self._add_card(
            layout,
            "vm_settings.card.installer",
            "vm_settings.hint.installer",
        )
        installer_frame = QFrame()
        installer_layout = QHBoxLayout(installer_frame)
        installer_layout.setContentsMargins(0, 0, 0, 0)
        installer_layout.setSpacing(8)
        self.txt_installer_path = QLineEdit()
        self.txt_installer_path.setPlaceholderText("/path/to/BaseSystem.dmg")
        installer_layout.addWidget(self.txt_installer_path, 1)
        self.btn_insert = QPushButton(t("vm_settings.btn_insert_installer"))
        self.btn_insert.setObjectName("secondaryBtn")
        self.btn_insert.clicked.connect(self._handle_insert_installer)
        installer_layout.addWidget(self.btn_insert)
        form.addRow(t("vm_settings.installer"), installer_frame)

        self.btn_eject = QPushButton(t("vm_settings.btn_eject_installer"))
        self.btn_eject.clicked.connect(self._handle_eject)
        form.addRow("", self.btn_eject)

        self.chk_boot_selection = QCheckBox(t("vm_settings.boot_selection"))
        form.addRow("", self.chk_boot_selection)

        form = self._add_card(
            layout,
            "vm_settings.card.maintenance",
            "vm_settings.hint.maintenance",
        )
        maint_frame = QFrame()
        maint_layout = QHBoxLayout(maint_frame)
        maint_layout.setContentsMargins(0, 0, 0, 0)
        maint_layout.setSpacing(8)

        self.btn_snapshots = QPushButton(t("vm_settings.btn_snapshots"))
        self.btn_snapshots.clicked.connect(self._handle_snapshots)
        maint_layout.addWidget(self.btn_snapshots)

        self.btn_opencore = QPushButton(t("vm_settings.btn_update_opencore"))
        self.btn_opencore.clicked.connect(self._handle_update_opencore)
        maint_layout.addWidget(self.btn_opencore)

        self.btn_report = QPushButton(t("vm_settings.btn_report"))
        self.btn_report.clicked.connect(self._handle_report)
        maint_layout.addWidget(self.btn_report)
        maint_layout.addStretch()

        form.addRow("", maint_frame)

        layout.addStretch()
        return scroll

    # ------------------------------------------------------- shared folder
    def _on_shared_folder_changed(self, *_args) -> None:
        self._update_shared_folder_status()

    def _update_shared_folder_status(self) -> None:
        path = (self.txt_shared_folder.text() or "").strip()
        if not path:
            text = t("vm_settings.shared_folder_empty")
            object_name = "settingsStatusMuted"
        elif "," in path or not os.path.isabs(path) or not os.path.isdir(path):
            text = t("vm_settings.shared_folder_invalid")
            object_name = "settingsStatusWarn"
        else:
            text = t("vm_settings.shared_folder_ok")
            object_name = "settingsStatusOk"
        self.lbl_shared_folder_status.setText(text)
        self.lbl_shared_folder_status.setObjectName(object_name)
        try:
            style = self.lbl_shared_folder_status.style()
            style.unpolish(self.lbl_shared_folder_status)
            style.polish(self.lbl_shared_folder_status)
        except Exception:
            pass

    def _handle_browse_shared_folder(self, *_args) -> None:
        current = (self.txt_shared_folder.text() or "").strip()
        start = current if os.path.isdir(current) else str(Path.home())
        try:
            chosen = QFileDialog.getExistingDirectory(
                self, t("vm_settings.btn_browse_folder"), start
            )
        except Exception as exc:
            logger.debug("Could not open folder picker: %s", exc)
            chosen = ""
        if isinstance(chosen, str) and chosen.strip():
            self.txt_shared_folder.setText(chosen.strip())
            self._update_shared_folder_status()

    def _handle_clear_shared_folder(self, *_args) -> None:
        self.txt_shared_folder.setText("")
        self._update_shared_folder_status()

    def _shared_folder_is_valid(self) -> bool:
        path = (self.txt_shared_folder.text() or "").strip()
        if not path:
            return True
        if "," in path or not os.path.isabs(path) or not os.path.isdir(path):
            QMessageBox.warning(
                self,
                t("vm_settings.card.shared_folder"),
                t("vm_settings.shared_folder_invalid"),
            )
            return False
        return True

    def _handle_save(self, *_args) -> None:
        if not self._shared_folder_is_valid():
            return
        try:
            selected = self._selected_vgpu_version()
            self.client.set_vm_vgpu_version(self.vm_name, selected or None)
            if self.chk_vgpu_default.isChecked():
                self.client.set_golden_gate_default_version(selected or None)
        except Exception as exc:
            QMessageBox.warning(self, t("vm_settings.card.vgpu"), str(exc))
            return
        self.accept()

    # ------------------------------------------------------------ maintenance
    def _handle_eject(self) -> None:
        try:
            msg = self.client.eject_installer(self.vm_name)
            QMessageBox.information(self, t("vm_settings.maintenance"), msg or "OK")
        except Exception as e:
            QMessageBox.warning(self, t("vm_settings.maintenance"), str(e))

    def _handle_insert_installer(self) -> None:
        path = (self.txt_installer_path.text() or "").strip()
        if not path:
            return
        try:
            msg = self.client.insert_installer(self.vm_name, path)
            self.txt_installer_path.setText("")
            QMessageBox.information(self, t("vm_settings.maintenance"), msg or "OK")
        except Exception as e:
            QMessageBox.warning(self, t("vm_settings.maintenance"), str(e))

    def _handle_snapshots(self) -> None:
        try:
            dlg = SnapshotsDialog(
                vm_name=self.vm_name,
                client=self.client,
                parent=self,
            )
            dlg.exec()
        except Exception as e:
            QMessageBox.warning(self, t("vm_settings.maintenance"), str(e))

    def _handle_update_opencore(self) -> None:
        try:
            boot_selection = True if bool(self.chk_boot_selection.isChecked()) else None
            msg = self.client.update_opencore(self.vm_name, boot_selection=boot_selection)
            QMessageBox.information(self, t("vm_settings.maintenance"), msg or "OK")
        except Exception as e:
            QMessageBox.warning(self, t("vm_settings.maintenance"), str(e))

    def _populate_usb_combo(self) -> None:
        combo = self.cmb_usb
        if hasattr(combo, "clear"):
            combo.clear()
        for dev in self._usb_devices:
            mark = "✓" if dev.get("attached") else "○"
            label = f"{mark} {dev.get('name', '')} ({dev.get('id', '')})"
            if dev.get("port"):
                label += f" [{dev['port']}]"
            combo.addItem(label, dev.get("id", ""))

    def _reload_usb_devices(self) -> None:
        try:
            self._usb_devices = list(self.client.list_usb_devices(self.vm_name))
        except Exception as e:
            self._usb_devices = []
            logger.debug("Could not list USB devices: %s", e)
        self._populate_usb_combo()

    def _populate_disks_combo(self) -> None:
        combo = self.cmb_host_disks
        if hasattr(combo, "clear"):
            combo.clear()
        for disk in self._host_disks:
            mark = "✓" if disk.get("attached") else "○"
            combo.addItem(f"{mark} {disk.get('name', '')} ({disk.get('path', '')})", disk.get("path", ""))

    def _reload_host_disks(self) -> None:
        try:
            self._host_disks = list(self.client.list_host_disks(self.vm_name))
        except Exception as e:
            self._host_disks = []
            logger.debug("Could not list host disks: %s", e)
        self._populate_disks_combo()

    def _selected_device(self, devices: List[Dict]) -> Optional[Dict]:
        if not devices:
            return None
        combo = self.cmb_usb if devices is self._usb_devices else self.cmb_host_disks
        try:
            idx = int(combo.currentIndex())
        except Exception:
            idx = 0
        if 0 <= idx < len(devices):
            return devices[idx]
        return devices[0]

    def _handle_usb_toggle(self) -> None:
        dev = self._selected_device(self._usb_devices)
        if not dev:
            return
        dev_id = str(dev.get("id") or "")
        if not dev_id:
            return
        try:
            if dev.get("attached"):
                self.client.change_usb_devices(self.vm_name, remove=[dev_id])
            else:
                self.client.change_usb_devices(self.vm_name, add=[dev_id])
            self._reload_usb_devices()
        except Exception as e:
            QMessageBox.warning(self, t("vm_settings.usb_devices"), str(e))

    def _handle_disk_toggle(self) -> None:
        disk = self._selected_device(self._host_disks)
        if not disk:
            return
        path = str(disk.get("path") or "")
        if not path:
            return
        try:
            if disk.get("attached"):
                self.client.change_host_disks(self.vm_name, remove=[path])
            else:
                self.client.change_host_disks(self.vm_name, add=[path])
            self._reload_host_disks()
        except Exception as e:
            QMessageBox.warning(self, t("vm_settings.host_disks"), str(e))

    def _handle_report(self) -> None:
        try:
            path = self.client.generate_report(self.vm_name)
            QMessageBox.information(self, t("vm_settings.maintenance"), path)
        except Exception as e:
            QMessageBox.warning(self, t("vm_settings.maintenance"), str(e))

    def _handle_expand_disk(self) -> None:
        add_gb = int(self.spin_expand_gb.value())
        confirm = QMessageBox.question(
            self,
            t("vm_settings.expand_disk_title"),
            t("vm_settings.expand_disk_confirm", name=self.vm_name, gb=add_gb),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            new_size = self.client.resize_vm_disk(self.vm_name, add_gb=add_gb)
            self.disk_size_gb = new_size
            self.disk_resized = True
            self.lbl_disk_size.setText(f"{new_size:.0f} GB")
            QMessageBox.information(
                self,
                t("vm_settings.expand_disk_title"),
                t("vm_settings.expand_disk_success", size=f"{new_size:.0f}"),
            )
        except Exception as e:
            QMessageBox.warning(self, t("vm_settings.expand_disk_title"), str(e))

    def get_settings(self) -> VmSettings:
        gfx_data = self.cmb_graphics.currentData() if hasattr(self.cmb_graphics, "currentData") else "reims-vgpu"
        gpu_data = self.cmb_gpu.currentData() if hasattr(self.cmb_gpu, "currentData") else ""
        ctrl_data = self.cmb_disk_ctrl.currentData() if hasattr(self.cmb_disk_ctrl, "currentData") else "ahci"
        ab_data = self.cmb_audio_backend.currentData() if hasattr(self.cmb_audio_backend, "currentData") else "auto"
        return VmSettings(
            cpus=int(self.spin_cpus.value()),
            memory_mib=int(self.spin_memory.value()),
            graphics=str(gfx_data or "reims-vgpu"),
            gpu_name=str(gpu_data) if gpu_data else None,
            displays=int(self.spin_displays.value()),
            resolution=(self.txt_resolution.text() or "1920x1080").strip(),
            refresh_rate=(self.txt_refresh_rate.text() or "").strip(),
            borderless=True,  # sempre tela cheia
            capture=bool(self.chk_capture.isChecked()),
            audio_enabled=bool(self.chk_audio.isChecked()),
            audio_backend=str(ab_data or "auto"),
            network_enabled=bool(self.chk_network.isChecked()),
            ssh_port=int(self.spin_ssh.value()),
            mac_address=(self.txt_mac.text() or "").strip(),
            forwards=[
                line.strip()
                for line in (self.txt_forwards.toPlainText() or "").splitlines()
                if line.strip()
            ],
            disk_controller=str(ctrl_data or "ahci"),
            logs_enabled=bool(self.chk_logs.isChecked()),
            log_level=(self.txt_log_level.text() or "info").strip(),
            stop_timeout_secs=int(self.spin_stop_timeout.value()),
            extra_args=(self.txt_extra_args.text() or "").strip(),
            shared_folder=(self.txt_shared_folder.text() or "").strip(),
            extra_env=_parse_env_text(self.txt_extra_env.toPlainText()),
        )

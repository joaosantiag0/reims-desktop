from __future__ import annotations
import logging
from typing import Dict, List, Optional

from reims_gui.qt_compat import Qt, QtWidgets
QCheckBox = QtWidgets.QCheckBox
QComboBox = QtWidgets.QComboBox
QDialog = QtWidgets.QDialog
QFormLayout = QtWidgets.QFormLayout
QFrame = QtWidgets.QFrame
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QLineEdit = QtWidgets.QLineEdit
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QScrollArea = QtWidgets.QScrollArea
QSpinBox = QtWidgets.QSpinBox
QTextEdit = QtWidgets.QTextEdit
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import GpuDevice, VmSettings
from reims_gui.i18n.translator import t
from reims_gui.ui.dialogs.snapshots_dialog import SnapshotsDialog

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
    """Dialog to edit all `reims-ctl set` settings and maintenance actions for a VM."""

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
        self.setWindowTitle(t("vm_settings.title", name=vm_name))
        self.setMinimumWidth(560)
        self.resize(600, 660)
        self._init_ui()

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        title = QLabel(t("vm_settings.title", name=self.vm_name))
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #FFFFFF;")
        root.addWidget(title)

        subtitle = QLabel(t("vm_settings.subtitle"))
        subtitle.setStyleSheet("font-size: 11px; color: #94A3B8;")
        root.addWidget(subtitle)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.viewport().setStyleSheet("background: transparent;")
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        form = QFormLayout(container)
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(14)

        # vCPUs
        self.spin_cpus = QSpinBox()
        self.spin_cpus.setRange(1, 256)
        self.spin_cpus.setValue(self.settings.cpus)
        form.addRow(t("vm_settings.cpus"), self.spin_cpus)

        # RAM (MiB)
        self.spin_memory = QSpinBox()
        self.spin_memory.setRange(2048, 262144)
        self.spin_memory.setSingleStep(1024)
        self.spin_memory.setSuffix(" MiB")
        self.spin_memory.setValue(max(2048, self.settings.memory_mib))
        form.addRow(t("vm_settings.memory_mib"), self.spin_memory)

        # Graphics
        self.cmb_graphics = QComboBox()
        self.cmb_graphics.addItem("reims-vgpu (Vulkan)", "reims-vgpu")
        self.cmb_graphics.addItem("vmware-svga", "vmware-svga")
        idx_gfx = self.cmb_graphics.findData(self.settings.graphics)
        if isinstance(idx_gfx, int) and idx_gfx >= 0:
            self.cmb_graphics.setCurrentIndex(idx_gfx)
        form.addRow(t("vm_settings.graphics"), self.cmb_graphics)

        # GPU
        self.cmb_gpu = QComboBox()
        self.cmb_gpu.addItem(t("wizard.gpu.auto"), "")
        for gpu in self.available_gpus:
            self.cmb_gpu.addItem(gpu.name, gpu.name)
        if self.settings.gpu_name:
            idx_gpu = self.cmb_gpu.findData(self.settings.gpu_name)
            if isinstance(idx_gpu, int) and idx_gpu >= 0:
                self.cmb_gpu.setCurrentIndex(idx_gpu)
        form.addRow(t("vm_settings.gpu"), self.cmb_gpu)

        # Displays (1-4)
        self.spin_displays = QSpinBox()
        self.spin_displays.setRange(1, 4)
        self.spin_displays.setValue(max(1, min(4, self.settings.displays)))
        form.addRow(t("vm_settings.displays"), self.spin_displays)

        # Resolution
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

        # Disk controller
        self.cmb_disk_ctrl = QComboBox()
        for ctrl in ("ahci", "nvme", "virtio"):
            self.cmb_disk_ctrl.addItem(ctrl.upper(), ctrl)
        idx_ctrl = self.cmb_disk_ctrl.findData(self.settings.disk_controller)
        if isinstance(idx_ctrl, int) and idx_ctrl >= 0:
            self.cmb_disk_ctrl.setCurrentIndex(idx_ctrl)
        form.addRow(t("vm_settings.disk_controller"), self.cmb_disk_ctrl)

        # Virtual disk expand row
        disk_frame = QFrame()
        disk_layout = QHBoxLayout(disk_frame)
        disk_layout.setContentsMargins(0, 0, 0, 0)
        disk_layout.setSpacing(8)

        size_str = f"{self.disk_size_gb:.0f} GB" if self.disk_size_gb else "Auto"
        self.lbl_disk_size = QLabel(size_str)
        self.lbl_disk_size.setStyleSheet("color: #CBD5E1; font-weight: 600;")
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

        # Audio enabled + backend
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

        # Network enabled + SSH port + MAC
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
        self.txt_forwards.setPlaceholderText(
            t("vm_settings.forwards_placeholder")
        )
        self.txt_forwards.setMaximumHeight(70)
        form.addRow(t("vm_settings.forwards"), self.txt_forwards)

        # Stop timeout
        self.spin_stop_timeout = QSpinBox()
        self.spin_stop_timeout.setRange(0, 3600)
        self.spin_stop_timeout.setSuffix(" s")
        self.spin_stop_timeout.setValue(max(0, self.settings.stop_timeout_secs))
        form.addRow(t("vm_settings.stop_timeout"), self.spin_stop_timeout)

        # Logs + level
        self.chk_logs = QCheckBox(t("vm_settings.logs_enabled"))
        self.chk_logs.setChecked(self.settings.logs_enabled)
        form.addRow("", self.chk_logs)

        self.txt_log_level = QLineEdit()
        self.txt_log_level.setText(self.settings.log_level or "info")
        self.txt_log_level.setPlaceholderText("info")
        form.addRow(t("vm_settings.log_level"), self.txt_log_level)

        # Extra QEMU args & Env
        self.txt_extra_args = QLineEdit()
        self.txt_extra_args.setText(self.settings.extra_args)
        form.addRow(t("vm_settings.extra_args"), self.txt_extra_args)

        self.txt_extra_env = QTextEdit()
        self.txt_extra_env.setPlainText(_format_env_text(self.settings.extra_env))
        self.txt_extra_env.setMaximumHeight(80)
        form.addRow(t("vm_settings.extra_env"), self.txt_extra_env)

        # Installer attach / eject, snapshots, update OpenCore, report
        installer_frame = QFrame()
        installer_layout = QHBoxLayout(installer_frame)
        installer_layout.setContentsMargins(0, 4, 0, 0)
        installer_layout.setSpacing(8)
        self.txt_installer_path = QLineEdit()
        self.txt_installer_path.setPlaceholderText("/path/to/BaseSystem.dmg")
        installer_layout.addWidget(self.txt_installer_path)
        self.btn_insert = QPushButton(t("vm_settings.btn_insert_installer"))
        self.btn_insert.clicked.connect(self._handle_insert_installer)
        installer_layout.addWidget(self.btn_insert)
        form.addRow(t("vm_settings.installer"), installer_frame)

        self.chk_boot_selection = QCheckBox(t("vm_settings.boot_selection"))
        form.addRow("", self.chk_boot_selection)

        maint_frame = QFrame()
        maint_layout = QHBoxLayout(maint_frame)
        maint_layout.setContentsMargins(0, 4, 0, 0)
        maint_layout.setSpacing(8)

        self.btn_eject = QPushButton(t("vm_settings.btn_eject_installer"))
        self.btn_eject.clicked.connect(self._handle_eject)
        maint_layout.addWidget(self.btn_eject)

        self.btn_snapshots = QPushButton(t("vm_settings.btn_snapshots"))
        self.btn_snapshots.clicked.connect(self._handle_snapshots)
        maint_layout.addWidget(self.btn_snapshots)

        self.btn_opencore = QPushButton(t("vm_settings.btn_update_opencore"))
        self.btn_opencore.clicked.connect(self._handle_update_opencore)
        maint_layout.addWidget(self.btn_opencore)

        self.btn_report = QPushButton(t("vm_settings.btn_report"))
        self.btn_report.clicked.connect(self._handle_report)
        maint_layout.addWidget(self.btn_report)

        form.addRow(t("vm_settings.maintenance"), maint_frame)

        # USB passthrough
        usb_frame = QFrame()
        usb_layout = QHBoxLayout(usb_frame)
        usb_layout.setContentsMargins(0, 4, 0, 0)
        usb_layout.setSpacing(8)
        self.cmb_usb = QComboBox()
        usb_layout.addWidget(self.cmb_usb)
        self.btn_usb_toggle = QPushButton(t("vm_settings.btn_usb_toggle"))
        self.btn_usb_toggle.clicked.connect(self._handle_usb_toggle)
        usb_layout.addWidget(self.btn_usb_toggle)
        self.btn_usb_refresh = QPushButton(t("vm_settings.btn_refresh"))
        self.btn_usb_refresh.clicked.connect(self._reload_usb_devices)
        usb_layout.addWidget(self.btn_usb_refresh)
        form.addRow(t("vm_settings.usb_devices"), usb_frame)

        # Host disks passthrough
        disks_frame = QFrame()
        disks_layout = QHBoxLayout(disks_frame)
        disks_layout.setContentsMargins(0, 4, 0, 0)
        disks_layout.setSpacing(8)
        self.cmb_host_disks = QComboBox()
        disks_layout.addWidget(self.cmb_host_disks)
        self.btn_disk_toggle = QPushButton(t("vm_settings.btn_disk_toggle"))
        self.btn_disk_toggle.clicked.connect(self._handle_disk_toggle)
        disks_layout.addWidget(self.btn_disk_toggle)
        self.btn_disk_refresh = QPushButton(t("vm_settings.btn_refresh"))
        self.btn_disk_refresh.clicked.connect(self._reload_host_disks)
        disks_layout.addWidget(self.btn_disk_refresh)
        form.addRow(t("vm_settings.host_disks"), disks_frame)

        self._reload_usb_devices()
        self._reload_host_disks()

        scroll.setWidget(container)
        root.addWidget(scroll)

        # Dialog buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.btn_cancel = QPushButton(t("wizard.btn.cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self.btn_cancel)

        self.btn_save = QPushButton(t("vm_settings.btn_save"))
        self.btn_save.setObjectName("primaryBtn")
        self.btn_save.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_save)
        root.addLayout(btn_row)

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
            extra_env=_parse_env_text(self.txt_extra_env.toPlainText()),
        )

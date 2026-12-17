from __future__ import annotations
from typing import List, Optional, Tuple

from reims_gui.qt_compat import Qt, QtWidgets
QCheckBox = QtWidgets.QCheckBox
QComboBox = QtWidgets.QComboBox
QDialog = QtWidgets.QDialog
QFormLayout = QtWidgets.QFormLayout
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QLineEdit = QtWidgets.QLineEdit
QPushButton = QtWidgets.QPushButton
QScrollArea = QtWidgets.QScrollArea
QSlider = QtWidgets.QSlider
QSpinBox = QtWidgets.QSpinBox
QTextEdit = QtWidgets.QTextEdit
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

from reims_gui.core.models import GpuDevice, NewVmRequest
from reims_gui.core.system_stats import SystemStatsSampler
from reims_gui.i18n.translator import t


def compute_ram_bounds_gb(host_ram_gb: Optional[float]) -> Tuple[int, int, int]:
    """Return (min_gb, max_gb, default_gb) capped to avoid host OOM kills.

    QEMU allocates guest RAM with memfd + prealloc, so assigning >= 100% of host
    RAM causes the Linux OOM killer to terminate QEMU mid-installation.
    """
    min_gb = 4
    if host_ram_gb is None or host_ram_gb <= 0:
        return min_gb, 32, 8

    # Leave ~3 GiB for the Linux host, Xorg/desktop, and Vulkan/udmabuf buffers.
    max_gb = max(min_gb, min(32, int(host_ram_gb) - 3))
    default_gb = max(min_gb, min(16, max_gb, int(round(host_ram_gb / 2.0))))
    return min_gb, max_gb, default_gb


def _detect_host_ram_gb() -> Optional[float]:
    sample = SystemStatsSampler().sample()
    return sample.ram_total_gb if sample is not None else None


class NewVmDialog(QDialog):
    """Dialog wizard to create and configure a new macOS Virtual Machine."""

    def __init__(
        self,
        available_gpus: List[GpuDevice],
        parent=None,
        host_ram_gb: Optional[float] = None,
    ):
        super().__init__(parent)
        self.available_gpus = available_gpus
        self.host_ram_gb = host_ram_gb if host_ram_gb is not None else _detect_host_ram_gb()
        self.setWindowTitle(t("wizard.title"))
        self.setMinimumWidth(440)
        self._init_ui()

    def _init_ui(self):
        self._advanced_open = False
        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(20, 20, 20, 20)

        # Title
        title_lbl = QLabel(t("wizard.title"))
        title_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #FFFFFF;")
        layout.addWidget(title_lbl)

        form = QFormLayout()
        form.setVerticalSpacing(14)
        form.setHorizontalSpacing(16)

        # Name
        self.txt_name = QLineEdit()
        self.txt_name.setPlaceholderText("ex: macOS-Tahoe-Work")
        self.txt_name.setText("macOS-Tahoe")
        form.addRow(t("wizard.field.name"), self.txt_name)

        # macOS Version
        self.cmb_version = QComboBox()
        self.cmb_version.addItems([
            "macOS 26 Tahoe (Mais Recente)",
            "macOS 15 Sequoia",
            "macOS 14 Sonoma",
            "macOS 13 Ventura",
        ])
        form.addRow(t("wizard.field.release"), self.cmb_version)

        # Offline installer
        self.chk_offline = QCheckBox(t("wizard.field.offline"))
        self.chk_offline.setChecked(False)
        form.addRow("", self.chk_offline)

        # CPU Cores
        cpu_layout = QHBoxLayout()
        self.slider_cpu = QSlider(Qt.Orientation.Horizontal)
        self.slider_cpu.setRange(2, 16)
        self.slider_cpu.setValue(6)
        self.lbl_cpu_val = QLabel("6 Cores")
        self.lbl_cpu_val.setStyleSheet("font-weight: 600; min-width: 60px;")
        # Bound method instead of a lambda: o lambda captura o wrapper QLabel e
        # o mantém vivo depois que o Qt já o destruiu, o que emite
        # "QObject: shared QObject was deleted directly" no shutdown.
        self.slider_cpu.valueChanged.connect(self._on_cpu_changed)
        cpu_layout.addWidget(self.slider_cpu)
        cpu_layout.addWidget(self.lbl_cpu_val)
        form.addRow(t("wizard.field.cpus"), cpu_layout)

        # RAM Memory
        min_ram_gb, max_ram_gb, default_ram_gb = compute_ram_bounds_gb(self.host_ram_gb)
        ram_layout = QHBoxLayout()
        self.slider_ram = QSlider(Qt.Orientation.Horizontal)
        self.slider_ram.setRange(min_ram_gb, max_ram_gb)
        self.slider_ram.setValue(default_ram_gb)
        self.lbl_ram_val = QLabel(f"{default_ram_gb} GB")
        self.lbl_ram_val.setStyleSheet("font-weight: 600; min-width: 60px;")
        self.slider_ram.valueChanged.connect(self._on_ram_changed)
        ram_layout.addWidget(self.slider_ram)
        ram_layout.addWidget(self.lbl_ram_val)
        form.addRow(t("wizard.field.memory"), ram_layout)

        # Disk Size
        self.spin_disk = QSpinBox()
        self.spin_disk.setRange(40, 500)
        self.spin_disk.setValue(100)
        self.spin_disk.setSuffix(" GB")
        form.addRow(t("wizard.field.disk"), self.spin_disk)

        # Physical GPU
        # O item guarda o índice do GpuDevice, não o objeto Python: um dataclass
        # mantido como item data é liberado pelo shiboken no shutdown do
        # interpretador (QComboBox destruído depois do runtime Python), o que
        # emitia "QObject: shared QObject was deleted directly" e derrubava o
        # processo com SIGSEGV ao final da suíte de testes.
        self.cmb_gpu = QComboBox()
        if self.available_gpus:
            for index, gpu in enumerate(self.available_gpus):
                prefix = "★ [Padrão] " if gpu.is_default else ""
                self.cmb_gpu.addItem(f"{prefix}{gpu.name}", index)
        else:
            self.cmb_gpu.addItem("Auto / Lavapipe")
        form.addRow(t("wizard.field.gpu"), self.cmb_gpu)

        # Graphics / Displays / Resolution / Network / Audio / SSH
        self.cmb_graphics = QComboBox()
        self.cmb_graphics.addItem("reims-vgpu (Vulkan)", "reims-vgpu")
        self.cmb_graphics.addItem("vmware-svga", "vmware-svga")
        form.addRow(t("vm_settings.graphics"), self.cmb_graphics)

        self.spin_displays = QSpinBox()
        self.spin_displays.setRange(1, 4)
        self.spin_displays.setValue(1)
        form.addRow(t("vm_settings.displays"), self.spin_displays)

        self.txt_resolution = QLineEdit()
        self.txt_resolution.setText("1920x1080")
        form.addRow(t("vm_settings.resolution"), self.txt_resolution)

        self.txt_refresh_rate = QLineEdit()
        self.txt_refresh_rate.setPlaceholderText(t("vm_settings.refresh_rate_placeholder"))
        form.addRow(t("vm_settings.refresh_rate"), self.txt_refresh_rate)

        self.chk_borderless = QCheckBox(t("vm_settings.borderless"))
        self.chk_borderless.setChecked(True)
        # Sempre tela cheia: a opção de janela foi removida (não aparece no form).
        self.chk_borderless.setVisible(False)

        self.chk_audio = QCheckBox(t("vm_settings.audio_enabled"))
        self.chk_audio.setChecked(True)
        form.addRow("", self.chk_audio)

        self.chk_network = QCheckBox(t("vm_settings.network_enabled"))
        self.chk_network.setChecked(True)
        form.addRow("", self.chk_network)

        self.spin_ssh = QSpinBox()
        self.spin_ssh.setRange(0, 65535)
        self.spin_ssh.setValue(0)
        form.addRow(t("vm_settings.ssh_port"), self.spin_ssh)

        layout.addLayout(form)

        # Collapsible Advanced accordion
        self.btn_advanced = QPushButton(t("wizard.advanced.show"))
        self.btn_advanced.setStyleSheet(
            "text-align: left; padding: 6px 10px; background-color: #1E293B; "
            "border: 1px solid #334155; border-radius: 6px; font-weight: 600;"
        )
        self.btn_advanced.clicked.connect(self._toggle_advanced)
        layout.addWidget(self.btn_advanced)

        self.advanced_container = QWidget()
        adv_form = QFormLayout(self.advanced_container)
        adv_form.setVerticalSpacing(12)
        adv_form.setHorizontalSpacing(16)
        adv_form.setContentsMargins(8, 6, 8, 6)

        self.txt_installer = QLineEdit()
        self.txt_installer.setPlaceholderText("/path/to/BaseSystem.dmg")
        adv_form.addRow(t("wizard.field.custom_installer"), self.txt_installer)

        self.txt_existing_disk = QLineEdit()
        self.txt_existing_disk.setPlaceholderText("/path/to/disk.qcow2")
        adv_form.addRow(t("wizard.field.existing_disk"), self.txt_existing_disk)

        self.cmb_disk_mode = QComboBox()
        self.cmb_disk_mode.addItem("copy", "copy")
        self.cmb_disk_mode.addItem("in-place", "in-place")
        adv_form.addRow(t("wizard.field.disk_mode"), self.cmb_disk_mode)

        self.txt_mac = QLineEdit()
        self.txt_mac.setPlaceholderText("52:54:00:12:34:56")
        adv_form.addRow(t("vm_settings.mac_address"), self.txt_mac)

        self.txt_ipsw = QLineEdit()
        self.txt_ipsw.setPlaceholderText(t("wizard.field.ipsw_placeholder"))
        adv_form.addRow(t("wizard.field.ipsw"), self.txt_ipsw)

        self.txt_opencore = QLineEdit()
        self.txt_opencore.setPlaceholderText(t("wizard.field.opencore_placeholder"))
        adv_form.addRow(t("wizard.field.opencore"), self.txt_opencore)

        self.txt_prev_lang = QLineEdit()
        self.txt_prev_lang.setPlaceholderText("en-US:0")
        adv_form.addRow(t("wizard.field.prev_lang"), self.txt_prev_lang)

        self.txt_forwards = QTextEdit()
        self.txt_forwards.setPlaceholderText("tcp:0.0.0.0:1445-:445")
        self.txt_forwards.setMaximumHeight(70)
        adv_form.addRow(t("vm_settings.forwards"), self.txt_forwards)

        self.chk_logs = QCheckBox(t("vm_settings.logs_enabled"))
        self.chk_logs.setChecked(False)
        adv_form.addRow("", self.chk_logs)

        self.advanced_container.setVisible(False)
        layout.addWidget(self.advanced_container)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(10)
        btn_layout.addStretch()

        self.btn_cancel = QPushButton(t("wizard.btn.cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        btn_layout.addWidget(self.btn_cancel)

        self.btn_create = QPushButton(t("wizard.btn.create"))
        self.btn_create.setObjectName("primaryBtn")
        self.btn_create.clicked.connect(self.accept)
        btn_layout.addWidget(self.btn_create)

        layout.addLayout(btn_layout)

    def _toggle_advanced(self):
        self._advanced_open = not self._advanced_open
        self.advanced_container.setVisible(self._advanced_open)
        self.btn_advanced.setText(
            t("wizard.advanced.hide") if self._advanced_open else t("wizard.advanced.show")
        )
        if hasattr(self, "adjustSize"):
            self.adjustSize()

    def _on_cpu_changed(self, value: int) -> None:
        self.lbl_cpu_val.setText(f"{value} Cores")

    def _on_ram_changed(self, value: int) -> None:
        self.lbl_ram_val.setText(f"{value} GB")

    def _selected_gpu(self) -> Optional[GpuDevice]:
        """Resolves the GPU picked in the combo back to the dataclass."""
        data = self.cmb_gpu.currentData() if hasattr(self.cmb_gpu, "currentData") else None
        if isinstance(data, GpuDevice):
            # Compatibilidade: builds antigas podiam guardar o próprio objeto.
            return data
        if isinstance(data, int) and 0 <= data < len(self.available_gpus):
            return self.available_gpus[data]
        return None

    def get_request(self) -> NewVmRequest:
        selected_gpu = self._selected_gpu()
        # Parse version string
        ver_text = self.cmb_version.currentText()
        if "26" in ver_text or "Tahoe" in ver_text:
            release_id = "tahoe"
        elif "15" in ver_text or "Sequoia" in ver_text:
            release_id = "sequoia"
        elif "13" in ver_text or "Ventura" in ver_text:
            release_id = "ventura"
        else:
            release_id = "sonoma"

        gfx_data = self.cmb_graphics.currentData() if hasattr(self.cmb_graphics, "currentData") else "reims-vgpu"
        disk_mode_data = self.cmb_disk_mode.currentData() if hasattr(self.cmb_disk_mode, "currentData") else "copy"
        installer_txt = (self.txt_installer.text() or "").strip()
        disk_txt = (self.txt_existing_disk.text() or "").strip()
        res_txt = (self.txt_resolution.text() or "").strip()
        mac_txt = (self.txt_mac.text() or "").strip()
        refresh_txt = (self.txt_refresh_rate.text() or "").strip()
        ipsw_txt = (self.txt_ipsw.text() or "").strip()
        opencore_txt = (self.txt_opencore.text() or "").strip()
        prev_lang_txt = (self.txt_prev_lang.text() or "").strip()
        forwards = [
            line.strip()
            for line in (self.txt_forwards.toPlainText() or "").splitlines()
            if line.strip()
        ]

        return NewVmRequest(
            name=self.txt_name.text().strip() or "macOS-VM",
            macos_release=release_id,
            cpus=self.slider_cpu.value(),
            memory_mib=self.slider_ram.value() * 1024,
            disk_size_gb=self.spin_disk.value(),
            gpu=selected_gpu if isinstance(selected_gpu, GpuDevice) else None,
            use_online_installer=not bool(self.chk_offline.isChecked()),
            custom_installer_path=installer_txt or None,
            offline_installer=bool(self.chk_offline.isChecked()),
            existing_disk_path=disk_txt or None,
            disk_mode=str(disk_mode_data or "copy"),
            graphics=str(gfx_data or "reims-vgpu"),
            displays=int(self.spin_displays.value()),
            resolution=res_txt or None,
            refresh_rate=refresh_txt or None,
            borderless=True,  # sempre tela cheia
            audio_enabled=bool(self.chk_audio.isChecked()),
            network_enabled=bool(self.chk_network.isChecked()),
            ssh_port=int(self.spin_ssh.value()),
            mac_address=mac_txt or None,
            forwards=forwards,
            prev_lang=prev_lang_txt,
            ipsw=ipsw_txt or None,
            opencore_path=opencore_txt or None,
            logs_enabled=bool(self.chk_logs.isChecked()),
        )

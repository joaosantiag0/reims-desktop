"""Wizard to create and configure a new macOS Virtual Machine."""
from __future__ import annotations

import html
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from reims_gui.qt_compat import QtWidgets

QCheckBox = QtWidgets.QCheckBox
QComboBox = QtWidgets.QComboBox
QDialog = QtWidgets.QDialog
QFrame = QtWidgets.QFrame
QGridLayout = QtWidgets.QGridLayout
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QLineEdit = QtWidgets.QLineEdit
QPushButton = QtWidgets.QPushButton
QScrollArea = QtWidgets.QScrollArea
QSpinBox = QtWidgets.QSpinBox
QStackedWidget = QtWidgets.QStackedWidget
QTextEdit = QtWidgets.QTextEdit
QVBoxLayout = QtWidgets.QVBoxLayout
QWidget = QtWidgets.QWidget

from reims_gui.core.models import GpuDevice, NewVmRequest
from reims_gui.core.system_stats import SystemStatsSampler
from reims_gui.i18n.translator import t

logger = logging.getLogger(__name__)

# Unit conversions used by the RAM/disk inputs. We treat GB/MB as binary units
# (1024 MB per GB), the same convention already used by `memory_mib`.
_UNIT_TO_GB: Dict[str, float] = {
    "b": 1.0 / (1024 ** 3),
    "kb": 1.0 / (1024 ** 2),
    "k": 1.0 / (1024 ** 2),
    "kib": 1.0 / (1024 ** 2),
    "mb": 1.0 / 1024.0,
    "m": 1.0 / 1024.0,
    "mib": 1.0 / 1024.0,
    "gb": 1.0,
    "g": 1.0,
    "gib": 1.0,
    "tb": 1024.0,
    "t": 1024.0,
    "tib": 1024.0,
}

_SIZE_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([a-zA-Z]+)?\s*$")


def parse_capacity_gb(text: str, *, auto_mb_heuristic: bool = False) -> Optional[float]:
    """Parse a human size such as "8 GB", "8192 MB" or "1.5G" into GB.

    Bare numbers are treated as GB unless `auto_mb_heuristic` is enabled and
    the number is >= 1024, in which case it is treated as MB (so typing "8192"
    in the RAM field means 8192 MB, not 8 TB).
    """
    if text is None:
        return None
    m = _SIZE_RE.match(str(text).strip())
    if not m:
        return None
    number = float(m.group(1).replace(",", "."))
    unit = (m.group(2) or "").lower()
    if not unit:
        if auto_mb_heuristic and number >= 1024:
            unit = "mb"
        else:
            unit = "gb"
    factor = _UNIT_TO_GB.get(unit)
    if factor is None:
        return None
    return number * factor


def parse_capacity_mib(text: str, *, auto_mb_heuristic: bool = True) -> Optional[int]:
    """Parse a human size into MiB (used by the VM RAM field)."""
    gb = parse_capacity_gb(text, auto_mb_heuristic=auto_mb_heuristic)
    if gb is None:
        return None
    mib = int(round(gb * 1024.0))
    return mib if mib > 0 else None


def format_gb(gb: float) -> str:
    """Format a GB capacity without noisy decimals."""
    if abs(gb - round(gb)) < 0.005:
        return f"{int(round(gb))} GB"
    return f"{gb:.1f} GB"


def format_mib(mib: int) -> str:
    """Format a MiB capacity, preferring GB when it is a whole number."""
    if mib % 1024 == 0:
        return f"{mib // 1024} GB"
    return f"{mib} MB"


def compute_cpu_bounds(host_cpus: Optional[int]) -> Tuple[int, int, int]:
    """Return (min_cpus, max_cpus, default_cpus) from the real host CPU count."""
    if not host_cpus or host_cpus <= 0:
        return 2, 16, 6
    max_cpus = max(1, int(host_cpus))
    min_cpus = 2 if max_cpus >= 2 else 1
    default_cpus = max(min_cpus, min(max_cpus, 6))
    return min_cpus, max_cpus, default_cpus


def compute_ram_bounds_gb(host_ram_gb: Optional[float]) -> Tuple[int, int, int]:
    """Return (min_gb, max_gb, default_gb) capped to avoid host OOM kills.

    QEMU allocates guest RAM with memfd + prealloc, so assigning >= 100% of host
    RAM causes the Linux OOM killer to terminate QEMU mid-installation. The
    maximum uses the real installed RAM (minus a small host reserve), with no
    arbitrary fixed cap.
    """
    min_gb = 4
    if host_ram_gb is None or host_ram_gb <= 0:
        return min_gb, 32, 8

    # Leave ~3 GiB for the Linux host, Xorg/desktop, and Vulkan/udmabuf buffers.
    max_gb = max(min_gb, int(host_ram_gb) - 3)
    default_gb = max(min_gb, min(16, max_gb, int(round(host_ram_gb / 2.0))))
    return min_gb, max_gb, default_gb


def compute_disk_bounds_gb(free_disk_gb: Optional[float]) -> Tuple[int, int, int]:
    """Return (min_gb, max_gb, default_gb) from real free disk space."""
    min_gb = 40
    if free_disk_gb is None or free_disk_gb <= 0:
        return min_gb, 1024, 100
    max_gb = max(1, int(free_disk_gb))
    min_gb = min(min_gb, max_gb)
    default_gb = max(min_gb, min(100, max_gb))
    return min_gb, max_gb, default_gb


def _detect_host_cpu_count() -> Optional[int]:
    try:
        if hasattr(os, "sched_getaffinity"):
            affinity = os.sched_getaffinity(0)
            if affinity:
                return len(affinity)
    except (OSError, AttributeError, NotImplementedError):
        pass
    return os.cpu_count()


def _detect_host_ram_gb() -> Optional[float]:
    # Fast path first: sysconf avoids spawning vm_stat/top on macOS.
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            return (pages * page_size) / (1024.0 ** 3)
    except (ValueError, OSError, AttributeError):
        pass
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) / (1024.0 ** 2)
    except OSError:
        pass
    sample = SystemStatsSampler().sample()
    return sample.ram_total_gb if sample is not None else None


def _detect_free_disk_gb() -> Optional[float]:
    candidates = (
        Path.home() / ".local" / "share" / "reims-ctl" / "vms",
        Path.home(),
        Path.cwd(),
    )
    target = next((candidate for candidate in candidates if candidate.exists()), Path.home())
    try:
        usage = shutil.disk_usage(str(target))
        return usage.free / (1024.0 ** 3)
    except OSError:
        return None


def _format_host_gb(value: Optional[float]) -> str:
    if value is None or value <= 0:
        return "?"
    if abs(value - round(value)) < 0.05:
        return str(int(round(value)))
    return f"{value:.1f}"


class NewVmDialog(QDialog):
    """Multi-step wizard to create and configure a new macOS Virtual Machine."""

    STEP_SYSTEM = 0
    STEP_HARDWARE = 1
    STEP_DISPLAY = 2
    STEP_EXTRAS = 3
    STEP_REVIEW = 4

    def __init__(
        self,
        available_gpus: List[GpuDevice],
        parent=None,
        host_ram_gb: Optional[float] = None,
        host_cpus: Optional[int] = None,
        free_disk_gb: Optional[float] = None,
        client: Any = None,
        available_usb: Optional[List[Dict[str, Any]]] = None,
    ):
        super().__init__(parent)
        self.available_gpus = available_gpus
        self.client = client
        self.host_ram_gb = host_ram_gb if host_ram_gb is not None else _detect_host_ram_gb()
        self.host_cpus = host_cpus if host_cpus is not None else _detect_host_cpu_count()
        self.free_disk_gb = free_disk_gb if free_disk_gb is not None else _detect_free_disk_gb()

        self.min_cpu, self.max_cpu, self.default_cpu = compute_cpu_bounds(self.host_cpus)
        self.min_ram_gb, self.max_ram_gb, self.default_ram_gb = compute_ram_bounds_gb(self.host_ram_gb)
        self.min_disk_gb, self.max_disk_gb, self.default_disk_gb = compute_disk_bounds_gb(self.free_disk_gb)

        self._available_usb_override = available_usb
        self._usb_devices: List[Dict[str, Any]] = []
        self._usb_checkboxes: Dict[str, QCheckBox] = {}
        self._usb_container_layout: Optional[QVBoxLayout] = None
        self._step_labels: List[QLabel] = []
        self._step_titles: List[str] = []
        self.current_step = 0

        self.setWindowTitle(t("wizard.title"))
        self.setMinimumSize(760, 560)
        self.resize(840, 640)

        self._init_ui()
        self._reload_usb_devices()
        self.go_to_step(self.STEP_SYSTEM)

    # ------------------------------------------------------------------ UI
    def _init_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Left step sidebar
        sidebar = QFrame()
        sidebar.setObjectName("wizardSidebar")
        sidebar.setFixedWidth(224)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(20, 22, 20, 20)
        side_layout.setSpacing(8)

        brand = QLabel(t("app.title"))
        brand.setObjectName("wizardBrand")
        side_layout.addWidget(brand)

        side_title = QLabel(t("wizard.title"))
        side_title.setObjectName("wizardSidebarTitle")
        side_title.setWordWrap(True)
        side_layout.addWidget(side_title)

        side_subtitle = QLabel(t("wizard.subtitle"))
        side_subtitle.setObjectName("wizardSidebarSubtitle")
        side_subtitle.setWordWrap(True)
        side_layout.addWidget(side_subtitle)
        side_layout.addSpacing(12)

        self._step_titles = [
            t("wizard.step.system"),
            t("wizard.step.hardware"),
            t("wizard.step.display"),
            t("wizard.step.extras"),
            t("wizard.step.review"),
        ]
        for title in self._step_titles:
            step_lbl = QLabel()
            step_lbl.setWordWrap(True)
            self._step_labels.append(step_lbl)
            side_layout.addWidget(step_lbl)

        side_layout.addStretch()

        self.lbl_host_summary = QLabel(
            t(
                "wizard.hardware.host_summary",
                cpus=self.host_cpus if self.host_cpus else "?",
                ram=_format_host_gb(self.host_ram_gb),
                disk=_format_host_gb(self.free_disk_gb),
            )
        )
        self.lbl_host_summary.setObjectName("wizardHostCard")
        self.lbl_host_summary.setWordWrap(True)
        side_layout.addWidget(self.lbl_host_summary)

        root.addWidget(sidebar)

        # Right side: page header + stacked pages + footer
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(26, 22, 26, 18)
        right_layout.setSpacing(12)

        self.lbl_page_title = QLabel()
        self.lbl_page_title.setObjectName("wizardPageTitle")
        right_layout.addWidget(self.lbl_page_title)

        self.lbl_page_subtitle = QLabel()
        self.lbl_page_subtitle.setObjectName("wizardPageSubtitle")
        self.lbl_page_subtitle.setWordWrap(True)
        right_layout.addWidget(self.lbl_page_subtitle)

        self.stack = QStackedWidget()
        self.stack.setObjectName("wizardStack")
        right_layout.addWidget(self.stack, 1)

        self.pages: List[QWidget] = [
            self._build_system_page(),
            self._build_hardware_page(),
            self._build_display_page(),
            self._build_extras_page(),
            self._build_review_page(),
        ]
        for page in self.pages:
            self.stack.addWidget(page)

        # Footer navigation
        footer = QFrame()
        footer.setObjectName("wizardFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(0, 8, 0, 0)
        footer_layout.setSpacing(8)

        self.lbl_step_counter = QLabel()
        self.lbl_step_counter.setObjectName("wizardStepCounter")
        footer_layout.addWidget(self.lbl_step_counter)
        footer_layout.addStretch()

        self.btn_cancel = QPushButton(t("wizard.btn.cancel"))
        self.btn_cancel.setObjectName("ghostBtn")
        self.btn_cancel.clicked.connect(self.reject)
        footer_layout.addWidget(self.btn_cancel)

        self.btn_back = QPushButton(t("wizard.btn.back"))
        self.btn_back.clicked.connect(self._handle_back)
        footer_layout.addWidget(self.btn_back)

        self.btn_next = QPushButton(t("wizard.btn.next"))
        self.btn_next.setObjectName("primaryBtn")
        self.btn_next.clicked.connect(self._handle_next)
        footer_layout.addWidget(self.btn_next)

        self.btn_create = QPushButton(t("wizard.btn.create"))
        self.btn_create.setObjectName("primaryBtn")
        self.btn_create.clicked.connect(self._handle_create)
        footer_layout.addWidget(self.btn_create)

        right_layout.addWidget(footer)
        root.addWidget(right, 1)

    def _make_scroll_page(self) -> Tuple[QScrollArea, QWidget, QVBoxLayout]:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("wizardScroll")
        container = QWidget()
        container.setObjectName("wizardPage")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 4, 4, 4)
        layout.setSpacing(12)
        scroll.setWidget(container)
        return scroll, container, layout

    def _make_field_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("wizardFieldLabel")
        return lbl

    def _make_card(self) -> Tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("wizardCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        return card, layout

    def _build_system_page(self) -> QWidget:
        scroll, _container, layout = self._make_scroll_page()

        card, card_layout = self._make_card()
        card_layout.addWidget(self._make_field_label(t("wizard.field.name")))
        self.txt_name = QLineEdit()
        self.txt_name.setPlaceholderText("ex: macOS-Tahoe-Work")
        self.txt_name.setText("macOS-Tahoe")
        card_layout.addWidget(self.txt_name)
        layout.addWidget(card)

        card, card_layout = self._make_card()
        card_layout.addWidget(self._make_field_label(t("wizard.field.release")))
        self.cmb_version = QComboBox()
        latest = t("wizard.release.latest").strip()
        self.cmb_version.addItem(f"macOS 26 Tahoe {latest}".strip(), "tahoe")
        self.cmb_version.addItem("macOS 15 Sequoia", "sequoia")
        self.cmb_version.addItem("macOS 14 Sonoma", "sonoma")
        self.cmb_version.addItem("macOS 13 Ventura", "ventura")
        self.cmb_version.addItem(t("wizard.release.golden_gate"), "golden-gate")
        self._selected_release = "tahoe"
        self.cmb_version.currentIndexChanged.connect(self._on_version_changed)
        card_layout.addWidget(self.cmb_version)
        layout.addWidget(card)

        card, card_layout = self._make_card()
        self.lbl_ipsw = self._make_field_label(t("wizard.field.ipsw"))
        card_layout.addWidget(self.lbl_ipsw)
        self.txt_ipsw = QLineEdit()
        self.txt_ipsw.setPlaceholderText(t("wizard.field.ipsw_placeholder"))
        self.txt_ipsw.textChanged.connect(self._on_ipsw_changed)
        card_layout.addWidget(self.txt_ipsw)
        self.lbl_ipsw_hint = QLabel()
        self.lbl_ipsw_hint.setObjectName("wizardHint")
        self.lbl_ipsw_hint.setWordWrap(True)
        self.lbl_ipsw_hint.setVisible(False)
        card_layout.addWidget(self.lbl_ipsw_hint)
        layout.addWidget(card)

        self.lbl_sys_error = QLabel()
        self.lbl_sys_error.setObjectName("wizardError")
        self.lbl_sys_error.setWordWrap(True)
        layout.addWidget(self.lbl_sys_error)

        card, card_layout = self._make_card()
        self.chk_offline = QCheckBox(t("wizard.field.offline"))
        self.chk_offline.setChecked(False)
        card_layout.addWidget(self.chk_offline)
        self.lbl_offline_hint = QLabel(t("wizard.system.offline_hint"))
        self.lbl_offline_hint.setObjectName("wizardHint")
        self.lbl_offline_hint.setWordWrap(True)
        card_layout.addWidget(self.lbl_offline_hint)
        layout.addWidget(card)

        layout.addStretch()
        self._update_release_fields()
        return scroll

    def _build_hardware_page(self) -> QWidget:
        scroll, _container, layout = self._make_scroll_page()

        top_row = QHBoxLayout()
        self.btn_use_max = QPushButton(t("wizard.hardware.use_max"))
        self.btn_use_max.setObjectName("secondaryBtn")
        self.btn_use_max.clicked.connect(self._use_max_resources)
        top_row.addWidget(self.btn_use_max)
        top_row.addStretch()
        layout.addLayout(top_row)

        # vCPU card
        card, card_layout = self._make_card()
        row = QHBoxLayout()
        row.addWidget(self._make_field_label(t("wizard.field.cpus")))
        row.addStretch()
        self.spin_cpu = QSpinBox()
        self.spin_cpu.setRange(self.min_cpu, self.max_cpu)
        self.spin_cpu.setValue(self.default_cpu)
        row.addWidget(self.spin_cpu)
        card_layout.addLayout(row)
        self.lbl_cpu_max = QLabel(t("wizard.hardware.max_cpu", max=self.max_cpu))
        self.lbl_cpu_max.setObjectName("wizardMaxBadge")
        card_layout.addWidget(self.lbl_cpu_max)
        layout.addWidget(card)

        # RAM card
        card, card_layout = self._make_card()
        row = QHBoxLayout()
        row.addWidget(self._make_field_label(t("wizard.field.memory")))
        row.addStretch()
        self.txt_ram = QLineEdit()
        self.txt_ram.setPlaceholderText(t("wizard.hardware.size_placeholder"))
        self.txt_ram.setText(f"{self.default_ram_gb} GB")
        self.txt_ram.setMaximumWidth(190)
        row.addWidget(self.txt_ram)
        card_layout.addLayout(row)
        self.lbl_ram_max = QLabel(
            t("wizard.hardware.max_ram", gb=self.max_ram_gb, mb=self.max_ram_gb * 1024)
        )
        self.lbl_ram_max.setObjectName("wizardMaxBadge")
        card_layout.addWidget(self.lbl_ram_max)
        self.lbl_ram_hint = QLabel()
        self.lbl_ram_hint.setObjectName("wizardHint")
        self.lbl_ram_hint.setWordWrap(True)
        card_layout.addWidget(self.lbl_ram_hint)
        self.txt_ram.textChanged.connect(self._on_ram_text_changed)
        layout.addWidget(card)

        # Disk card
        card, card_layout = self._make_card()
        row = QHBoxLayout()
        row.addWidget(self._make_field_label(t("wizard.field.disk")))
        row.addStretch()
        self.txt_disk = QLineEdit()
        self.txt_disk.setPlaceholderText(t("wizard.hardware.size_placeholder"))
        self.txt_disk.setText(f"{self.default_disk_gb} GB")
        self.txt_disk.setMaximumWidth(190)
        row.addWidget(self.txt_disk)
        card_layout.addLayout(row)
        self.lbl_disk_max = QLabel(t("wizard.hardware.max_disk", gb=self.max_disk_gb))
        self.lbl_disk_max.setObjectName("wizardMaxBadge")
        card_layout.addWidget(self.lbl_disk_max)
        self.lbl_disk_hint = QLabel()
        self.lbl_disk_hint.setObjectName("wizardHint")
        self.lbl_disk_hint.setWordWrap(True)
        card_layout.addWidget(self.lbl_disk_hint)
        self.txt_disk.textChanged.connect(self._on_disk_text_changed)
        layout.addWidget(card)

        # GPU card
        card, card_layout = self._make_card()
        card_layout.addWidget(self._make_field_label(t("wizard.field.gpu")))
        # O item guarda o índice do GpuDevice, não o objeto Python: um dataclass
        # mantido como item data é liberado pelo shiboken no shutdown do
        # interpretador (QComboBox destruído depois do runtime Python), o que
        # emitia "QObject: shared QObject was deleted directly" e derrubava o
        # processo com SIGSEGV ao final da suíte de testes.
        self.cmb_gpu = QComboBox()
        if self.available_gpus:
            for index, gpu in enumerate(self.available_gpus):
                prefix = t("wizard.gpu.default_badge") if gpu.is_default else ""
                self.cmb_gpu.addItem(f"{prefix}{gpu.name}", index)
        else:
            self.cmb_gpu.addItem(t("wizard.gpu.auto"), -1)
        card_layout.addWidget(self.cmb_gpu)
        layout.addWidget(card)

        self.lbl_hw_error = QLabel()
        self.lbl_hw_error.setObjectName("wizardError")
        self.lbl_hw_error.setWordWrap(True)
        layout.addWidget(self.lbl_hw_error)
        layout.addStretch()

        self._update_ram_hint()
        self._update_disk_hint()
        return scroll

    def _build_display_page(self) -> QWidget:
        scroll, _container, layout = self._make_scroll_page()

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)

        def add_field(row: int, col: int, label_key: str, widget: QWidget) -> None:
            cell = QVBoxLayout()
            cell.setSpacing(4)
            cell.addWidget(self._make_field_label(t(label_key)))
            cell.addWidget(widget)
            grid.addLayout(cell, row, col)

        self.cmb_graphics = QComboBox()
        self.cmb_graphics.addItem("reims-vgpu (Vulkan)", "reims-vgpu")
        self.cmb_graphics.addItem("vmware-svga", "vmware-svga")
        add_field(0, 0, "vm_settings.graphics", self.cmb_graphics)

        self.spin_displays = QSpinBox()
        self.spin_displays.setRange(1, 4)
        self.spin_displays.setValue(1)
        add_field(0, 1, "vm_settings.displays", self.spin_displays)

        self.txt_resolution = QLineEdit()
        self.txt_resolution.setText("1920x1080")
        add_field(1, 0, "vm_settings.resolution", self.txt_resolution)

        self.txt_refresh_rate = QLineEdit()
        self.txt_refresh_rate.setPlaceholderText(t("vm_settings.refresh_rate_placeholder"))
        add_field(1, 1, "vm_settings.refresh_rate", self.txt_refresh_rate)

        self.spin_ssh = QSpinBox()
        self.spin_ssh.setRange(0, 65535)
        self.spin_ssh.setValue(0)
        add_field(2, 0, "vm_settings.ssh_port", self.spin_ssh)

        self.txt_mac = QLineEdit()
        self.txt_mac.setPlaceholderText("52:54:00:12:34:56")
        add_field(2, 1, "vm_settings.mac_address", self.txt_mac)

        self.chk_audio = QCheckBox(t("vm_settings.audio_enabled"))
        self.chk_audio.setChecked(True)
        add_field(3, 0, "wizard.field.audio", self.chk_audio)

        self.chk_network = QCheckBox(t("vm_settings.network_enabled"))
        self.chk_network.setChecked(True)
        add_field(3, 1, "wizard.field.network", self.chk_network)

        layout.addLayout(grid)

        card, card_layout = self._make_card()
        card_layout.addWidget(self._make_field_label(t("vm_settings.forwards")))
        self.txt_forwards = QTextEdit()
        self.txt_forwards.setPlaceholderText("tcp:0.0.0.0:1445-:445")
        self.txt_forwards.setMaximumHeight(78)
        card_layout.addWidget(self.txt_forwards)
        hint = QLabel(t("wizard.display.forwards_hint"))
        hint.setObjectName("wizardHint")
        hint.setWordWrap(True)
        card_layout.addWidget(hint)
        layout.addWidget(card)
        layout.addStretch()
        return scroll

    def _build_extras_page(self) -> QWidget:
        scroll, _container, layout = self._make_scroll_page()

        # USB devices section
        card, card_layout = self._make_card()
        usb_header = QHBoxLayout()
        usb_title = QLabel(t("wizard.usb.title"))
        usb_title.setObjectName("wizardCardTitle")
        usb_header.addWidget(usb_title)
        usb_header.addStretch()
        self.btn_usb_refresh = QPushButton(t("wizard.usb.refresh"))
        self.btn_usb_refresh.setObjectName("ghostBtn")
        self.btn_usb_refresh.clicked.connect(self._reload_usb_devices)
        usb_header.addWidget(self.btn_usb_refresh)
        card_layout.addLayout(usb_header)

        usb_desc = QLabel(t("wizard.usb.description"))
        usb_desc.setObjectName("wizardHint")
        usb_desc.setWordWrap(True)
        card_layout.addWidget(usb_desc)

        self.usb_container = QWidget()
        self.usb_container_layout = QVBoxLayout(self.usb_container)
        self.usb_container_layout.setContentsMargins(0, 4, 0, 0)
        self.usb_container_layout.setSpacing(4)
        self._usb_container_layout = self.usb_container_layout
        card_layout.addWidget(self.usb_container)
        self.lbl_usb_empty = QLabel(t("wizard.usb.empty"))
        self.lbl_usb_empty.setObjectName("wizardHint")
        self.lbl_usb_empty.setWordWrap(True)
        card_layout.addWidget(self.lbl_usb_empty)
        layout.addWidget(card)

        # Advanced installer/storage options
        card, card_layout = self._make_card()
        adv_title = QLabel(t("wizard.advanced.title"))
        adv_title.setObjectName("wizardCardTitle")
        card_layout.addWidget(adv_title)

        def add_field(label_key: str, widget: QWidget, placeholder: str = "") -> None:
            card_layout.addWidget(self._make_field_label(t(label_key)))
            if placeholder:
                widget.setPlaceholderText(placeholder)
            card_layout.addWidget(widget)

        self.txt_installer = QLineEdit()
        add_field("wizard.field.custom_installer", self.txt_installer, "/path/to/BaseSystem.dmg")

        self.txt_existing_disk = QLineEdit()
        add_field("wizard.field.existing_disk", self.txt_existing_disk, "/path/to/disk.qcow2")

        self.cmb_disk_mode = QComboBox()
        self.cmb_disk_mode.addItem(t("wizard.disk_mode.copy"), "copy")
        self.cmb_disk_mode.addItem(t("wizard.disk_mode.in_place"), "in-place")
        add_field("wizard.field.disk_mode", self.cmb_disk_mode)

        self.txt_opencore = QLineEdit()
        add_field(
            "wizard.field.opencore",
            self.txt_opencore,
            t("wizard.field.opencore_placeholder"),
        )

        self.txt_prev_lang = QLineEdit()
        add_field("wizard.field.prev_lang", self.txt_prev_lang, "en-US:0")

        self.chk_logs = QCheckBox(t("vm_settings.logs_enabled"))
        self.chk_logs.setChecked(False)
        card_layout.addWidget(self.chk_logs)
        layout.addWidget(card)

        layout.addStretch()
        return scroll

    def _build_review_page(self) -> QWidget:
        scroll, _container, layout = self._make_scroll_page()
        card, card_layout = self._make_card()
        self.lbl_review = QLabel()
        self.lbl_review.setObjectName("wizardReview")
        self.lbl_review.setWordWrap(True)
        card_layout.addWidget(self.lbl_review)
        layout.addWidget(card)

        note = QLabel(t("wizard.review.note"))
        note.setObjectName("wizardHint")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
        return scroll

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _text(widget: Any) -> str:
        try:
            value = widget.text()
        except Exception:
            return ""
        return value if isinstance(value, str) else str(value)

    @staticmethod
    def _spin_int(widget: Any, default: int = 0) -> int:
        try:
            value = widget.value()
        except Exception:
            return default
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _combo_data(combo: Any, default: Any) -> Any:
        try:
            data = combo.currentData()
        except Exception:
            return default
        if isinstance(data, (str, int)):
            return data
        return default

    def _selected_release_id(self) -> str:
        release = getattr(self, "_selected_release", None)
        if isinstance(release, str) and release:
            return release
        try:
            ver_text = self.cmb_version.currentText()
        except Exception:
            ver_text = ""
        if isinstance(ver_text, str):
            if "Golden Gate" in ver_text or "27" in ver_text or "26B131" in ver_text:
                return "golden-gate"
            if "26" in ver_text or "Tahoe" in ver_text:
                return "tahoe"
            if "15" in ver_text or "Sequoia" in ver_text:
                return "sequoia"
            if "13" in ver_text or "Ventura" in ver_text:
                return "ventura"
            if "14" in ver_text or "Sonoma" in ver_text:
                return "sonoma"
        return "tahoe"

    def _release_display_name(self) -> str:
        return {
            "tahoe": "macOS 26 Tahoe",
            "sequoia": "macOS 15 Sequoia",
            "sonoma": "macOS 14 Sonoma",
            "ventura": "macOS 13 Ventura",
            "golden-gate": "macOS 27 Golden Gate",
        }.get(self._selected_release_id(), self._selected_release_id())

    def _update_release_fields(self) -> None:
        is_gg = self._selected_release_id() == "golden-gate"
        if is_gg:
            self.lbl_ipsw.setText(t("wizard.field.golden_gate_ipsw"))
            self.txt_ipsw.setPlaceholderText(t("wizard.field.golden_gate_ipsw_placeholder"))
            self.lbl_ipsw_hint.setText(t("wizard.field.golden_gate_ipsw_hint"))
            self.lbl_ipsw_hint.setVisible(True)
        else:
            self.lbl_ipsw.setText(t("wizard.field.ipsw"))
            self.txt_ipsw.setPlaceholderText(t("wizard.field.ipsw_placeholder"))
            self.lbl_ipsw_hint.setText("")
            self.lbl_ipsw_hint.setVisible(False)
            self.lbl_sys_error.setText("")
        for widget in (self.chk_offline, self.lbl_offline_hint):
            if hasattr(widget, "setVisible"):
                widget.setVisible(not is_gg)

    def _on_version_changed(self, _index: int = 0) -> None:
        data = self._combo_data(self.cmb_version, None)
        if isinstance(data, str) and data:
            self._selected_release = data
            if data == "golden-gate" and self._text(self.txt_name).strip() in ("", "macOS-Tahoe"):
                self.txt_name.setText("Golden-Gate")
        self._update_release_fields()

    def _on_ipsw_changed(self, *_args: Any) -> None:
        if hasattr(self, "lbl_sys_error"):
            self.lbl_sys_error.setText("")

    def _validate_golden_gate(self) -> Optional[str]:
        if self._selected_release_id() != "golden-gate":
            return None
        if not self._text(self.txt_ipsw).strip():
            return t("wizard.creation.err_ipsw_required")
        return None

    def _on_ram_text_changed(self, *_args: Any) -> None:
        self._update_ram_hint()

    def _on_disk_text_changed(self, *_args: Any) -> None:
        self._update_disk_hint()

    def _update_ram_hint(self) -> None:
        raw = self._text(self.txt_ram)
        mib = parse_capacity_mib(raw)
        if mib is None:
            self.lbl_ram_hint.setText(t("wizard.hardware.error_ram_invalid"))
            return
        self.lbl_ram_hint.setText(
            t("wizard.hardware.usage_ram", gb=format_mib(mib), mb=mib)
        )

    def _update_disk_hint(self) -> None:
        raw = self._text(self.txt_disk)
        gb = parse_capacity_gb(raw, auto_mb_heuristic=True)
        if gb is None:
            self.lbl_disk_hint.setText(t("wizard.hardware.error_disk_invalid"))
            return
        self.lbl_disk_hint.setText(
            t("wizard.hardware.usage_disk", gb=format_gb(gb), mb=int(round(gb * 1024)))
        )

    def _selected_gpu(self) -> Optional[GpuDevice]:
        """Resolves the GPU picked in the combo back to the dataclass."""
        data = self._combo_data(self.cmb_gpu, None)
        if isinstance(data, GpuDevice):
            # Compatibilidade: builds antigas podiam guardar o próprio objeto.
            return data
        if isinstance(data, int) and 0 <= data < len(self.available_gpus):
            return self.available_gpus[data]
        if not self.available_gpus and isinstance(data, int) and data == 0:
            return None
        return None

    def _validate_hardware(self) -> Optional[str]:
        ram_mib = parse_capacity_mib(self._text(self.txt_ram))
        if ram_mib is None:
            return t("wizard.hardware.error_ram_invalid")
        min_ram_mib = self.min_ram_gb * 1024
        max_ram_mib = self.max_ram_gb * 1024
        if ram_mib < min_ram_mib:
            return t(
                "wizard.hardware.error_ram_min",
                min=self.min_ram_gb,
                min_mb=min_ram_mib,
            )
        if ram_mib > max_ram_mib:
            return t(
                "wizard.hardware.error_ram_max",
                max=self.max_ram_gb,
                max_mb=max_ram_mib,
            )

        disk_gb = parse_capacity_gb(self._text(self.txt_disk), auto_mb_heuristic=True)
        if disk_gb is None:
            return t("wizard.hardware.error_disk_invalid")
        if disk_gb < self.min_disk_gb:
            return t("wizard.hardware.error_disk_min", min=self.min_disk_gb)
        if disk_gb > self.max_disk_gb:
            return t("wizard.hardware.error_disk_max", max=self.max_disk_gb)
        return None

    def validate_current_page(self) -> bool:
        if self.current_step == self.STEP_SYSTEM:
            error = self._validate_golden_gate()
            self.lbl_sys_error.setText(error or "")
            return error is None
        if self.current_step == self.STEP_HARDWARE:
            error = self._validate_hardware()
            self.lbl_hw_error.setText(error or "")
            return error is None
        return True

    def _use_max_resources(self, *_args: Any) -> None:
        self.spin_cpu.setValue(self.max_cpu)
        self.txt_ram.setText(f"{self.max_ram_gb} GB")
        self.txt_disk.setText(f"{self.max_disk_gb} GB")
        self.lbl_hw_error.setText("")

    # --------------------------------------------------------- navigation
    def go_to_step(self, index: int) -> None:
        last = len(self.pages) - 1
        index = max(0, min(last, int(index)))
        self.current_step = index
        try:
            self.stack.setCurrentIndex(index)
        except Exception:
            pass

        titles = [
            ("wizard.page.system.title", "wizard.page.system.subtitle"),
            ("wizard.page.hardware.title", "wizard.page.hardware.subtitle"),
            ("wizard.page.display.title", "wizard.page.display.subtitle"),
            ("wizard.page.extras.title", "wizard.page.extras.subtitle"),
            ("wizard.page.review.title", "wizard.page.review.subtitle"),
        ]
        title_key, subtitle_key = titles[index]
        self.lbl_page_title.setText(t(title_key))
        self.lbl_page_subtitle.setText(t(subtitle_key))

        for i, lbl in enumerate(self._step_labels):
            if i == index:
                lbl.setObjectName("wizardStepActive")
                lbl.setText(f"{i + 1}  {self._step_titles[i]}")
            elif i < index:
                lbl.setObjectName("wizardStepDone")
                lbl.setText(f"✓  {self._step_titles[i]}")
            else:
                lbl.setObjectName("wizardStepIdle")
                lbl.setText(f"{i + 1}  {self._step_titles[i]}")
            try:
                lbl.style().unpolish(lbl)
                lbl.style().polish(lbl)
            except Exception:
                pass

        total = len(self.pages)
        self.lbl_step_counter.setText(
            t("wizard.step_counter", current=index + 1, total=total)
        )
        self.btn_back.setEnabled(index > 0)
        on_review = index == last
        self.btn_next.setVisible(not on_review)
        self.btn_next.setEnabled(not on_review)
        self.btn_create.setVisible(on_review)
        self.btn_create.setEnabled(on_review)

        if index == self.STEP_REVIEW:
            self._refresh_review()

    def _handle_next(self, *_args: Any) -> None:
        if not self.validate_current_page():
            return
        if self.current_step < len(self.pages) - 1:
            self.go_to_step(self.current_step + 1)

    def _handle_back(self, *_args: Any) -> None:
        if self.current_step > 0:
            self.go_to_step(self.current_step - 1)

    def _handle_create(self, *_args: Any) -> None:
        if not self.validate_current_page():
            return
        gg_error = self._validate_golden_gate()
        if gg_error:
            self.lbl_sys_error.setText(gg_error)
            self.go_to_step(self.STEP_SYSTEM)
            return
        try:
            request = self.get_request()
        except ValueError as exc:
            self.lbl_hw_error.setText(str(exc))
            self.go_to_step(self.STEP_HARDWARE)
            return
        self._request = request
        self.accept()

    # --------------------------------------------------------------- USB
    def _reload_usb_devices(self, *_args: Any) -> None:
        devices: List[Dict[str, Any]] = []
        if self._available_usb_override is not None:
            devices = list(self._available_usb_override)
        elif self.client is not None and hasattr(self.client, "list_usb_devices"):
            try:
                devices = list(self.client.list_usb_devices())
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("Could not list USB devices for wizard: %s", exc)
                devices = []
        self._usb_devices = devices
        self._populate_usb_devices()

    def _populate_usb_devices(self) -> None:
        layout = self._usb_container_layout
        if layout is not None:
            for checkbox in self._usb_checkboxes.values():
                try:
                    checkbox.setParent(None)
                    checkbox.deleteLater()
                except Exception:
                    pass
        self._usb_checkboxes = {}

        if not self._usb_devices:
            self.lbl_usb_empty.setText(t("wizard.usb.empty"))
            self.lbl_usb_empty.setVisible(True)
            return
        self.lbl_usb_empty.setVisible(False)

        for device in self._usb_devices:
            dev_id = str(device.get("id") or "")
            if not dev_id:
                continue
            name = str(device.get("name") or dev_id)
            port = str(device.get("port") or "").strip()
            label = f"{name}  ·  {dev_id}"
            if port:
                label += f"  ·  {port}"
            checkbox = QCheckBox(label)
            checkbox.setChecked(bool(device.get("attached")))
            if layout is not None:
                layout.addWidget(checkbox)
            self._usb_checkboxes[dev_id] = checkbox

    def _selected_usb_ids(self) -> List[str]:
        selected: List[str] = []
        for dev_id, checkbox in self._usb_checkboxes.items():
            try:
                if checkbox.isChecked():
                    selected.append(dev_id)
            except Exception:
                continue
        return selected

    # ------------------------------------------------------------ review
    def _refresh_review(self) -> None:
        name = self._text(self.txt_name).strip() or "macOS-VM"
        ram_mib = parse_capacity_mib(self._text(self.txt_ram)) or 0
        disk_gb = parse_capacity_gb(self._text(self.txt_disk), auto_mb_heuristic=True) or 0.0
        gpu = self._selected_gpu()
        gpu_name = gpu.name if gpu else t("wizard.gpu.auto")
        graphics = self._combo_data(self.cmb_graphics, "reims-vgpu")
        displays = self._spin_int(self.spin_displays, 1)
        resolution = self._text(self.txt_resolution).strip() or "1920x1080"
        ssh_port = self._spin_int(self.spin_ssh, 0)
        install_txt = self._text(self.txt_installer).strip()
        ipsw_txt = self._text(self.txt_ipsw).strip()
        if self._selected_release_id() == "golden-gate":
            installer = t("wizard.review.installer_ipsw", path=ipsw_txt or "—")
        elif install_txt:
            installer = t("wizard.review.installer_custom", path=install_txt)
        elif self.chk_offline.isChecked():
            installer = t("wizard.review.installer_offline")
        else:
            installer = t("wizard.review.installer_online")

        usb_ids = self._selected_usb_ids()
        if usb_ids:
            names = []
            by_id = {str(d.get("id")): str(d.get("name") or d.get("id")) for d in self._usb_devices}
            for dev_id in usb_ids:
                names.append(by_id.get(dev_id, dev_id))
            usb_text = t(
                "wizard.review.usb_selected",
                count=len(usb_ids),
                names=", ".join(names),
            )
        else:
            usb_text = t("wizard.review.usb_none")

        e = html.escape
        rows = [
            (t("wizard.review.system"), [
                (t("wizard.review.name"), name),
                (t("wizard.review.release"), self._release_display_name()),
                (t("wizard.review.installer"), installer),
            ]),
            (t("wizard.review.hardware"), [
                (t("wizard.review.cpu"), f"{self._spin_int(self.spin_cpu, self.default_cpu)} vCPU"),
                (t("wizard.review.ram"), f"{format_mib(ram_mib)} ({ram_mib} MB)"),
                (t("wizard.review.disk"), f"{format_gb(disk_gb)} ({int(round(disk_gb * 1024))} MB)"),
                (t("wizard.review.gpu"), gpu_name),
            ]),
            (t("wizard.review.display"), [
                (t("wizard.review.graphics"), graphics),
                (t("wizard.review.displays"), str(displays)),
                (t("wizard.review.resolution"), resolution),
                (t("wizard.review.network"), t("wizard.review.network_on") if self.chk_network.isChecked() else t("wizard.review.network_off")),
                (t("wizard.review.ssh"), str(ssh_port) if ssh_port > 0 else t("wizard.review.ssh_disabled")),
                (t("wizard.review.audio"), t("wizard.review.audio_on") if self.chk_audio.isChecked() else t("wizard.review.audio_off")),
            ]),
            (t("wizard.review.extras"), [
                (t("wizard.review.usb"), usb_text),
            ]),
        ]
        parts = []
        for section, items in rows:
            parts.append(f"<p style='margin:0 0 4px 0;color:#A78BFA;font-weight:700;'>{e(section)}</p>")
            for label, value in items:
                parts.append(
                    f"<p style='margin:0 0 4px 0;color:#CBD5E1;'>"
                    f"<span style='color:#94A3B8;'>{e(label)}:</span> <b style='color:#F8FAFC;'>{e(str(value))}</b></p>"
                )
            parts.append("<br/>")
        self.lbl_review.setText("".join(parts))

    # ------------------------------------------------------------ request
    def get_request(self) -> NewVmRequest:
        hardware_error = self._validate_hardware()
        if hardware_error:
            raise ValueError(hardware_error)

        selected_gpu = self._selected_gpu()
        release_id = self._selected_release_id()

        gfx_data = self._combo_data(self.cmb_graphics, "reims-vgpu")
        disk_mode_data = self._combo_data(self.cmb_disk_mode, "copy")
        installer_txt = self._text(self.txt_installer).strip()
        disk_txt = self._text(self.txt_existing_disk).strip()
        res_txt = self._text(self.txt_resolution).strip()
        mac_txt = self._text(self.txt_mac).strip()
        refresh_txt = self._text(self.txt_refresh_rate).strip()
        ipsw_txt = self._text(self.txt_ipsw).strip()
        if release_id == "golden-gate" and not ipsw_txt:
            raise ValueError(t("wizard.creation.err_ipsw_required"))
        opencore_txt = self._text(self.txt_opencore).strip()
        prev_lang_txt = self._text(self.txt_prev_lang).strip()
        forwards = [
            line.strip()
            for line in (self.txt_forwards.toPlainText() or "").splitlines()
            if line.strip()
        ]

        ram_mib = parse_capacity_mib(self._text(self.txt_ram)) or self.default_ram_gb * 1024
        disk_gb = parse_capacity_gb(self._text(self.txt_disk), auto_mb_heuristic=True)
        if disk_gb is None:
            disk_gb = float(self.default_disk_gb)
        disk_value: Any = (
            int(round(disk_gb))
            if abs(disk_gb - round(disk_gb)) < 0.005
            else round(disk_gb, 2)
        )

        return NewVmRequest(
            name=self._text(self.txt_name).strip() or "macOS-VM",
            macos_release=release_id,
            cpus=self._spin_int(self.spin_cpu, self.default_cpu),
            memory_mib=ram_mib,
            disk_size_gb=disk_value,
            gpu=selected_gpu if isinstance(selected_gpu, GpuDevice) else None,
            use_online_installer=not bool(self.chk_offline.isChecked()),
            custom_installer_path=installer_txt or None,
            offline_installer=bool(self.chk_offline.isChecked()),
            existing_disk_path=disk_txt or None,
            disk_mode=str(disk_mode_data or "copy"),
            graphics=str(gfx_data or "reims-vgpu"),
            displays=self._spin_int(self.spin_displays, 1),
            resolution=res_txt or None,
            refresh_rate=refresh_txt or None,
            borderless=True,  # sempre tela cheia
            audio_enabled=bool(self.chk_audio.isChecked()),
            network_enabled=bool(self.chk_network.isChecked()),
            ssh_port=self._spin_int(self.spin_ssh, 0),
            mac_address=mac_txt or None,
            forwards=forwards,
            prev_lang=prev_lang_txt,
            ipsw=ipsw_txt or None,
            opencore_path=opencore_txt or None,
            logs_enabled=bool(self.chk_logs.isChecked()),
            usb_devices=self._selected_usb_ids(),
        )

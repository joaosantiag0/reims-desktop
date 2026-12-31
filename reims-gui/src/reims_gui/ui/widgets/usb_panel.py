"""USB passthrough panel shown directly on the Reims Desktop main screen."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from reims_gui.qt_compat import QT_BACKEND, QtWidgets

QComboBox = QtWidgets.QComboBox
QFrame = QtWidgets.QFrame
QHBoxLayout = QtWidgets.QHBoxLayout
QLabel = QtWidgets.QLabel
QListWidget = QtWidgets.QListWidget
QMessageBox = QtWidgets.QMessageBox
QPushButton = QtWidgets.QPushButton
QVBoxLayout = QtWidgets.QVBoxLayout

from reims_gui.core.models import VmInfo
from reims_gui.i18n.translator import t

logger = logging.getLogger(__name__)


class UsbPanel(QFrame):
    """Sidebar card listing host USB devices and attaching them to a VM."""

    def __init__(self, client: Any, parent=None):
        super().__init__(parent)
        self.client = client
        self._devices: List[Dict[str, Any]] = []
        self._vm_names: List[str] = []
        self._selected_vm: Optional[str] = None
        self._devices_loaded = False
        self._updating_vm_combo = False
        self.setObjectName("usbPanel")
        self.setMinimumWidth(258)
        self.setMaximumWidth(320)
        self._init_ui()
        self.retranslate()

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(9)

        header = QHBoxLayout()
        header.setSpacing(6)
        self.lbl_title = QLabel()
        self.lbl_title.setObjectName("panelTitle")
        header.addWidget(self.lbl_title)
        header.addStretch()
        self.btn_refresh = QPushButton()
        self.btn_refresh.setObjectName("ghostBtn")
        self.btn_refresh.clicked.connect(self._handle_refresh)
        header.addWidget(self.btn_refresh)
        layout.addLayout(header)

        self.lbl_desc = QLabel()
        self.lbl_desc.setObjectName("panelDesc")
        self.lbl_desc.setWordWrap(True)
        layout.addWidget(self.lbl_desc)

        self.lbl_vm = QLabel()
        self.lbl_vm.setObjectName("wizardFieldLabel")
        layout.addWidget(self.lbl_vm)

        self.cmb_vm = QComboBox()
        self.cmb_vm.currentIndexChanged.connect(self._handle_vm_changed)
        layout.addWidget(self.cmb_vm)

        self.lbl_devices = QLabel()
        self.lbl_devices.setObjectName("wizardFieldLabel")
        layout.addWidget(self.lbl_devices)

        self.list_devices = QListWidget()
        self.list_devices.setObjectName("usbList")
        self.list_devices.setMinimumHeight(120)
        self.list_devices.currentRowChanged.connect(self._handle_device_changed)
        layout.addWidget(self.list_devices, 1)

        self.lbl_empty = QLabel()
        self.lbl_empty.setObjectName("panelDesc")
        self.lbl_empty.setWordWrap(True)
        layout.addWidget(self.lbl_empty)

        self.btn_toggle = QPushButton()
        self.btn_toggle.setObjectName("primaryBtn")
        self.btn_toggle.clicked.connect(self._handle_toggle)
        layout.addWidget(self.btn_toggle)
        layout.addStretch()

    # ------------------------------------------------------------- text helpers
    @staticmethod
    def _combo_text(combo: Any) -> str:
        try:
            value = combo.currentText()
        except Exception:
            return ""
        return value if isinstance(value, str) else ""

    def retranslate(self) -> None:
        self.lbl_title.setText(t("main.usb.title"))
        self.lbl_desc.setText(t("main.usb.desc"))
        self.lbl_vm.setText(t("main.usb.vm_label"))
        self.lbl_devices.setText(t("main.usb.devices_label"))
        self.btn_refresh.setText(t("main.usb.refresh"))
        self._update_empty_state()
        self._update_toggle_button()

    # ------------------------------------------------------------------- VMs
    def set_vms(self, vms: Sequence[VmInfo]) -> None:
        names = [vm.name for vm in vms]
        changed = names != self._vm_names
        if changed or not self._devices_loaded:
            self._vm_names = names
            if self._selected_vm not in names:
                self._selected_vm = names[0] if names else None
            self._updating_vm_combo = True
            try:
                self.cmb_vm.clear()
                for name in names:
                    self.cmb_vm.addItem(name)
                if self._selected_vm in names:
                    self.cmb_vm.setCurrentIndex(names.index(self._selected_vm))
                self.cmb_vm.setEnabled(bool(names))
            except Exception:
                pass
            finally:
                self._updating_vm_combo = False
            self.refresh_devices()
        else:
            self._update_toggle_button()

    def select_vm(self, name: str) -> None:
        if name not in self._vm_names:
            return
        self._selected_vm = name
        self._updating_vm_combo = True
        try:
            self.cmb_vm.setCurrentIndex(self._vm_names.index(name))
        except Exception:
            pass
        finally:
            self._updating_vm_combo = False
        self.refresh_devices()

    def _handle_vm_changed(self, *_args: Any) -> None:
        if self._updating_vm_combo:
            return
        text = self._combo_text(self.cmb_vm)
        if text and text in self._vm_names:
            self._selected_vm = text
        elif self._vm_names:
            try:
                index = int(self.cmb_vm.currentIndex())
            except (TypeError, ValueError):
                index = -1
            if 0 <= index < len(self._vm_names):
                self._selected_vm = self._vm_names[index]
        self.refresh_devices()

    # --------------------------------------------------------------- devices
    def _handle_refresh(self, *_args: Any) -> None:
        self.refresh_devices()

    def refresh_devices(self) -> None:
        vm_name = self._selected_vm
        devices: List[Dict[str, Any]] = []
        if vm_name and hasattr(self.client, "list_usb_devices"):
            try:
                devices = list(self.client.list_usb_devices(vm_name) or [])
            except Exception as exc:
                logger.debug("Could not list USB devices: %s", exc)
                devices = []
        self._devices = devices
        self._devices_loaded = True

        try:
            self.list_devices.clear()
        except Exception:
            pass
        for device in self._devices:
            attached = bool(device.get("attached"))
            marker = "●" if attached else "○"
            name = str(device.get("name") or device.get("id") or "USB")
            dev_id = str(device.get("id") or "")
            port = str(device.get("port") or "").strip()
            suffix = f"  [{t('main.usb.attached')}]" if attached else ""
            detail = "  ·  ".join(part for part in (dev_id, port) if part)
            text = f"{marker}  {name}{suffix}"
            if detail:
                text += f"\n     {detail}"
            try:
                self.list_devices.addItem(text)
            except Exception:
                pass

        self._update_empty_state()
        try:
            if self._devices:
                self.list_devices.setCurrentRow(0)
            else:
                self.list_devices.setCurrentRow(-1)
        except Exception:
            pass
        self._update_toggle_button()

    def _update_empty_state(self) -> None:
        if not self._vm_names:
            message = t("main.usb.no_vm")
            show_empty = True
        elif not self._devices:
            message = t("main.usb.no_devices")
            show_empty = True
        else:
            message = ""
            show_empty = False
        try:
            self.lbl_empty.setText(message)
            self.lbl_empty.setVisible(show_empty)
            self.list_devices.setVisible(not show_empty)
        except Exception:
            pass

    def _selected_device(self) -> Optional[Dict[str, Any]]:
        if not self._devices:
            return None
        row = 0
        try:
            raw = self.list_devices.currentRow()
            row = int(raw)
        except (TypeError, ValueError):
            row = 0
        if row < 0 or row >= len(self._devices):
            row = 0
        return self._devices[row]

    def _handle_device_changed(self, *_args: Any) -> None:
        self._update_toggle_button()

    def _update_toggle_button(self) -> None:
        device = self._selected_device()
        attached = bool(device and device.get("attached"))
        if attached:
            self.btn_toggle.setText(t("main.usb.detach"))
            object_name = "dangerBtn"
        else:
            self.btn_toggle.setText(t("main.usb.attach"))
            object_name = "primaryBtn"
        self.btn_toggle.setObjectName(object_name)
        self.btn_toggle.setEnabled(bool(self._selected_vm and device))
        if QT_BACKEND != "MockQt":
            try:
                style = self.btn_toggle.style()
                style.unpolish(self.btn_toggle)
                style.polish(self.btn_toggle)
            except Exception:
                pass

    def _handle_toggle(self, *_args: Any) -> None:
        vm_name = self._selected_vm
        device = self._selected_device()
        if not vm_name or not device:
            return
        dev_id = str(device.get("id") or "").strip()
        if not dev_id or not hasattr(self.client, "change_usb_devices"):
            return
        attached = bool(device.get("attached"))
        try:
            if attached:
                self.client.change_usb_devices(vm_name, remove=[dev_id])
            else:
                self.client.change_usb_devices(vm_name, add=[dev_id])
        except Exception as exc:
            logger.warning("USB toggle failed for %s: %s", vm_name, exc)
            QMessageBox.warning(self, t("main.usb.title"), str(exc))
            return
        self.refresh_devices()

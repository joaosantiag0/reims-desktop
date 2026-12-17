# Reims Desktop Control Center (`reims-desktop`)

Native Qt graphical user interface for managing macOS virtual machines with hardware-accelerated graphics via [reims-vgpu](https://github.com/steelbrain/reims-vgpu) and the `reims-desktop-ctl` utility.

Engineered for **Reims Desktop** (Ubuntu 24.04 LTS / LXQt base), but compatible with any modern Linux distribution supporting KVM and Vulkan.

> [!CAUTION]
> **Legal Disclaimer & Unofficial Project Notice:**  
> 1. **No Connection:** This application is an independent, unofficial community tool with **no connection to, affiliation with, or endorsement from Apple Inc. or upstream Reims (`steelbrain/reims-vgpu`)**.  
> 2. **No Apple Binaries:** This software **contains no Apple proprietary binaries or copyrighted macOS code**. Any recovery files or installation packages are downloaded directly by the end user from Apple's public servers.

---

## Features

* **Virtual Machine Manager:** Real-time visual status monitoring (Running, Stopped, Error), vCPUs, RAM, and assigned vGPU.
* **New VM Wizard:**
  * macOS release selector (macOS 26 Tahoe, 15 Sequoia, 14 Sonoma, 13 Ventura).
  * Real host limits for vCPUs, RAM, and disk storage (one click applies the maximum this machine supports), with RAM/disk fields accepting values such as `8 GB`, `8192 MB`, or `1.5 TB`.
  * Physical GPU selection for Vulkan acceleration, display count/resolution and graphics backend.
  * Optional USB passthrough selected during creation and attached automatically to the new VM.
  * Direct downloads of Apple recovery installers via `reims-desktop-util`.
* **Home Dashboard:** Live VM summary, modern host health/usage cards, and a built-in USB panel that attaches or detaches host devices directly on the main screen.
* **VM Settings & Power:** tabbed settings dialog (resources, display/audio, network, devices, advanced, maintenance) with CPU/RAM/GPU, audio/network/SSH, disk controller, logs and extra QEMU args; USB/host-disk passthrough, shared host folder (QEMU vvfat USB drive), ACPI shutdown or force stop with configurable timeouts.
* **Host Health Diagnostics (Doctor Panel):**
  * Live verification of KVM availability (`/dev/kvm`), `/dev/udmabuf` kernel module, Vulkan drivers (NVIDIA/AMD/Intel), and compatible QEMU binary.
  * Warning dialogs with remediation when a required component is missing.
* **Web Console Security:** enable/disable `reims-web`, set the admin password and configure TOTP 2FA from the Control Center (shared `web-auth.json`).
* **Quick Actions:**
  * Start VM (launches dedicated window with Vulkan acceleration).
  * Graceful shutdown (ACPI) or force stop.
  * Machine configuration adjustments (`reims-desktop-ctl set`), including OpenCore updates.
  * Restore the LXQt desktop when VM Mode left it suspended.
* **Internationalization (i18n):**
  * Full native support for **English (en_US)**, **Portuguese (pt_BR)**, and **Spanish (es_ES)**, with automatic system language detection and dynamic switching in the header.
* **Mock / Demo Mode:**
  * Allows UI execution, development, and unit testing on systems without KVM or Vulkan hardware (`reims-desktop --mock`).
* **CLI flags:** `--mock`, `--lang <pt_BR|en_US|es_ES>`, `--binary <path-to-ctl>`, `--open-last-vm`.

---

## Installation & Running

### Requirements
* Python >= 3.10
* `PySide6` (Qt 6)
* `reims-desktop-ctl` and `qemu-reims-vgpu` installed on host (or pass `--mock` flag).

### Virtual Environment Setup

```bash
cd reims-gui
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Run application
python3 -m reims_gui.main

# Run in mock mode (simulated host for UI testing)
python3 -m reims_gui.main --mock
```

---

## Source Tree Structure

```text
reims-gui/
├── src/reims_gui/
│   ├── main.py              # Application entry point
│   ├── core/
│   │   ├── models.py        # Core data models (VmInfo, GpuDevice, DoctorHealth)
│   │   ├── ctl_client.py    # Async client wrapper for reims-desktop-ctl (+ Mock mode)
│   │   └── updater.py       # GitHub Releases & Git updater engine
│   ├── i18n/
│   │   ├── translator.py    # Translation manager with dynamic language switching
│   │   └── locales/         # Translation dictionaries (pt_BR, en_US, es_ES)
│   └── ui/
│       ├── main_window.py   # Main window
│       ├── theme.py         # Modern Qt6 dark theme stylesheet
│       ├── widgets/         # UI components: vm_card, doctor_bar, header
│       └── dialogs/         # New VM wizard and update dialog
└── tests/                   # Automated unit tests for client, updater, and i18n
```

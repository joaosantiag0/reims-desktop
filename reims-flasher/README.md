# Reims USB Flasher (`reims-flasher`)

Cross-platform desktop utility (**Windows, macOS and Linux**) built with
**Python + PySide6** to download the Reims OS ISO (or pick a local `.iso` /
`.img`), safely list only removable USB drives and create a bootable USB stick
with SHA-256 verification.

> **Legal notice:** Reims Desktop and the Reims USB Flasher are independent,
> unofficial community projects, **with no connection to or affiliation with
> Apple Inc. or the upstream Reims project (`steelbrain/reims-vgpu`)**. No Apple
> proprietary binaries are distributed by this repository.

---

## Running locally

```bash
cd reims-flasher
uv run --with PySide6 python -m reims_flasher.main
```

To exercise the UI without writing to a real USB drive (mock mode):

```bash
REIMS_FLASHER_MOCK=1 PYTHONPATH=src uv run --with PySide6 python -m reims_flasher.main
```

---

## How it works on each platform

| Platform | USB drive detection | Unmount / writing | Privilege elevation |
| --- | --- | --- | --- |
| **macOS** | `diskutil list -plist external physical` | `diskutil unmountDisk` + `/dev/rdiskN` | `osascript` (`administrator privileges`) |
| **Linux** | `lsblk -J -b` (`RM=1` or `TRAN=usb`, filtering system disks) | `umount` + `/dev/sdX` + `fsync` | `pkexec` (Polkit) |
| **Windows** | PowerShell `Get-Disk` (`BusType=USB`, `IsSystem=False`) | `diskpart` + `\\.\PhysicalDriveN` | UAC (`ShellExecuteW(..., "runas")`) |

---

## Packaging (Windows, macOS, Linux)

With `pyinstaller` installed in the target environment:

```bash
cd reims-flasher
pyinstaller --noconfirm --windowed --name "Reims USB Flasher" \
  --add-data "src/reims_flasher/i18n/locales:reims_flasher/i18n/locales" \
  src/reims_flasher/main.py
```

*(On Windows, replace `:` with `;` in `--add-data`.)*

---

## Automated tests

```bash
PYTHONPATH=reims-flasher/src pytest -v reims-flasher/tests
```

With real PySide6 in headless mode:

```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=reims-flasher/src uv run --python reims-gui/.venv/bin/python --with pytest pytest -v reims-flasher/tests
```

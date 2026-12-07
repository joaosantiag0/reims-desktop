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

## Downloads: parallel ranges

A single TCP stream cannot fill a high-latency link: at ~0.2 s RTT each connection
is capped by its congestion window no matter how much bandwidth the path has. The
ISO is therefore fetched through several parallel HTTP `Range` requests (16 MiB
segments, 32 connections by default) and written in place with sparse writes.

Measured against the ISO mirror over a ~200 ms RTT path:

| Connections | Throughput |
| --- | --- |
| 1 | 0.02 MB/s |
| 8 | 2.5 MB/s |
| 16 | 3.3 MB/s |
| 24 | 3.9 MB/s |
| 32 | 5.4 MB/s |

Behaviour that must be preserved:

* **Resume** — finished segments are recorded in `<file>.part.json`, so a
  cancelled or interrupted download only refetches what is missing; segments that
  were mid-flight resume from their recorded byte offset. A `.part` left by the
  older single-stream version is reused for the segments it covers.
* **Fallback** — a server that ignores `Range` (answers `200` instead of `206`)
  transparently switches back to one connection.
* **Integrity** — SHA-256 is verified after the segments are stitched, exactly as
  before; a mismatch still fails the download.
* **Small files** (< 32 MiB) still use a single stream.

`REIMS_FLASHER_DOWNLOAD_CONNECTIONS=1` (or any value from 1 to 32) overrides the
default, which is useful for testing or for links where parallelism hurts.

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

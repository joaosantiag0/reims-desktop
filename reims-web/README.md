# Reims Web

Proxmox VE-style web console for managing the hardware-accelerated macOS VMs of
Reims Desktop from any browser, while keeping `reims-ctl` as the backend. It
listens on **`:8006`** (the same port Proxmox uses by convention).

- **Backend:** FastAPI + WebSocket (uvicorn), reusing **1:1** the Qt-free core
  layer of `reims-gui` (`reims_gui.core.ctl_client`, `system_stats`, `models`,
  `i18n`, `web_security`).
- **Frontend:** **React + TypeScript + Tailwind** SPA, built with **Vite** into
  `src/reims_web/static` and **committed to the repository** — the ISO/`.deb`
  never needs Node at install time. A fingerprint
  (`scripts/frontend_bundle.py`) ensures the committed bundle matches its
  sources.
- **Auth:** administrator password (PBKDF2-SHA256) → in-memory bearer token
  (24 h TTL), with optional **TOTP 2FA**. Persistent configuration lives in
  `web-auth.json`, shared with the Control Center. With no password configured,
  it runs in open mode (local/dev only).
- **Mock mode:** `--mock` talks to an in-memory ctl; develop and test on any
  machine (including macOS, without KVM/Vulkan), as required by `agents.md`.

## Features

- **Dashboard:** VM cards with live status, host CPU/RAM charts, diagnostics
  (doctor), GPU inventory and desktop/VM Mode state.
- **Lifecycle:** create (wizard with background progress), start, shut down,
  force-stop and delete.
- **Browser console:** captures the QEMU X11 window as **MJPEG**
  (`/api/vms/{name}/screen.mjpeg`) and forwards mouse/keyboard through `xdotool`
  — required because `reims-vgpu` does not expose VNC.
- **Snapshots and backups:** internal QCOW2 snapshots and QMP snapshots
  (`savevm/loadvm/delvm`, with the VM running or stopped) plus full external
  backups with restore.
- **Devices:** attach/remove the installer, USB devices and extra disks, resize
  disks, update OpenCore and read per-VM logs.
- **VM Mode:** suspend/restore the LXQt desktop from the browser.
- **i18n:** translation dictionaries shared with `reims-gui` (pt_BR, en_US,
  es_ES). The SPA follows the host operating system language by default (the
  browser language is only a fallback if the host is unreachable); an explicit
  choice is remembered in `localStorage` and can be reset to the system default
  in Settings.

## Running in development

```bash
cd reims-web
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Mock (no KVM/Vulkan) — http://localhost:8006
PYTHONPATH=../reims-gui/src:src python -m reims_web --mock --dev

# Production-like (with auth)
REIMS_WEB_PASSWORD=s3cret PYTHONPATH=../reims-gui/src:src python -m reims_web
```

Rebuild the frontend after changing the UI:

```bash
cd frontend
npm ci
npm run build          # writes ../src/reims_web/static
cd ..
python3 ../scripts/frontend_bundle.py write
```

## API

Every route (except login/status/i18n) requires
`Authorization: Bearer <token>`.

| Group | Routes |
| :--- | :--- |
| Auth | `POST /api/login`, `POST /api/logout`, `GET /api/auth/status` |
| Web security | `GET /api/web-security`, `POST /api/web-security/auth`, `POST /api/web-security/2fa/{setup,confirm,disable}`, `POST /api/web-security/service/disable` |
| i18n | `GET /api/i18n?lang=` |
| VMs | `GET/POST /api/vms`, `POST /api/vms/{name}/{start,stop}`, `DELETE /api/vms/{name}` |
| Tasks | `GET /api/tasks/{id}` |
| Console | `GET /api/vms/{name}/console`, `GET /api/vms/{name}/screen.mjpeg`, `POST /api/vms/{name}/input` |
| Snapshots | `GET /api/snapshots`, `POST /api/vms/{name}/snapshots`, `POST .../snapshots/{id}/restore`, `DELETE .../snapshots/{id}` |
| Backups | `GET /api/backups`, `POST /api/vms/{name}/backups`, `POST .../backups/{id}/restore`, `DELETE .../backups/{id}` |
| Devices | `GET/POST /api/vms/{name}/usb`, `GET/POST /api/vms/{name}/disks`, `POST /api/vms/{name}/disk/resize`, `POST/DELETE /api/vms/{name}/installer`, `POST /api/vms/{name}/update-opencore` |
| Host | `GET /api/doctor`, `GET /api/gpus`, `GET /api/host`, `GET /api/stats`, `WS /api/ws/stats` |
| Desktop / VM Mode | `GET /api/desktop`, `POST /api/desktop/restore` |
| Logs and settings | `GET /api/vms/{name}/logs`, `GET /api/vms/{name}/settings`, `POST /api/vms/{name}/report` |
| Downloads | `GET /api/downloads`, `DELETE /api/downloads/{item}` |

## Production (ReimsOS)

Packaged as `reims-web`, with the `reims-web.service` systemd unit listening on
`0.0.0.0:8006`. Set the admin password via `/etc/reims/web-password`
(`REIMS_WEB_PASSWORD_FILE`) or `REIMS_WEB_PASSWORD` in the unit. Password and
2FA can also be configured from the Control Center (**Web Security**), which
writes to the same `web-auth.json`.

## Tests

```bash
PYTHONPATH=../reims-gui/src:src python -m unittest discover -s tests -p "test_*.py"
python3 ../scripts/frontend_bundle.py check
```

## Roadmap (Proxmox parity)

- [x] Dashboard with doctor, live CPU/RAM charts and VM cards
- [x] Start/stop/force-stop/delete + creation wizard with progress
- [x] Password + token auth, TOTP 2FA and i18n (pt_BR/en_US/es_ES)
- [x] Browser console (MJPEG + input forwarding) and VM Mode
- [x] Snapshots, backups and USB/disk/installer management
- [x] `.deb` packaging (`reims-web`) + systemd unit in the ISO
- [ ] Per-VM metrics via the guest agent

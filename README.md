# Reims Desktop

<div align="center">
  <img src="iso-builder/customization/reims-logo.png" alt="Reims Desktop Logo" width="140" />
  <h3>A Linux Distribution and Graphical Interface for Hardware-Accelerated macOS Virtualization via Vulkan</h3>
  <p>Built on Ubuntu 24.04 LTS (Noble) with an ultra-lightweight LXQt desktop, Calamares installer, and native <a href="https://github.com/steelbrain/reims-vgpu">reims-vgpu</a> integration.</p>
  <p><strong>Independent Unofficial Community Project</strong> &bull; No connection to Apple Inc. or upstream Reims &bull; Zero Apple binaries bundled.</p>
</div>

---

> [!CAUTION]
> ### ⚖️ Legal Disclaimers & Compliance
>
> 1. **No Connection to Apple Inc. or Reims:**  
>    **Reims Desktop is an independent, community-driven open-source project.** It has **no connection, affiliation, sponsorship, or endorsement with Apple Inc. or the upstream Reims (`steelbrain/reims-vgpu`) project or authors.** macOS, OS X, Mac, and Apple are registered trademarks of Apple Inc.
>
> 2. **Zero Apple Binaries Distributed (No Apple Code Bundled):**  
>    **This repository, ISO images, and Debian packages contain NO Apple proprietary binaries, bootroms, kernels, drivers, or copyrighted software.**  
>    Reims Desktop only provides standard open-source Linux software (KVM, QEMU, LXQt, and open-source helper utilities). All macOS recovery packages or installation media must be downloaded directly by the end user from Apple's public servers in accordance with Apple's software license agreements.

---

## 🚀 Overview

**Reims Desktop** is a specialized Linux operating system designed to turn any compatible x86_64 PC or laptop (Intel/AMD CPUs with NVIDIA or AMD dedicated GPUs) into a high-performance workstation for virtualizing **macOS** with near-native hardware GPU acceleration through **Vulkan** (`/dev/udmabuf` + KVM).

The system strips away bloatware, tunes the Linux kernel and graphics stack for minimal latency, and provides a turnkey experience with a graphical installer and control center available in English, Portuguese, and Spanish.

---

## 🛠️ Project Binaries (`reims-desktop*`)

All binaries in the project are standardized under the `reims-desktop*` prefix for consistent CLI and automated script usage:

| Binary | Description | Compatibility Alias |
| :--- | :--- | :--- |
| **`reims-desktop`** | Main Qt graphical application (Reims Desktop Control Center) to configure, download, and run macOS virtual machines. | `reims-gui` |
| **`reims-desktop-ctl`** | Command-line interface for host hardware diagnostics (`doctor`), GPU allocation, and VM lifecycle control. | `reims-ctl` |
| **`reims-desktop-update`** | System updater CLI to check, download, and apply OS component updates from GitHub Releases or Git master. | `reims-update` |
| **`reims-desktop-util`** | Disk image formatting and Apple recovery installer download automation utility. | `reims-util` |

---

## 📦 Repository Structure

```text
reims-desktop/
├── reims-gui/          # Qt6/PySide6 Graphical Interface (Reims Desktop) with i18n
├── reims-web/          # Proxmox-style Web Console (FastAPI + vanilla JS SPA, :8006)
├── packaging/          # Debian packaging automation (.deb files)
│   ├── templates/      # Base deb structures for reims-core, reims-gui, and reims-vgpu
│   └── scripts/        # Build scripts to compile and package all .deb artifacts
├── iso-builder/        # Lubuntu Live ISO remastering pipeline
│   ├── config/         # Calamares installer config and autostart
│   ├── customization/  # Plymouth dark themes, wallpapers, touchpad rules, welcome prompts
│   └── scripts/        # ISO scripts (remaster_iso.sh, slim_iso.sh)
├── deploy/             # ISO download site (nginx + docker compose on the VPS)
├── tests/              # Cross-component tests (APT repo, publishing guards, ISO pipeline)
├── scripts/            # APT repo generation, publishing checks, frontend bundle fingerprint
└── .github/workflows/  # CI/CD: Automated test verification and GitHub Releases publishing
```

---

## 🌿 Branching Strategy

The repository has exactly two long-lived branches. `master` and `development` were retired.

| Branch | Role | Publishes |
| :--- | :--- | :--- |
| **`main`** | **Production.** What ISOs and APT installs track. | APT at the repository root; stable GitHub Releases (`v*` tags). |
| **`nightly`** | Rolling integration. Every commit is built and tested. | APT at `/nightly`; a `nightly` pre-release (never marked *latest*). |

How the channels stay isolated:

- The `apt-repo.yml` workflow publishes `main` to the Pages root and `nightly` to
  `https://joaosantiag0.github.io/reims-desktop/nightly`. A production machine
  tracking the root source can never be upgraded to nightly code.
- Production deploys target the Pages root and the nightly deploy writes into a
  clean `/nightly` subdirectory, so publishing `main` never erases the nightly
  channel and the two channels cannot cancel each other (separate concurrency
  groups).
- `release.yml` only cuts stable Releases from `refs/heads/main` or `v*` tags;
  `nightly.yml` only ever opens a `nightly` **pre-release** (`make_latest: false`).
- Package versions identify their origin channel: `0.1.0+build.<UTC>+<sha>` on
  `main`, `0.1.0+nightly.<UTC>+<sha>` on `nightly`.

Workflow: land changes on `nightly`, let CI and nightly builds prove them, then
merge `nightly` → `main` to ship. Nightly is rebuilt daily at 04:17 UTC and on
every push.

### CI cost model

`ci.yml` runs two jobs in parallel, so the wall clock is the slowest job, not
the sum:

| Job | When | Contents |
| :--- | :--- | :--- |
| `test-and-package` | always | Unit/pipeline suites (`tests/`, `reims-gui`, `reims-web`). This is the required status check on `main`. |
| `packaging` | only when a path that lands in a `.deb` or the ISO changed (`packaging/**`, `iso-builder/**`, `reims-gui/**`, `reims-web/**`, `scripts/**`, `assets/**`, `tests/**`, `.github/workflows/**`) | Packaging + ISO remaster tests, `.deb` build and the artifact upload. Skipped on `development`. |

The `reims-web` tests install Node.js 22 and the frontend dependencies because
the console ships a Vite/React bundle checked into `reims-web/src/reims_web/static`.

Rules that keep it fast (and that the test suite guards):

- Tests never build the upstream QEMU stack: `build_all.sh --mock` (alias of
  `--simulated`/`--stable`) selects the stubbed packaging path.
- A newer push to the same branch cancels the run it superseded.
- Fixtures are synthetic: `tests/test_apt_repo.py` packages tiny `.deb` files
  instead of compiling the whole repository just to obtain inputs.

---

## 🔄 Continuous Update System

**Reims Desktop** provides accessible updates for both the desktop environment/programs and the underlying Linux operating system across multiple workflows:

### 1. Via Graphical Interface (Control Center)
- Click the **"Updates"** button on the top header of Reims Desktop (`reims-desktop`).
- The application queries the GitHub Releases API in the background, displays formatted release notes, and downloads/installs the latest packages with a single click.
- An optional checkbox allows updating the base operating system (Ubuntu security patches & drivers) simultaneously.

### 2. Via Command Line (CLI - Official Releases)
```bash
# Check if a new release is available
reims-desktop-update --check

# Download and install the latest release packages (.deb)
reims-desktop-update

# Update only Ubuntu distribution packages & drivers (APT)
reims-desktop-update --system

# Perform a full update of Reims Desktop + Ubuntu OS packages
reims-desktop-update --full
```

### 3. Via Git Rolling Update (Development)
```bash
# Perform a rolling update directly from the stable main branch
reims-desktop-update --git

# Or pull and compile the rolling nightly branch
reims-desktop-update --branch nightly

# Or checkout and build a specific commit
reims-desktop-update --commit <commit_hash>
```

### 4. Via Native Ubuntu APT Repository
Reims Desktop packages are published directly to an official APT repository hosted on GitHub Pages:
```bash
# Repository is pre-configured on Reims Desktop (/etc/apt/sources.list.d/reims.list)
sudo apt update && sudo apt upgrade
```

The repository (`noble/main`) is rebuilt and signed on every push to `main` and
`nightly` (in addition to `v*` tags) by the `apt-repo.yml` workflow, which
publishes the signed metadata (`InRelease`, `Release.gpg`) to
https://joaosantiag0.github.io/reims-desktop (`main`) and
`.../reims-desktop/nightly` (`nightly`). The signing
key lives in the `REIMS_APT_PRIVATE_KEY` GitHub secret; the matching public
key is shipped by `reims-core` as
`/usr/share/keyrings/reims-desktop-archive-keyring.gpg` (already referenced
by the pre-configured `reims.list` source, replacing the old
`[trusted=yes]` setup).

The repository publishes exactly three packages — `reims-core`, `reims-gui`
and `reims-web`. Every build carries its origin commit in the version
(`0.1.0+build.<UTC timestamp>+<commit>`), and the published tree includes a
`reims-commit` stamp in the same format as the ISO. The `apt-repo.yml`
workflow runs [`scripts/check_published_apt.py`](scripts/check_published_apt.py)
twice — before deploying and against the live GitHub Pages site — so a stale
publish (wrong commit, missing package) fails CI instead of going unnoticed.

#### `reims-vgpu` is a Release asset, not an APT package

`reims-vgpu` (the upstream QEMU build with `reims-graphics-pci`, ~212 MB) is
**intentionally absent from the APT repository** — this is not a packaging
bug:

| | `reims-core` / `reims-gui` / `reims-web` | `reims-vgpu` |
| :--- | :--- | :--- |
| Distribution | APT repository (`noble/main`, GitHub Pages) | GitHub Release asset `reims-vgpu-amd64.deb` |
| Updated by | `sudo apt update && sudo apt upgrade` | `reims-firstboot-setup` (first boot) |
| Why | Small packages the Pages 100 MB file limit can host | ~212 MB; GitHub Pages rejects files over 100 MB |
| Source | This repository's templates | Built from upstream `steelbrain/reims-vgpu` |

Consequences worth knowing:

* A plain `apt upgrade` updates the Reims Desktop components but **never** the
  upstream stack. The stack is fetched from
  `releases/latest/download/reims-vgpu-amd64.deb` by `reims-firstboot-setup`
  on first boot, or manually with
  `sudo apt install ./reims-vgpu-amd64.deb` after downloading the release asset.
* Do not add `dist/reims-vgpu_*.deb` back into the repository: besides
  exceeding the Pages limit, publishing the stub build with a higher version
  would replace the *real* upstream QEMU through `apt upgrade`.
* The APT landing page and install instructions must keep listing only the
  three APT packages.

---

## ⚡ High-Speed Hardware Sync & Direct Boot

For rapid development cycles and testing on physical machines or target laptops, see the [FAST_TRANSFER_GUIDE.md](FAST_TRANSFER_GUIDE.md):
- **Instant Memory Streaming:** Sync full code and packaging to the target host in ~2 seconds via piped SSH streams.
- **Direct Disk Remastering:** Update live installation media and kernel images directly on internal storage (`/dev/sda1` / `/mnt/installer/`) without writing to USB drives.
- **Raw High-Throughput Streams:** Transfer large ISO images at wire speed using `nc` or local HTTP streaming.

---

## 🧪 Automated Testing

This repository enforces strict code quality and automated test coverage rules (compliant with [agents.md](agents.md)):

```bash
# Run all test suites (Core & APT repo, ISO builder, Reims Desktop GUI, Debian Packaging, and Web Console)
python3 -m unittest discover -s tests -p "test_*.py"
python3 -m unittest discover -s iso-builder/tests -p "test_*.py"
PYTHONPATH=reims-gui/src python3 -m unittest discover -s reims-gui/tests -p "test_*.py"
python3 -m unittest discover -s packaging/tests -p "test_*.py"
PYTHONPATH=reims-gui/src:reims-web/src python3 -m unittest discover -s reims-web/tests -p "test_*.py"
```

---

## 💻 Local GUI Development

To run the Reims Desktop interface locally:

```bash
cd reims-gui
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Launch application (with mock mode support for systems without KVM/Vulkan)
python3 -m reims_gui.main --mock
```

---

## 🌐 Web Console (Proxmox-style)

Reims Desktop also ships a browser-based console (`reims-web`) listening on **:8006**, allowing the macOS VM fleet to be managed from any device on the LAN — dashboard with live host CPU/RAM charts, host diagnostics, GPU list, VM start/stop/delete and a creation wizard with live progress:

```bash
# Development (mock mode, no KVM/Vulkan required)
cd reims-web && source .venv/bin/activate
PYTHONPATH=../reims-gui/src:src python -m reims_web --mock --dev

# Production-like (with admin password)
REIMS_WEB_PASSWORD=s3cret PYTHONPATH=../reims-gui/src:src python -m reims_web
```

See [reims-web/README.md](reims-web/README.md) for the full API surface and the deployment notes (systemd unit on :8006).

---

## 📄 License, Trademarks & Compliance

* **Open-Source Licensing:** Distributed under open-source licenses (GPL/MIT). Refer to individual component packaging control files and license headers for details.
* **No Apple Proprietary Code:** This repository, generated `.deb` packages, and ISO builds do **not** host, distribute, or bundle any Apple intellectual property, proprietary macOS binaries, firmware, or recovery files.
* **Trademarks & Affiliation:** macOS, OS X, and Apple are registered trademarks of Apple Inc. Reims Desktop is an independent open-source community effort and has no affiliation, connection, or endorsement with Apple Inc. or the upstream Reims repository.

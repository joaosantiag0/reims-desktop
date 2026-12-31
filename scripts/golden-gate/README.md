# Golden Gate on Linux/KVM (experimental)

Helper files for testing the Linux build of `tqmane/reims-golden-gate` on a Linux x86-64
host with KVM, `/dev/udmabuf`, Vulkan, and kernel >= 7.2.

Nothing in this directory bundles Apple binaries. The `.ipsw`, OpenCore release, and
`GoldenGateKit-macos.tar.gz` are downloaded from their upstream/Apple URLs by the user.

## 0. Replicate on an installed Reims Desktop

`reims-core` installs `reims-golden-gate` (`/usr/bin/reims-golden-gate`) and these helper
files under `/usr/share/reims-desktop/golden-gate/`. The `reims-vgpu` package pins the
Golden Gate engine (`tqmane/reims-vgpu` `000f4824` + `qemu-reims-vgpu` `335289fb`), whose
`metal2vulkan` enables the NVIDIA unified-memory path that fixes Safari's Liquid Glass
toolbar/backdrop flicker on discrete GPUs; without that pin the generic Reims engine
renders the Safari URL bar with glitches on Golden Gate.

On the installed OS, with the Apple IPSW downloaded by the user:

```bash
reims-golden-gate build \
  --ipsw /path/to/UniversalMac_27.2.1_26B131_Restore.ipsw \
  --start
```

This verifies the IPSW, downloads/verifies `GoldenGateKit-macos.tar.gz`, clones the pinned
upstream `tqmane/reims-golden-gate` checkout into the cache, applies `linux-kvm.patch`,
uses the installed Reims OS QEMU/OVMF to build the zero-donor disk, prepares `OpenCore.img`
with the EFI partition fix, and registers the VM with `reims-ctl` using the disk in place.
The VM then appears in the Reims Desktop Control Center and in the Reims Web Console on
port 8006, with `graphics=reims-vgpu` and the discrete GPU automatically selected.

By default `build` also uses NullMoth Liberator Beta 12 (`v3.0.0-beta.12`) for Apple-silicon
programs: it downloads and verifies `nullmoth-v3-kit-3.0.0-beta.12.tar.gz`, applies
`liberator-kvm.patch` on top of `linux-kvm.patch`, installs the patched a2x system package
into the target APFS volumes from Recovery, swaps `HaoExec.kext` for `a2x_exec_hook.kext`
in OpenCore, and adds the a2x boot arguments. Reims uses the virtual ReimsGraphics display,
so the package's NVIDIA WindowServer/loginwindow gates and 26B123 DriverKit recipe stay off;
the target's `shasum`/`cmp`/`file` tools are used from Recovery. Pass `--translator hao` to
keep the previous tqmane Hao runtime, or `--liberator-kit PATH` for an already downloaded
kit. Liberator is licensed under PolyForm Noncommercial 1.0.0 (`Required Notice: Copyright
(c) 2026 NullMoth Systems (https://nullmothsystems.com)`); the kit is downloaded but not
bundled here, and license/notice details live in `LIBERATOR-NOTICE.md`.

The same build is available from the Reims Desktop Control Center: open **New VM**, choose
**macOS 27 Golden Gate (26B131)** under **Select macOS Version**, enter the path to the Apple
IPSW downloaded by you, and click **Create**. The wizard invokes
`/usr/bin/reims-golden-gate build` with the selected CPU/RAM/GPU values, streams its progress
and logs in the creation dialog, and registers the finished VM with `reims-ctl` so it can be
started from the Control Center. The Reims Web Console creation wizard exposes the same
**macOS 27 Golden Gate (26B131)** release with the required Golden Gate IPSW field and
configures the VM through the same `reims-golden-gate build` helper.

To register an already built disk/OpenCore pair instead:

```bash
reims-golden-gate register \
  --disk /path/to/golden-gate.qcow2 \
  --opencore /path/to/OpenCore.img
```

The helper never bundles Apple binaries; the IPSW must be supplied locally and ~120 GB of
disk space is needed for the zero-donor build.

### Per-VM reims-vgpu versions and candidate testing

Each VM can pin a complete reims-vgpu stack (matching `reims-ctl`, `reims-util`, QEMU binaries and,
for Golden Gate, a `GoldenGateKit`) independently of the host default. The catalog lives in
`~/.local/share/reims-desktop/vgpu-versions/<id>/manifest.json`, and the pin is stored as
`.reims-desktop-vgpu.json` inside the VM directory.

```bash
# Register an existing stack directory (or copy it with --copy)
reims-desktop-vgpu add gg-000f4824 /path/to/reims-vgpu-stack \
  --label "Golden Gate pinned" --repo https://github.com/tqmane/reims-vgpu \
  --commit 000f4824 --kit /path/to/GoldenGateKit-macos.tar.gz

# Or install a release archive (local file or URL) with optional SHA-256 check
reims-desktop-vgpu add-archive nightly-2026-12-30 \
  https://github.com/steelbrain/reims-vgpu/releases/download/.../reims-vgpu-...tar.gz \
  --sha256 <hex>

reims-desktop-vgpu list
reims-desktop-vgpu pin Golden-Gate gg-000f4824
reims-desktop-vgpu default-golden-gate gg-000f4824   # default for new Golden Gate VMs

# Boot the stopped VM with each candidate headless, observe its log, then pin the winner
reims-desktop-vgpu test-golden-gate Golden-Gate \
  --versions gg-000f4824,nightly-2026-12-30 --boot-wait 25 --pin-best
```

Each candidate runs with `REIMS_CTL_QEMU` (and `REIMS_CTL_BIN`/`REIMS_GOLDEN_GATE_KIT` when
present) pointing at its own stack, so guest kexts, option ROM and QEMU stay matched. Capabilities
are probed from each version's `reims-ctl --help`; the GUI/Web disable unsupported fields and the
command builders omit flags the selected version does not expose. Results and
log tails are saved under `~/.local/share/reims-desktop/vgpu-tests/`. The same controls are exposed
in the Control Center VM settings (`reims-vgpu` tab) and in the Web Console.

## 1. Adapt the upstream builder for Linux

```bash
git clone https://github.com/tqmane/reims-golden-gate.git
cd reims-golden-gate
git checkout 5821cb106200de169bd72c8fe6247679fcfeeb55
git apply /path/to/reims-desktop/scripts/golden-gate/linux-kvm.patch

git clone https://github.com/tqmane/reims-vgpu.git
```

`linux-kvm.patch` makes `tools/ipsw_builder.py` select QEMU/KVM on Linux (using the host's
OVMF package when the engine's `edk2-i386-vars.fd` is absent, and defaulting to `qemu-img`
instead of `qemu-img.exe`), keeps the builder's temporary `gg-work.qcow2` on disk beside the
output disk (instead of `/tmp`, which is tmpfs on many desktop Linux installs), and lets
`ipsw-stream` read the already-verified IPSW over the local `10.0.2.2` bridge and fall back
to `ipsw fw aea -b <key> -o <dir>` when Recovery's BaseSystem lacks `/usr/bin/aea`. It also
fixes the `golden-gate-userspace/payload/*.dmg` paths the driver mounts, downloads the pinned
`InstallAssistant.pkg` once and passes its local path to `donor-inputs` (instead of a URL
without `--pins`), and fixes `tools/guest_assemble_driver.py` disk selection when macOS
Recovery does not expose the QEMU NVMe serial through `diskutil info` (matching the 90 GiB
work disk by exact size). It removes the shell bootstrapper's broken `grep -i Virtual` disk
probe that erased the recovery image instead of the 90 GiB work disk. The guest driver also
stages the sealed `golden_gate_userspace` payload directory directly (without the extra
`payload/` nesting), lets the disposable Recovery target an internal QEMU NVMe disk through
`REIMS_GG_ALLOW_INTERNAL_DISK=1`, resolves the target APFS container before installing the
patched hao runtime and arm64 tools, and works around Recovery's limited toolset (KDK
expansion on the work volume, `python3` wrappers for recipe `make.sh`, and owner fixes).

`liberator-kvm.patch` is applied after `linux-kvm.patch` when `--translator liberator` is
selected. It serves the Liberator kit and `tools/liberator_system.py` over the Recovery
bridge, passes `--liberator-kit-url` to the guest driver, and makes the guest install the
a2x system package cross-volume instead of the Hao runtime/tools. `--translator hao` applies
only `linux-kvm.patch` and keeps the original Hao behavior.

On a host where `/tmp` is tmpfs, make sure the output `.qcow2` lives on a disk-backed
filesystem with enough free space (~120 GB). Pre-downloading the pinned `InstallAssistant.pkg`
to `~/.cache/reims-golden-gate/sha256/<donor_installer_sha256>` makes the builder serve it
locally over the bridge instead of proxying 18 GB from Apple during the guest run.
The guest driver accepts `REUSE_GG_WORK=1` when re-run inside the same Recovery to skip
re-extracting the already-downloaded payload/kit while debugging.

## 2. Build the Golden Gate disk (zero-donor Recovery)

Use the `qemu-system-x86_64` and `qemu-img` from the spike workflow artifact
(`golden-gate-linux-x64`).

```bash
cd reims-golden-gate
python3 tools/ipsw_builder.py \
  --ipsw /path/to/UniversalMac_27.2.1_26B131_Restore.ipsw \
  --out-qcow2 /path/to/golden-gate.qcow2 \
  --out-oc-dir /path/to/golden-gate.qcow2.gg-oc \
  --kit /path/to/GoldenGateKit-macos.tar.gz \
  --qemu-exe /path/to/qemu/current/bin/qemu-system-x86_64 \
  --qemu-img /path/to/qemu/current/bin/qemu-img \
  --zero-donor
```

Verify the IPSW SHA-256 against `manifest/pins.json` (`233e85a0...`) and the kit against
its release `.sha256` (`979f1be5...`). The zero-donor builder boots Apple Recovery with
OpenCore, drives it via QMP, and writes the assembled disk + `gg-oc` bundle.

## 3. Prepare the OpenCore image

```bash
python3 /path/to/reims-desktop/scripts/golden-gate/prepare_opencore.py \
  --gg-oc /path/to/golden-gate.qcow2.gg-oc \
  --out-dir /path/to/vm \
  --qemu-img /path/to/qemu/current/bin/qemu-img
```

The script fetches OpenCore 1.0.8 (pinned SHA-256) and the Golden Gate profile helpers from
the pinned upstream `tqmane/reims-manager` commit into `~/.cache/reims-golden-gate`, applies
the Golden Gate kext/patch profile to the exported `.gg-oc` bundle, fills OpenCore 1.0.8's
required `HideVerbose` driver key, generates an `iMac20,1` serial/MLB with OpenCore's Linux
`macserial`, validates with `ocvalidate`, and writes `vm/OpenCore.img`. The image's FAT
partition is marked with MBR type `0xEF` (EFI System Partition) so macOS does not try to
auto-mount the OpenCore disk with FSKit on boot; that mount hangs `diskarbitrationd` and
`Setup Assistant` stays forever on the Apple logo progress screen.

## 4. Boot and inspect

```bash
ROM=/path/to/kit/extracted/reims-graphics/ReimsGraphics.rom \
DISK=/path/to/golden-gate.qcow2 \
OPEN_CORE_IMG=/path/to/vm/OpenCore.img \
QEMU=/path/to/qemu/current/bin/qemu-system-x86_64 \
GPU_SELECT=10de:2520 \
bash /path/to/reims-desktop/scripts/golden-gate/boot_golden_gate.sh
```

On a headless host the run directory (`$PWD/runs/<timestamp>/`) holds `serial.log`,
`stderr.log`, `OVMF_VARS.fd`, and `qemu.pid`. Inspect the screen over the QMP port (default
`4444`):

```bash
python3 /path/to/reims-desktop/scripts/golden-gate/qmp_client.py \
  --port 4444 screendump --out screen.png
python3 /path/to/reims-desktop/scripts/golden-gate/qmp_client.py --port 4444 status
```

`GPU_SELECT` is optional; use `10de:2520` for an NVIDIA RTX 3060 Laptop GPU or `default`
to let reims-vgpu choose the GPU. Keep `REIMS_VGPU_WINDOW=0` on headless hosts. Once macOS
WindowServer starts, the reims-graphics device renders into its host X11 window, so QMP
`screendump` shows only the boot framebuffer. On a desktop host run with
`DISPLAY=:0 REIMS_VGPU_WINDOW=1` and capture the window with `scrot`.

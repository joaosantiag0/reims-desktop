#!/usr/bin/env python3
"""Install the NullMoth Liberator Beta 12 (a2x) system package into a Golden Gate disk.

The module is stdlib-only and runs in two places:

- on the Linux host, where tests exercise the pure package patching helpers;
- inside the macOS Recovery guest during ``reims-golden-gate build``, where
  :func:`install_liberator_target` mounts the target APFS volumes and runs the
  patched installer cross-volume, the same way the manual notebook test proved.

Liberator Beta 12's package is built for macOS 27.2 (26B123). Reims Golden Gate
images are macOS 27.2.1 (26B131), which carries the same x86_64 kernel
(``xnu-13432.41.4~25``), so the a2x exec hook verifies and arms there. The
package still needs a few Reims-specific adjustments:

- accept the 26B131 target build in ``BUILT-ON.txt``;
- leave the ReimsGraphics display path alone instead of installing the
  NullMoth NVIDIA WindowServer/loginwindow gates;
- tolerate the cryptex DriverKit cache Reims already ships instead of the
  26B123 DriverKit recipe;
- prefer the target's own ``shasum``/``cmp``/``file`` tools and Perl modules in
  Recovery, where those tools are absent from BaseSystem.
"""
from __future__ import annotations

import hashlib
import os
import plistlib
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

LIBERATOR_TAG = "v3.0.0-beta.12"
LIBERATOR_KIT_NAME = "nullmoth-v3-kit-3.0.0-beta.12.tar.gz"
LIBERATOR_KIT_URL = (
    "https://github.com/nullmoth/liberator/releases/download/"
    f"{LIBERATOR_TAG}/{LIBERATOR_KIT_NAME}"
)
LIBERATOR_KIT_SHA256 = "252f94b17d1fb63524f6e05964eb9ff46573767afa5f0a79b8524b370b2ced62"
LIBERATOR_LICENSE = "PolyForm Noncommercial 1.0.0"
LIBERATOR_LICENSE_URL = "https://polyformproject.org/licenses/noncommercial/1.0.0"
LIBERATOR_REQUIRED_NOTICE = "Required Notice: Copyright (c) 2026 NullMoth Systems (https://nullmothsystems.com)"
LIBERATOR_A2X_KEXT = "a2x_exec_hook.kext"
REIMS_BUILD = "26B131"

_SYSTEM_PREFIX = "v3-kit/system"


def _replace_once(text: str, old: str, new: str, what: str) -> str:
    if old not in text:
        raise RuntimeError(f"Liberator system package: expected text not found ({what})")
    return text.replace(old, new, 1)


def _rewrite_md5sums(package_dir: Path) -> None:
    md5_file = package_dir / "MD5SUMS"
    if not md5_file.is_file():
        raise RuntimeError("Liberator system package has no MD5SUMS")
    rows: list[str] = []
    for line in md5_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        _, rel = line.split("  ", 1)
        rel_clean = rel[2:] if rel.startswith("./") else rel
        target = package_dir / rel_clean
        if not target.is_file():
            raise RuntimeError(f"Liberator system package MD5SUMS names a missing file: {rel_clean}")
        digest = hashlib.md5(target.read_bytes()).hexdigest()
        rows.append(f"{digest}  ./{rel_clean}")
    md5_file.write_text("\n".join(rows) + "\n", encoding="utf-8")


def patch_system_package(system_dir: Path, build: str = REIMS_BUILD) -> None:
    """Patch an extracted ``v3-kit/system`` directory for a Reims 26B131 disk."""
    built_on = system_dir / "BUILT-ON.txt"
    if not built_on.is_file():
        raise RuntimeError("Liberator system package has no BUILT-ON.txt")
    text = built_on.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^BuildVersion:\s*\S+\s*$", f"BuildVersion:\t\t{build}", text)
    built_on.write_text(text, encoding="utf-8")

    installer = system_dir / "install-system.sh"
    script = installer.read_text(encoding="utf-8")
    # Let Recovery use the target volume's tools/modules instead of hardcoded
    # /usr/bin paths that are absent from BaseSystem.
    script = script.replace("/usr/bin/shasum", "$SHASUM")
    script = script.replace("/usr/bin/file", "$FILE")
    script = script.replace("cmp -s", "$CMP -s")
    script = _replace_once(
        script,
        'MODE=dry; SYS=""; DATA=""',
        'MODE=dry; SYS=""; DATA=""\n'
        'SHASUM=${SHASUM:-/usr/bin/shasum}; CMP=${CMP:-/usr/bin/cmp}; FILE=${FILE:-/usr/bin/file}',
        "install-system tool defaults",
    )
    script = _replace_once(
        script,
        'else\n'
        '  die "the DriverKit cache is missing: it is made from Apple\'s own file in the macOS 27 restore image when macOS 27 is laid down, and this system has none that matches the recipe"\n'
        'fi',
        'else\n'
        '  echo "  NOTE Reims: no /System/DriverKit cache matching the 26B123 recipe; keeping the Reims cryptex cache as it is"\n'
        'fi',
        "DriverKit cache refusal",
    )
    script = _replace_once(
        script,
        'gate_job /System/Library/LaunchDaemons/com.apple.WindowServer.plist /System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer /Library/NullMoth/bringup/ws-gate.sh ws\n'
        'gate_job /System/Library/LaunchDaemons/com.apple.loginwindow.plist /System/Library/CoreServices/loginwindow.app/Contents/MacOS/loginwindow /Library/NullMoth/bringup/lw-gate.sh lw',
        '# Reims: the virtual GPU is ReimsGraphics, not NullMoth\'s NVIDIA driver, so leave Apple\'s WindowServer and loginwindow jobs as they are.\n'
        'echo "  NOTE Reims: WindowServer and loginwindow gates are not installed (ReimsGraphics keeps the display path)"',
        "NVIDIA WindowServer/loginwindow gates",
    )
    installer.write_text(script, encoding="utf-8")

    mkroute = system_dir / "a2x" / "mkroute.sh"
    route = mkroute.read_text(encoding="utf-8")
    route = route.replace("/usr/bin/shasum", "$SHASUM")
    route = _replace_once(
        route,
        "set -u",
        "set -u\nSHASUM=${SHASUM:-/usr/bin/shasum}",
        "mkroute shasum default",
    )
    mkroute.write_text(route, encoding="utf-8")

    _rewrite_md5sums(system_dir)


def extract_system_package(kit_tar: Path, dest: Path) -> Path:
    """Extract only ``v3-kit/system`` from the Liberator kit archive into ``dest``."""
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(kit_tar, "r:gz") as tf:
        members = [
            m for m in tf.getmembers()
            if m.name.startswith(_SYSTEM_PREFIX + "/") and m.name != _SYSTEM_PREFIX + "/"
        ]
        if not members:
            raise RuntimeError(f"{kit_tar} carries no {_SYSTEM_PREFIX} package")
        for member in members:
            member.name = member.name[len(_SYSTEM_PREFIX):].lstrip("/")
        tf.extractall(path=dest, members=members, filter="data")
    return dest


def extract_a2x_kext(kit_tar: Path, dest: Path) -> Path:
    """Extract ``v3-kit/Kexts/a2x_exec_hook.kext`` into ``dest/a2x_exec_hook.kext``."""
    prefix = f"v3-kit/Kexts/{LIBERATOR_A2X_KEXT}"
    with tarfile.open(kit_tar, "r:gz") as tf:
        members = [
            m for m in tf.getmembers()
            if m.name.startswith(prefix + "/") and m.name != prefix + "/"
        ]
        if not members:
            raise RuntimeError(f"{kit_tar} carries no {prefix}")
        dest.mkdir(parents=True, exist_ok=True)
        out = dest / LIBERATOR_A2X_KEXT
        if out.exists():
            shutil.rmtree(out)
        for member in members:
            member.name = member.name[len("v3-kit/Kexts/"):]
        tf.extractall(path=dest, members=members, filter="data")
    return out


def _apfs_volumes(disk_dev: str) -> tuple[str, str]:
    raw = subprocess.check_output(["diskutil", "apfs", "list", "-plist"])
    data = plistlib.loads(raw)
    disk_name = disk_dev.removeprefix("/dev/")
    containers = data.get("Containers", [])
    chosen = None
    for container in containers:
        stores = [str(s.get("DeviceIdentifier", "")) for s in container.get("PhysicalStores", [])]
        if any(s == disk_name or s.startswith(disk_name + "s") for s in stores):
            chosen = container
            break
    if chosen is None:
        raise RuntimeError(f"no APFS container contains {disk_dev}")
    system_dev = data_dev = ""
    for volume in chosen.get("Volumes", []):
        roles = volume.get("Roles", [])
        if "System" in roles:
            system_dev = str(volume.get("DeviceIdentifier", ""))
        if "Data" in roles:
            data_dev = str(volume.get("DeviceIdentifier", ""))
    if not system_dev or not data_dev:
        raise RuntimeError(f"APFS container for {disk_dev} lacks System/Data volumes")
    return system_dev, data_dev


def _recovery_env(system_mount: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "SHASUM": str(system_mount / "usr/bin/shasum"),
        "CMP": str(system_mount / "usr/bin/cmp"),
        "FILE": str(system_mount / "usr/bin/file"),
        "MAGIC": str(system_mount / "usr/share/file/magic"),
    })
    perl_dirs = [
        "System/Library/Perl/5.34/darwin-thread-multi-2level",
        "System/Library/Perl/5.34",
        "Network/Library/Perl/5.34/darwin-thread-multi-2level",
        "Network/Library/Perl/5.34",
        "Library/Perl/5.34/darwin-thread-multi-2level",
        "Library/Perl/5.34",
        "Library/Perl/Updates/5.34.1",
    ]
    env["PERL5LIB"] = ":".join(str(system_mount / rel) for rel in perl_dirs)
    return env


def install_liberator_target(
    disk_dev: str,
    kit_tar: Path,
    build: str = REIMS_BUILD,
    *,
    work_dir: Path | None = None,
    progress=None,
) -> None:
    """Install the patched Liberator a2x system package into ``disk_dev`` from Recovery."""
    def emit(message: str) -> None:
        print(message, flush=True)
        if progress is not None:
            progress(message)

    tmp_ctx = tempfile.TemporaryDirectory(prefix="gg-liberator-") if work_dir is None else None
    try:
        work = Path(tmp_ctx.name) if tmp_ctx is not None else Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)
        system_dir = work / "system"
        if system_dir.exists():
            shutil.rmtree(system_dir)
        extract_system_package(kit_tar, system_dir)
        patch_system_package(system_dir, build)

        sys_dev, data_dev = _apfs_volumes(disk_dev)
        sys_mnt = work / "mnt-level-sys"
        data_mnt = work / "mnt-level-data"
        for path in (sys_mnt, data_mnt):
            if path.exists():
                shutil.rmtree(path)
            path.mkdir(parents=True)
        for dev in (sys_dev, data_dev):
            subprocess.run(["diskutil", "unmount", dev], check=False)

        mounted = False
        try:
            subprocess.run(
                ["diskutil", "mount", "-mountPoint", str(sys_mnt), sys_dev],
                check=True,
            )
            subprocess.run(
                ["diskutil", "mount", "-mountPoint", str(data_mnt), data_dev],
                check=True,
            )
            mounted = True
            hao_daemon = data_mnt / "Library/LaunchDaemons/com.reims.hao-embedd.plist"
            if hao_daemon.exists():
                hao_daemon.unlink()
            env = _recovery_env(sys_mnt)
            installer = system_dir / "install-system.sh"
            emit("==> Checking the Liberator Beta 12 system package (dry run) ...")
            subprocess.run(
                ["/bin/bash", str(installer), "--system", str(sys_mnt), "--data", str(data_mnt), "--dry-run"],
                cwd=system_dir,
                env=env,
                check=True,
            )
            emit("==> Installing the Liberator Beta 12 (a2x) system package ...")
            subprocess.run(
                ["/bin/bash", str(installer), "--system", str(sys_mnt), "--data", str(data_mnt), "--apply"],
                cwd=system_dir,
                env=env,
                check=True,
            )
            emit("==> Creating the APFS root snapshot for the installed system files ...")
            subprocess.run(
                ["/usr/sbin/bless", "--mount", str(sys_mnt), "--bootefi", "--create-snapshot"],
                check=True,
            )
        finally:
            if mounted:
                for path in (data_mnt, sys_mnt):
                    subprocess.run(["diskutil", "unmount", str(path)], check=False)
            subprocess.run(["sync"], check=False)
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

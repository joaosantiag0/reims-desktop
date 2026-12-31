#!/usr/bin/env python3
"""Prepare a bootable Golden Gate OpenCore raw image for the Linux QEMU test.

Consumes the `.gg-oc` bundle exported by tqmane/reims-golden-gate's
tools/ipsw_builder.py and a pinned OpenCore-1.0.8-RELEASE zip. The OpenCore
base/profile helper scripts are fetched from tqmane/reims-manager at the pinned
commit (verified by SHA-256) into the local cache instead of being vendored here.
"""
from __future__ import annotations

import argparse
import hashlib
import plistlib
import re
import shutil
import subprocess
import sys
import urllib.request
import uuid
from pathlib import Path

OPEN_CORE_VERSION = "1.0.8"
OPEN_CORE_URL = (
    "https://github.com/acidanthera/OpenCorePkg/releases/download/1.0.8/"
    "OpenCore-1.0.8-RELEASE.zip"
)
OPEN_CORE_SHA256 = "2011e8b7216ecb2645d97ea710df965947edd406846e92050b9bc4190be6d27b"

HELPERS = {
    "base.py": (
        "https://raw.githubusercontent.com/tqmane/reims-manager/"
        "91c1f34d85b68ec4a413af476edd3c9ef93203d1/backend/opencore/base.py",
        "aa09da27dd93f6f2bd691614b1a021a09827dc9de1a11042b4b721d009eb668b",
    ),
    "golden-gate-profile.py": (
        "https://raw.githubusercontent.com/tqmane/reims-manager/"
        "91c1f34d85b68ec4a413af476edd3c9ef93203d1/backend/opencore/golden-gate-profile.py",
        "30f24d8ddf10eebeffea3b44aa88ecd79ad45711581db74b1e38daf4c8521515",
    ),
    "rgfx_pointer_fix.py": (
        "https://raw.githubusercontent.com/tqmane/reims-golden-gate/"
        "5821cb106200de169bd72c8fe6247679fcfeeb55/tools/rgfx_pointer_fix.py",
        "40a91d9e5be103cc8d4643183fa2a3463ac25ebe7922acb4bd33b3857c129197",
    ),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_helpers(helpers_dir: Path) -> Path:
    helpers_dir.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in HELPERS.items():
        dest = helpers_dir / name
        if dest.is_file() and sha256_file(dest) == expected:
            continue
        tmp = dest.with_suffix(dest.suffix + ".part")
        with urllib.request.urlopen(url, timeout=60) as resp:
            tmp.write_bytes(resp.read())
        actual = sha256_file(tmp)
        if actual != expected:
            tmp.unlink(missing_ok=True)
            raise SystemExit(f"SHA-256 mismatch for {name}: {actual} != {expected}")
        tmp.replace(dest)
    return helpers_dir


A2X_HOOK_KEXT = "a2x_exec_hook.kext"
A2X_BOOT_ARGS = ("a2xbootarm=1", "a2x_conlive=1", "amfi=0x80")
AUTO_BOOT_TIMEOUT = 5


def apply_auto_boot(config: dict) -> None:
    """Skip the built-in text picker and auto-boot the default entry.

    The upstream base.py sets Timeout=0, and Sample.plist enables ShowPicker, so
    OpenCore waits forever on its text menu instead of starting macOS.
    """
    boot = config.setdefault("Misc", {}).setdefault("Boot", {})
    boot["ShowPicker"] = False
    boot["Timeout"] = AUTO_BOOT_TIMEOUT


def apply_a2x_hook(config: dict) -> None:
    """Swap OpenCore's HaoExec hook for Liberator's a2x exec hook and add its boot args."""
    kernel = config.setdefault("Kernel", {})
    entries = kernel.setdefault("Add", [])
    replaced = False
    output = []
    for entry in entries:
        if isinstance(entry, dict) and entry.get("BundlePath") == "HaoExec.kext":
            entry = dict(entry)
            entry["BundlePath"] = A2X_HOOK_KEXT
            entry["ExecutablePath"] = "Contents/MacOS/a2x_exec_hook"
            entry["Comment"] = "a2x exec hook (Liberator Beta 12)"
            output.append(entry)
            replaced = True
        else:
            output.append(entry)
    if not replaced:
        output.append({
            "Arch": "x86_64",
            "BundlePath": A2X_HOOK_KEXT,
            "Comment": "a2x exec hook (Liberator Beta 12)",
            "Enabled": True,
            "ExecutablePath": "Contents/MacOS/a2x_exec_hook",
            "MaxKernel": "27.99.99",
            "MinKernel": "27.0.0",
            "PlistPath": "Contents/Info.plist",
        })
    kernel["Add"] = output
    nvram = config.setdefault("NVRAM", {}).setdefault("Add", {})
    apple = nvram.setdefault("7C436110-AB2A-4BBB-A880-FE41995C9F82", {})
    tokens = str(apple.get("boot-args", "")).split()
    for token in A2X_BOOT_ARGS:
        if token not in tokens:
            tokens.append(token)
    apple["boot-args"] = " ".join(tokens)


def ensure_opencore_zip(cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / f"OpenCore-{OPEN_CORE_VERSION}-RELEASE.zip"
    if dest.is_file() and sha256_file(dest) == OPEN_CORE_SHA256:
        return dest
    tmp = dest.with_suffix(".zip.part")
    with urllib.request.urlopen(OPEN_CORE_URL, timeout=120) as resp:
        tmp.write_bytes(resp.read())
    actual = sha256_file(tmp)
    if actual != OPEN_CORE_SHA256:
        tmp.unlink(missing_ok=True)
        raise SystemExit(f"SHA-256 mismatch for OpenCore zip: {actual}")
    tmp.replace(dest)
    return dest


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gg-oc", type=Path, required=True, help="Exported .gg-oc bundle directory")
    ap.add_argument("--opencore-pkg", type=Path, help="Extracted OpenCore-1.0.8-RELEASE directory")
    ap.add_argument("--out-dir", type=Path, required=True, help="Output directory for root/ and OpenCore.img")
    ap.add_argument("--qemu-img", type=Path, required=True, help="qemu-img binary that supports vvfat")
    ap.add_argument("--cache-dir", type=Path, default=Path.home() / ".cache" / "reims-golden-gate")
    ap.add_argument("--helpers-dir", type=Path)
    ap.add_argument("--model", default="iMac20,1")
    ap.add_argument(
        "--a2x-hook-kext",
        type=Path,
        help="extracted Liberator a2x_exec_hook.kext directory (replaces HaoExec in the config)",
    )
    args = ap.parse_args()

    gg = args.gg_oc.resolve()
    out = args.out_dir.resolve()
    cache = args.cache_dir.resolve()
    helpers = ensure_helpers((args.helpers_dir or (cache / "opencore-helpers")).resolve())

    if not (gg / "Kexts").is_dir() or not (gg / "Drivers").is_dir():
        raise SystemExit(f"Invalid .gg-oc bundle: {gg}")

    if args.opencore_pkg:
        pkg = args.opencore_pkg.resolve()
    else:
        oc_zip = ensure_opencore_zip(cache)
        pkg = out / "OpenCore-pkg"
        if pkg.exists():
            shutil.rmtree(pkg)
        pkg.mkdir(parents=True)
        import zipfile

        with zipfile.ZipFile(oc_zip) as zf:
            zf.extractall(pkg)

    if not (pkg / "Docs" / "Sample.plist").is_file():
        raise SystemExit(f"Invalid extracted OpenCore package: {pkg}")

    efi = out / "root"
    if efi.exists():
        shutil.rmtree(efi)
    (efi / "EFI" / "BOOT").mkdir(parents=True)
    (efi / "EFI" / "OC" / "Drivers").mkdir(parents=True)
    (efi / "EFI" / "OC" / "Kexts").mkdir(parents=True)

    for src, dst in (
        ("X64/EFI/BOOT/BOOTx64.efi", "EFI/BOOT/BOOTx64.efi"),
        ("X64/EFI/OC/OpenCore.efi", "EFI/OC/OpenCore.efi"),
        ("X64/EFI/OC/Drivers/OpenRuntime.efi", "EFI/OC/Drivers/OpenRuntime.efi"),
        ("X64/EFI/OC/Drivers/OpenPartitionDxe.efi", "EFI/OC/Drivers/OpenPartitionDxe.efi"),
        ("X64/EFI/OC/Drivers/OpenHfsPlus.efi", "EFI/OC/Drivers/OpenHfsPlus.efi"),
    ):
        shutil.copy2(pkg / src, efi / dst)

    shutil.copy2(gg / "Drivers" / "apfs.efi", efi / "EFI/OC/Drivers/apfs.efi")
    for kext in sorted((gg / "Kexts").iterdir()):
        if kext.is_dir():
            shutil.copytree(kext, efi / "EFI/OC/Kexts" / kext.name, dirs_exist_ok=True)

    if args.a2x_hook_kext:
        hook_src = args.a2x_hook_kext.resolve()
        if not (hook_src / "Contents/Info.plist").is_file() or not (
            hook_src / "Contents/MacOS/a2x_exec_hook"
        ).is_file():
            raise SystemExit(f"Invalid a2x_exec_hook.kext directory: {hook_src}")
        hook_dst = efi / "EFI/OC/Kexts" / A2X_HOOK_KEXT
        if hook_dst.exists():
            shutil.rmtree(hook_dst)
        shutil.copytree(hook_src, hook_dst)
        hao_exec = efi / "EFI/OC/Kexts/HaoExec.kext"
        if hao_exec.exists():
            shutil.rmtree(hao_exec)

    plist = efi / "EFI/OC/config.plist"
    run([sys.executable, str(helpers / "base.py"), str(pkg / "Docs/Sample.plist"), str(plist)])
    patched = efi / "EFI/OC/config.golden-gate.plist"
    profile_cmd = [
        sys.executable,
        str(helpers / "golden-gate-profile.py"),
        str(plist),
        str(patched),
        "Enable",
        "--kexts-dir",
        str(efi / "EFI/OC/Kexts"),
        "--drivers-dir",
        str(efi / "EFI/OC/Drivers"),
    ]
    kpatches = gg / "kernel-patches.json"
    if kpatches.is_file():
        profile_cmd += ["--kernel-patches", str(kpatches)]
    run(profile_cmd)
    patched.replace(plist)

    # OpenCore 1.0.8 expects HideVerbose on every UEFI driver entry; the upstream
    # golden-gate-profile.py adds the APFS entry without it.
    cfg = plistlib.loads(plist.read_bytes())
    apply_auto_boot(cfg)
    if args.a2x_hook_kext:
        apply_a2x_hook(cfg)
    for driver in cfg.get("UEFI", {}).get("Drivers", []):
        if isinstance(driver, dict):
            driver.setdefault("HideVerbose", False)
    plist.write_bytes(plistlib.dumps(cfg, sort_keys=False))

    # Generate a valid iMac20,1 serial/MLB pair with the OpenCore Linux helper.
    macserial_name = "macserial.linux" if sys.platform.startswith("linux") else "macserial"
    macserial = pkg / "Utilities/macserial" / macserial_name
    if macserial.is_file():
        macserial.chmod(0o755)
        res = subprocess.run(
            [str(macserial), "-m", args.model, "-n", "1"],
            capture_output=True,
            text=True,
            check=True,
        )
        m = re.search(r"^([A-Z0-9]{10,12})\s*\|\s*([A-Z0-9]{17})$", res.stdout, re.M)
        if not m:
            raise SystemExit(f"macserial returned no pair: {res.stdout!r} {res.stderr!r}")
        cfg = plistlib.loads(plist.read_bytes())
        generic = cfg.setdefault("PlatformInfo", {}).setdefault("Generic", {})
        generic.update(SystemSerialNumber=m.group(1), MLB=m.group(2))
        if not generic.get("SystemUUID"):
            generic["SystemUUID"] = str(uuid.uuid4()).upper()
        if not generic.get("ROM"):
            generic["ROM"] = b"\x02\x52\x45\x49\x4d\x53"
        generic["SystemProductName"] = args.model
        plist.write_bytes(plistlib.dumps(cfg, sort_keys=False))

    ocvalidate_name = "ocvalidate.linux" if sys.platform.startswith("linux") else "ocvalidate"
    ocvalidate = pkg / "Utilities/ocvalidate" / ocvalidate_name
    if ocvalidate.is_file():
        ocvalidate.chmod(0o755)
        run([str(ocvalidate), str(plist)])

    image = out / "OpenCore.img"
    partial = out / "OpenCore.img.partial"
    partial.unlink(missing_ok=True)
    run([str(args.qemu_img), "convert", "-f", "vvfat", "-O", "raw", f"fat:{efi}", str(partial)])
    with partial.open("rb") as f:
        data = f.read(512)
    if data[510:512] != b"\x55\xaa":
        raise SystemExit("vvfat did not produce an MBR")
    if data[450] not in (0x06, 0x0E, 0xEF):
        raise SystemExit(f"Unexpected vvfat partition type: {data[450]:#x}")
    if data[450] != 0xEF:
        # Mark the FAT partition as an EFI System Partition. Leaving it as a
        # FAT data partition makes macOS DiskArb try to auto-mount the
        # OpenCore disk through FSKit on boot; that mount hangs and blocks
        # diskarbitrationd, so Setup Assistant stalls forever on its own
        # first-boot disk image attach (Apple logo progress screen).
        with partial.open("r+b") as f:
            f.seek(450)
            f.write(b"\xef")
    partial.replace(image)
    print(f"OpenCore image ready: {image} ({image.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

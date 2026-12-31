#!/usr/bin/env python3
"""Build and register a Golden Gate (macOS 27 / 26B131) VM on Reims Desktop.

The builder downloads only open-source artifacts (the pinned GoldenGateKit and
the pinned upstream reims-golden-gate checkout); the user supplies the Apple
IPSW, which is never stored in this repository or in any Reims Desktop package.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO_URL = "https://github.com/tqmane/reims-golden-gate.git"
REPO_COMMIT = "5821cb106200de169bd72c8fe6247679fcfeeb55"
KIT_URL = (
    "https://github.com/tqmane/reims-golden-gate/releases/download/"
    "gg-engine-000f4824-335289fb-1/GoldenGateKit-macos.tar.gz"
)
KIT_SHA256 = "979f1be555fe85601806f0dd046b076a791982608882e0710fa876052893aa14"
IPSW_SHA256 = "233e85a09887579d47d0b195e7db72be7f204261059c6946f719acf6b300814f"


def default_assets_dir() -> Path:
    override = os.environ.get("REIMS_GOLDEN_GATE_DIR")
    if override:
        return Path(override)
    installed = Path("/usr/share/reims-desktop/golden-gate")
    if installed.is_dir():
        return installed
    return Path(__file__).resolve().parent


def _liberator_system():
    assets = default_assets_dir()
    if str(assets) not in sys.path:
        sys.path.insert(0, str(assets))
    import liberator_system

    return liberator_system


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, check=True, **kwargs)


def download_verified(url: str, dest: Path, expected_sha256: str) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256_file(dest) == expected_sha256:
        print(f"Using cached {dest}", flush=True)
        return dest
    partial = dest.with_name(dest.name + ".part")
    partial.unlink(missing_ok=True)
    print(f"Downloading {url} -> {dest}", flush=True)
    with urllib.request.urlopen(url, timeout=300) as response, partial.open("wb") as out:
        shutil.copyfileobj(response, out, 1 << 20)
    actual = sha256_file(partial)
    if actual != expected_sha256:
        partial.unlink(missing_ok=True)
        raise SystemExit(f"SHA-256 mismatch for {dest.name}: {actual} != {expected_sha256}")
    partial.replace(dest)
    return dest


def ensure_kit(kit_arg: Path | None, cache_dir: Path) -> Path:
    if kit_arg is None:
        env_kit = os.environ.get("REIMS_GOLDEN_GATE_KIT")
        if env_kit:
            kit = Path(env_kit).expanduser().resolve()
            if not kit.is_file():
                raise SystemExit(f"Kit not found: {kit}")
            return kit
    if kit_arg is not None:
        kit = kit_arg.expanduser().resolve()
        if not kit.is_file():
            raise SystemExit(f"Kit not found: {kit}")
        actual = sha256_file(kit)
        if actual != KIT_SHA256:
            raise SystemExit(f"SHA-256 mismatch for kit {kit}: {actual} != {KIT_SHA256}")
        return kit
    return download_verified(
        KIT_URL,
        cache_dir / "GoldenGateKit-macos.tar.gz",
        KIT_SHA256,
    )


def ensure_liberator_kit(kit_arg: Path | None, cache_dir: Path) -> Path:
    lib = _liberator_system()
    if kit_arg is not None:
        kit = kit_arg.expanduser().resolve()
        if not kit.is_file():
            raise SystemExit(f"Liberator kit not found: {kit}")
        actual = sha256_file(kit)
        if actual != lib.LIBERATOR_KIT_SHA256:
            raise SystemExit(
                f"SHA-256 mismatch for Liberator kit {kit}: {actual} != {lib.LIBERATOR_KIT_SHA256}"
            )
        return kit
    return download_verified(
        lib.LIBERATOR_KIT_URL,
        cache_dir / lib.LIBERATOR_KIT_NAME,
        lib.LIBERATOR_KIT_SHA256,
    )


def ensure_a2x_hook(kit_tar: Path, cache_dir: Path) -> Path:
    lib = _liberator_system()
    dest = cache_dir / "liberator-beta12"
    return lib.extract_a2x_kext(kit_tar, dest)


def ensure_repo(repo_dir: Path, assets: Path, extra_patches: tuple[str, ...] = ()) -> Path:
    patch = assets / "linux-kvm.patch"
    if not patch.is_file():
        raise SystemExit(f"Missing linux-kvm.patch in {assets}; reinstall reims-core")
    patches = [patch]
    for name in extra_patches:
        extra = assets / name
        if not extra.is_file():
            raise SystemExit(f"Missing {name} in {assets}; reinstall reims-core")
        patches.append(extra)
    repo = repo_dir.expanduser().resolve()
    if not (repo / ".git").is_dir():
        repo.parent.mkdir(parents=True, exist_ok=True)
        if repo.exists() and any(repo.iterdir()):
            raise SystemExit(f"Refusing to reuse non-git directory: {repo}")
        shutil.rmtree(repo, ignore_errors=True)
        run(["git", "clone", "--no-tags", REPO_URL, str(repo)])
    fetch = subprocess.run(
        ["git", "-C", str(repo), "fetch", "--no-tags", "origin", REPO_COMMIT],
        check=False,
    )
    if fetch.returncode != 0:
        print(f"WARN: git fetch failed; using existing checkout in {repo}", flush=True)
    run(["git", "-C", str(repo), "checkout", "--detach", "--force", REPO_COMMIT])
    run(["git", "-C", str(repo), "reset", "--hard", REPO_COMMIT])
    run(["git", "-C", str(repo), "clean", "-fd"])
    for item in patches:
        apply_check = subprocess.run(
            ["git", "-C", str(repo), "apply", "--check", str(item)],
            check=False,
        )
        if apply_check.returncode != 0:
            raise SystemExit(
                f"{item.name} does not apply to {REPO_COMMIT}; "
                f"update scripts/golden-gate/{item.name}"
            )
        run(["git", "-C", str(repo), "apply", str(item)])
    return repo


def find_first_existing(candidates: list[Path | None]) -> Path | None:
    for candidate in candidates:
        if candidate is not None and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate.resolve()
    return None


def resolve_qemu(exe_arg: Path | None, img_arg: Path | None) -> tuple[Path, Path]:
    home = Path.home()
    reims_qemu = home / ".local/share/reims-ctl/qemu/current/bin"
    env_exe = os.environ.get("REIMS_QEMU_EXE")
    env_img = os.environ.get("REIMS_QEMU_IMG")
    exe = find_first_existing([
        exe_arg,
        Path(env_exe) if env_exe else None,
        reims_qemu / "qemu-system-x86_64",
        Path("/usr/lib/reims/qemu-system-x86_64"),
        Path(shutil.which("qemu-system-x86_64")) if shutil.which("qemu-system-x86_64") else None,
    ])
    if exe is None:
        raise SystemExit(
            "qemu-system-x86_64 not found; run reims-firstboot-setup or pass --qemu-exe"
        )
    img = find_first_existing([
        img_arg,
        Path(env_img) if env_img else None,
        reims_qemu / "qemu-img",
        exe.parent / "qemu-img",
        Path("/usr/lib/reims/qemu-img"),
        Path(shutil.which("qemu-img")) if shutil.which("qemu-img") else None,
    ])
    if img is None:
        raise SystemExit("qemu-img not found; pass --qemu-img")
    return exe, img


def find_first_file(candidates: list[Path | None]) -> Path | None:
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate.resolve()
    return None


def resolve_firmware(code_arg: Path | None, vars_arg: Path | None) -> tuple[Path, Path]:
    code = find_first_file([
        code_arg,
        Path(os.environ["REIMS_OVMF_CODE"]) if os.environ.get("REIMS_OVMF_CODE") else None,
        Path("/usr/share/OVMF/OVMF_CODE_4M.fd"),
        Path("/usr/share/OVMF/OVMF_CODE.fd"),
        Path("/usr/share/edk2/ovmf/OVMF_CODE.fd"),
    ])
    variables = find_first_file([
        vars_arg,
        Path(os.environ["REIMS_OVMF_VARS"]) if os.environ.get("REIMS_OVMF_VARS") else None,
        Path("/usr/share/OVMF/OVMF_VARS_4M.fd"),
        Path("/usr/share/OVMF/OVMF_VARS.fd"),
        Path("/usr/share/edk2/ovmf/OVMF_VARS.fd"),
    ])
    if code is None or variables is None:
        raise SystemExit("OVMF firmware not found; install ovmf or pass --firmware-code/--firmware-vars")
    return code, variables


def find_reims_ctl() -> Path:
    override = os.environ.get("REIMS_CTL_BIN")
    for candidate in (override, shutil.which("reims-ctl"), "/usr/bin/reims-ctl"):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return Path(candidate)
    raise SystemExit("reims-ctl not found; install Reims Desktop first")


def vm_exists(ctl: Path, name: str) -> bool:
    res = subprocess.run([str(ctl), "list"], capture_output=True, text=True, check=False)
    for line in res.stdout.splitlines()[1:]:
        parts = line.split()
        if parts and parts[0] == name:
            return True
    return False


def register_vm(
    disk: Path,
    opencore_raw: Path,
    qemu_img: Path,
    firmware_code: Path,
    firmware_vars: Path,
    *,
    name: str,
    gpu: str,
    cpus: int,
    memory: str,
    ssh_port: int,
    start: bool,
    resolution: str = "1920x1080",
    borderless: bool = True,
) -> None:
    disk = disk.expanduser().resolve()
    opencore_raw = opencore_raw.expanduser().resolve()
    if not disk.is_file():
        raise SystemExit(f"Disk not found: {disk}")
    if not opencore_raw.is_file():
        raise SystemExit(f"OpenCore image not found: {opencore_raw}")
    ctl = find_reims_ctl()
    if vm_exists(ctl, name):
        raise SystemExit(f"reims-ctl VM '{name}' already exists; choose another --name or delete it first")

    staging = opencore_raw.parent / "reims-ctl-opencore"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    with open(opencore_raw, "rb") as f:
        magic = f.read(4)
    qcow2 = staging / "opencore.qcow2"
    if magic == b"QFI\xfb":
        shutil.copy2(opencore_raw, qcow2)
    else:
        run([str(qemu_img), "convert", "-f", "raw", "-O", "qcow2", str(opencore_raw), str(qcow2)])
    shutil.copy2(firmware_code, staging / "OVMF_CODE.fd")
    shutil.copy2(firmware_vars, staging / "OVMF_VARS.fd")

    cmd = [
        str(ctl), "create", name,
        "--disk", str(disk), "--disk-mode", "in-place",
        "--opencore", str(qcow2),
        "--cpus", str(cpus), "--memory", memory,
        "--gpu", gpu,
        "--graphics", "reims-vgpu",
        "--resolution", resolution,
        "--borderless", "true" if borderless else "false",
        "--network", "true",
        "--audio", "false",
    ]
    if ssh_port > 0:
        cmd += ["--ssh-port", str(ssh_port)]
    run(cmd)
    if start:
        env = dict(os.environ)
        run([str(ctl), "start", name], env=env)
    print(
        f"Golden Gate VM '{name}' registered in reims-ctl; it appears in Reims Desktop and "
        f"the Reims Web Console. OpenCore image: {opencore_raw}",
        flush=True,
    )


def verify_ipsw(path: Path, skip: bool) -> None:
    if skip:
        return
    print(f"Verifying IPSW SHA-256 ({path}) ...", flush=True)
    actual = sha256_file(path)
    if actual != IPSW_SHA256:
        raise SystemExit(
            f"IPSW SHA-256 mismatch: {actual} != {IPSW_SHA256}\n"
            "Pass --skip-ipsw-verify only if you intentionally use another IPSW."
        )


def cmd_build(args: argparse.Namespace) -> int:
    assets = default_assets_dir()
    for required in ("linux-kvm.patch", "prepare_opencore.py"):
        if not (assets / required).is_file():
            raise SystemExit(f"Missing {required} in {assets}; reinstall reims-core")
    translator = getattr(args, "translator", "liberator")
    if translator == "liberator":
        for required in ("liberator-kvm.patch", "liberator_system.py"):
            if not (assets / required).is_file():
                raise SystemExit(f"Missing {required} in {assets}; reinstall reims-core")
    ipsw = args.ipsw.expanduser().resolve()
    if not ipsw.is_file():
        raise SystemExit(f"IPSW not found: {ipsw}")
    verify_ipsw(ipsw, args.skip_ipsw_verify)
    cache_dir = args.cache_dir.expanduser().resolve()
    out_dir = args.out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    disk = out_dir / "golden-gate.qcow2"
    gg_oc = out_dir / "golden-gate.qcow2.gg-oc"
    opencore_dir = out_dir / "vm"
    if disk.exists() or gg_oc.exists():
        raise SystemExit(f"{disk} or {gg_oc} already exists; remove it or choose another --out-dir")
    kit = ensure_kit(args.kit, cache_dir)
    extra_patches = ("liberator-kvm.patch",) if translator == "liberator" else ()
    repo = ensure_repo(args.repo_dir or (cache_dir / "reims-golden-gate"), assets, extra_patches)
    qemu_exe, qemu_img = resolve_qemu(args.qemu_exe, args.qemu_img)
    firmware_code, firmware_vars = resolve_firmware(args.firmware_code, args.firmware_vars)

    liberator_kit = None
    a2x_hook = None
    if translator == "liberator":
        liberator_kit = ensure_liberator_kit(
            getattr(args, "liberator_kit", None), cache_dir
        )
        a2x_hook = ensure_a2x_hook(liberator_kit, cache_dir)
        lib = _liberator_system()
        print(
            f"==> Using Liberator Beta 12 (a2x) system package: {liberator_kit.name}",
            flush=True,
        )
        print(
            f"NOTE: Liberator is {lib.LIBERATOR_LICENSE} ({lib.LIBERATOR_LICENSE_URL}); "
            f"{lib.LIBERATOR_REQUIRED_NOTICE}",
            flush=True,
        )

    print("==> Building Golden Gate disk (zero-donor Recovery); this takes a while ...", flush=True)
    build_cmd = [
        sys.executable, "-u", str(repo / "tools" / "ipsw_builder.py"),
        "--ipsw", str(ipsw),
        "--out-qcow2", str(disk),
        "--out-oc-dir", str(gg_oc),
        "--kit", str(kit),
        "--qemu-exe", str(qemu_exe),
        "--qemu-img", str(qemu_img),
        "--zero-donor",
    ]
    if liberator_kit is not None:
        build_cmd += ["--liberator-kit", str(liberator_kit)]
    run(build_cmd, cwd=repo)
    if not disk.is_file() or not gg_oc.is_dir():
        raise SystemExit("Builder did not produce the expected disk and .gg-oc bundle")

    print("==> Preparing OpenCore image (EFI System Partition marked 0xEF) ...", flush=True)
    prep = [
        sys.executable, str(assets / "prepare_opencore.py"),
        "--gg-oc", str(gg_oc),
        "--out-dir", str(opencore_dir),
        "--qemu-img", str(qemu_img),
    ]
    if args.opencore_pkg:
        prep += ["--opencore-pkg", str(args.opencore_pkg.expanduser().resolve())]
    if a2x_hook is not None:
        prep += ["--a2x-hook-kext", str(a2x_hook)]
    run(prep)
    opencore = opencore_dir / "OpenCore.img"
    if not args.no_register:
        register_vm(
            disk, opencore, qemu_img, firmware_code, firmware_vars,
            name=args.name, gpu=args.gpu, cpus=args.cpus, memory=args.memory,
            ssh_port=args.ssh_port, start=args.start,
            resolution=args.resolution, borderless=(args.borderless == "true"),
        )
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    _, qemu_img = resolve_qemu(args.qemu_exe, args.qemu_img)
    firmware_code, firmware_vars = resolve_firmware(args.firmware_code, args.firmware_vars)
    register_vm(
        args.disk, args.opencore, qemu_img, firmware_code, firmware_vars,
        name=args.name, gpu=args.gpu, cpus=args.cpus, memory=args.memory,
        ssh_port=args.ssh_port, start=args.start,
        resolution=args.resolution, borderless=(args.borderless == "true"),
    )
    return 0


def add_register_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--name", default="Golden-Gate", help="reims-ctl VM name")
    parser.add_argument("--gpu", default="auto", help="reims-ctl GPU selector (auto, number, name)")
    parser.add_argument("--cpus", type=int, default=4)
    parser.add_argument("--memory", default="8G")
    parser.add_argument("--ssh-port", type=int, default=2222)
    parser.add_argument("--start", action="store_true", help="start the VM after registering")
    parser.add_argument("--resolution", default="1920x1080", help="reims-vgpu window resolution")
    parser.add_argument("--borderless", choices=("true", "false"), default="true")
    parser.add_argument("--qemu-img", type=Path)
    parser.add_argument("--firmware-code", type=Path)
    parser.add_argument("--firmware-vars", type=Path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="build a Golden Gate disk from an Apple IPSW and register it")
    b.add_argument("--ipsw", type=Path, required=True, help="Apple UniversalMac 27.2.1 26B131 IPSW")
    b.add_argument("--kit", type=Path, help="GoldenGateKit-macos.tar.gz (downloaded when omitted)")
    b.add_argument(
        "--translator",
        choices=("liberator", "hao"),
        default="liberator",
        help="Apple-silicon app runtime installed in the disk (default: Liberator Beta 12 a2x)",
    )
    b.add_argument(
        "--liberator-kit",
        type=Path,
        help="nullmoth-v3-kit-3.0.0-beta.12.tar.gz (downloaded and verified when omitted)",
    )
    b.add_argument("--out-dir", type=Path, default=Path.home() / ".local/share/reims-ctl/golden-gate")
    b.add_argument("--cache-dir", type=Path, default=Path.home() / ".cache/reims-golden-gate")
    b.add_argument("--repo-dir", type=Path, help="scratch checkout of reims-golden-gate")
    b.add_argument("--opencore-pkg", type=Path, help="extracted OpenCore release directory")
    b.add_argument("--qemu-exe", type=Path)
    b.add_argument("--skip-ipsw-verify", action="store_true")
    b.add_argument("--no-register", action="store_true", help="only build disk and OpenCore.img")
    add_register_options(b)
    b.set_defaults(func=cmd_build)

    r = sub.add_parser("register", help="register an existing Golden Gate disk/OpenCore image")
    r.add_argument("--disk", type=Path, required=True)
    r.add_argument("--opencore", type=Path, required=True, help="OpenCore.img or .qcow2")
    r.add_argument("--qemu-exe", type=Path)
    add_register_options(r)
    r.set_defaults(func=cmd_register)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

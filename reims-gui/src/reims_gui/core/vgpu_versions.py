"""Per-VM reims-vgpu version catalog and Golden Gate test harness.

Upstream ``reims-ctl`` selects one QEMU binary per process (``REIMS_CTL_QEMU``)
and retired per-VM QEMU settings from ``vm.toml``. Reims Desktop keeps its own
sidecar pin per VM and installs complete, self-contained version stacks under
``~/.local/share/reims-desktop/vgpu-versions/<id>`` (or a local directory
registered in place). A stack carries the matching ``reims-ctl``, ``reims-util``,
QEMU binaries and optionally a Golden Gate kit, so guest kexts/ROM match the
engine being tested.

The module is Qt-free so both the GUI and the web service can share it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

SIDECAR_NAME = ".reims-desktop-vgpu.json"
MANIFEST_NAME = "manifest.json"
SYSTEM_VERSION_ID = "system"
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_FATAL_RE = re.compile(
    r"(panic|segmentation fault|core dumped|device lost|fatal|failed to (?:create|open|initialize)|"
    r"vulkan.*(?:error|fail)|no such device)",
    re.IGNORECASE,
)
_GG_BOOT_MARKERS = (
    "windowserver",
    "loginwindow",
    "reims-vgpu: window shown",
    "reims-graphics",
    "vulkan",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _xdg(var: str, fallback: Sequence[str]) -> Path:
    raw = os.environ.get(var)
    if raw and os.path.isabs(raw):
        return Path(raw)
    return Path.home().joinpath(*fallback)


def data_dir() -> Path:
    override = os.environ.get("REIMS_DESKTOP_DATA_DIR")
    if override:
        return Path(override).expanduser()
    return _xdg("XDG_DATA_HOME", (".local", "share")) / "reims-desktop"


def config_dir() -> Path:
    override = os.environ.get("REIMS_DESKTOP_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return _xdg("XDG_CONFIG_HOME", (".config",)) / "reims-desktop"


def versions_dir() -> Path:
    override = os.environ.get("REIMS_DESKTOP_VGPU_DIR")
    if override:
        return Path(override).expanduser()
    return data_dir() / "vgpu-versions"


def config_file() -> Path:
    return config_dir() / "vgpu-versions.json"


def tests_dir() -> Path:
    return data_dir() / "vgpu-tests"


def vms_root() -> Path:
    override = os.environ.get("REIMS_DESKTOP_VMS_DIR")
    if override:
        return Path(override).expanduser()
    return _xdg("XDG_DATA_HOME", (".local", "share")) / "reims-ctl" / "vms"


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _valid_id(version_id: str) -> str:
    value = str(version_id or "").strip()
    if not _ID_RE.match(value):
        raise ValueError(
            "Version id must start with a letter or digit and contain only "
            "letters, digits, '.', '_', '+' or '-'"
        )
    return value


def _resolve_path(base: Path, value: Optional[str]) -> Optional[Path]:
    if not value:
        return None
    p = Path(value)
    return p if p.is_absolute() else (base / p)


def _first_file(candidates: Iterable[Optional[Path]]) -> Optional[Path]:
    for candidate in candidates:
        if candidate and candidate.is_file():
            return candidate.resolve()
    return None


def _first_dir(candidates: Iterable[Optional[Path]]) -> Optional[Path]:
    for candidate in candidates:
        if candidate and candidate.is_dir():
            return candidate.resolve()
    return None


def discover_stack(root: Path) -> Dict[str, Optional[str]]:
    """Locate reims-ctl/reims-util/QEMU/kit files inside an extracted stack."""
    root = Path(root).expanduser().resolve()
    qemu_dirs: List[Path] = []
    # Upstream release archives ship qemu-<version>/bin beside bin/reims-ctl.
    for entry in sorted(root.iterdir()) if root.is_dir() else []:
        if entry.is_dir() and entry.name.startswith("qemu"):
            qemu_dirs.append(entry / "bin")
            qemu_dirs.append(entry)
    qemu_dirs += [
        root / "qemu" / "current" / "bin",
        root / "qemu" / "bin",
        root / "bin",
        root,
        root / "build" / "qemu",
    ]
    ctl_candidates = [
        root / "bin" / "reims-ctl",
        root / "reims-ctl",
        root / "target" / "release" / "reims-ctl",
    ]
    util_candidates = [
        root / "bin" / "reims-util",
        root / "reims-util",
        root / "target" / "release" / "reims-util",
    ]
    qemu_candidates: List[Path] = []
    qemu_img_candidates: List[Path] = []
    for directory in qemu_dirs:
        qemu_candidates += [
            directory / "qemu-system-x86_64",
            directory / "qemu-system-aarch64",
        ]
        qemu_img_candidates.append(directory / "qemu-img")
    kit_candidates = [
        root / "GoldenGateKit-macos.tar.gz",
        root / "golden-gate" / "GoldenGateKit-macos.tar.gz",
        root / "gg" / "GoldenGateKit-macos.tar.gz",
    ]
    ctl = _first_file(ctl_candidates)
    util = _first_file(util_candidates)
    qemu = _first_file(qemu_candidates)
    qemu_img = _first_file(qemu_img_candidates)
    kit = _first_file(kit_candidates)
    return {
        "reims_ctl": str(ctl) if ctl else None,
        "reims_util": str(util) if util else None,
        "qemu_system_x86_64": str(qemu) if qemu else None,
        "qemu_img": str(qemu_img) if qemu_img else None,
        "golden_gate_kit": str(kit) if kit else None,
    }


def _normalize_manifest(version_id: str, raw: Dict[str, Any], base: Path) -> Dict[str, Any]:
    """Fill defaults and resolve paths for API/UI consumers."""
    entry = dict(raw)
    entry["id"] = version_id
    entry.setdefault("label", version_id)
    entry.setdefault("created_at", "")
    entry.setdefault("source", "")
    for key in (
        "reims_ctl",
        "reims_util",
        "qemu_system_x86_64",
        "qemu_img",
        "golden_gate_kit",
    ):
        path = _resolve_path(base, raw.get(key))
        entry[key] = str(path) if path else None
        entry[f"has_{key}"] = bool(path and path.exists())
    return entry


def get_version(version_id: str) -> Optional[Dict[str, Any]]:
    version_id = str(version_id or "").strip()
    if version_id == SYSTEM_VERSION_ID:
        ctl = _first_file([
            Path("/usr/bin/reims-ctl"),
            Path(shutil.which("reims-ctl")) if shutil.which("reims-ctl") else None,
        ])
        qemu = _first_file([
            Path.home() / ".local" / "share" / "reims-ctl" / "qemu" / "current" / "bin" / "qemu-system-x86_64",
            Path("/usr/lib/reims/qemu-system-x86_64"),
        ])
        qemu_img = _first_file([
            Path.home() / ".local" / "share" / "reims-ctl" / "qemu" / "current" / "bin" / "qemu-img",
            Path("/usr/lib/reims/qemu-img"),
        ])
        return {
            "id": SYSTEM_VERSION_ID,
            "label": "System installed",
            "source": "system",
            "created_at": "",
            "reims_ctl": str(ctl) if ctl else None,
            "reims_util": None,
            "qemu_system_x86_64": str(qemu) if qemu else None,
            "qemu_img": str(qemu_img) if qemu_img else None,
            "golden_gate_kit": None,
            "has_reims_ctl": bool(ctl),
            "has_reims_util": False,
            "has_qemu_system_x86_64": bool(qemu),
            "has_qemu_img": bool(qemu_img),
            "has_golden_gate_kit": False,
        }
    if not _ID_RE.match(version_id):
        return None
    version_dir = versions_dir() / version_id
    manifest = version_dir / MANIFEST_NAME
    if not manifest.is_file():
        return None
    raw = _read_json(manifest)
    if not raw:
        return None
    return _normalize_manifest(version_id, raw, version_dir)


def list_versions() -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    system = get_version(SYSTEM_VERSION_ID)
    if system:
        result.append(system)
    root = versions_dir()
    if root.is_dir():
        for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if child.is_dir() and (child / MANIFEST_NAME).is_file():
                entry = get_version(child.name)
                if entry:
                    result.append(entry)
    return result


def register_stack(
    version_id: str,
    stack_path: Path,
    *,
    label: str = "",
    repo: str = "",
    commit: str = "",
    qemu_repo: str = "",
    qemu_commit: str = "",
    golden_gate_kit: Optional[Path] = None,
    copy: bool = False,
) -> Dict[str, Any]:
    """Register an existing stack directory (or copy it into the catalog)."""
    version_id = _valid_id(version_id)
    if version_id == SYSTEM_VERSION_ID:
        raise ValueError("'system' is reserved for the installed stack")
    source = Path(stack_path).expanduser().resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Stack directory not found: {source}")
    discovered = discover_stack(source)
    if not discovered["reims_ctl"] and not discovered["qemu_system_x86_64"]:
        raise ValueError(
            f"No reims-ctl or QEMU binary found in {source}; pass a release archive "
            "or a stack directory containing bin/reims-ctl and qemu-system-x86_64"
        )
    target = versions_dir() / version_id
    if target.exists():
        raise FileExistsError(f"Version '{version_id}' already exists")
    if copy:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target, symlinks=True)
        base = target
        discovered = discover_stack(target)
    else:
        target.mkdir(parents=True, exist_ok=True)
        base = source
    if golden_gate_kit:
        kit = Path(golden_gate_kit).expanduser().resolve()
        if not kit.is_file():
            raise FileNotFoundError(f"Golden Gate kit not found: {kit}")
        if copy:
            dest_kit = target / "GoldenGateKit-macos.tar.gz"
            shutil.copy2(kit, dest_kit)
            discovered["golden_gate_kit"] = str(dest_kit)
        else:
            discovered["golden_gate_kit"] = str(kit)
    manifest = {
        "id": version_id,
        "label": label.strip() or version_id,
        "created_at": _now_iso(),
        "source": "copy" if copy else "path",
        "source_path": str(base),
        "repo": repo.strip(),
        "commit": commit.strip(),
        "qemu_repo": qemu_repo.strip(),
        "qemu_commit": qemu_commit.strip(),
        **discovered,
    }
    _atomic_write_json(target / MANIFEST_NAME, manifest)
    return get_version(version_id) or manifest


def _safe_extract_tar(archive: Path, dest: Path) -> None:
    dest_resolved = dest.resolve()
    with tarfile.open(archive, "r:*") as tf:
        for member in tf.getmembers():
            target = (dest / member.name).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep) and target != dest_resolved:
                raise ValueError(f"Unsafe path in archive: {member.name}")
            if member.issym() or member.islnk():
                link = (target.parent / member.linkname).resolve()
                if not str(link).startswith(str(dest_resolved)):
                    raise ValueError(f"Unsafe link in archive: {member.name}")
        try:
            tf.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12 has no filter argument
            tf.extractall(dest)


def _safe_extract_zip(archive: Path, dest: Path) -> None:
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(archive) as zf:
        for name in zf.namelist():
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep) and target != dest_resolved:
                raise ValueError(f"Unsafe path in archive: {name}")
        zf.extractall(dest)


def install_archive(
    version_id: str,
    archive: Path | str,
    *,
    sha256: Optional[str] = None,
    label: str = "",
    repo: str = "",
    commit: str = "",
    qemu_repo: str = "",
    qemu_commit: str = "",
    golden_gate_kit: Optional[Path] = None,
) -> Dict[str, Any]:
    """Install a release archive (local file or URL) as a catalog version."""
    version_id = _valid_id(version_id)
    if version_id == SYSTEM_VERSION_ID:
        raise ValueError("'system' is reserved for the installed stack")
    target = versions_dir() / version_id
    if target.exists():
        raise FileExistsError(f"Version '{version_id}' already exists")
    source = str(archive)
    with tempfile.TemporaryDirectory(prefix="reims-vgpu-dl-") as tmp:
        tmp_path = Path(tmp)
        if re.match(r"^https?://", source):
            download = tmp_path / (Path(source.split("?")[0]).name or "archive.tar.gz")
            logger.info("Downloading %s", source)
            with urllib.request.urlopen(source, timeout=300) as response, download.open("wb") as out:
                shutil.copyfileobj(response, out, 1 << 20)
            archive_path = download
        else:
            archive_path = Path(source).expanduser().resolve()
        if not archive_path.is_file():
            raise FileNotFoundError(f"Archive not found: {archive_path}")
        if sha256:
            digest = hashlib.sha256()
            with archive_path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
            actual = digest.hexdigest()
            if actual.lower() != sha256.strip().lower():
                raise ValueError(f"SHA-256 mismatch: {actual} != {sha256}")
        extract = tmp_path / "extract"
        extract.mkdir()
        if archive_path.suffix == ".zip":
            _safe_extract_zip(archive_path, extract)
        elif tuple(archive_path.suffixes[-2:]) in ((".tar", ".gz"), (".tar", ".xz"), (".tar", ".bz2")) or archive_path.suffix in (".tgz", ".tbz2", ".txz"):
            _safe_extract_tar(archive_path, extract)
        else:
            raise ValueError(f"Unsupported archive format: {archive_path.name}")
        # Release archives usually have one top-level directory.
        entries = [p for p in extract.iterdir()]
        root = entries[0] if len(entries) == 1 and entries[0].is_dir() else extract
        discovered = discover_stack(root)
        if not discovered["reims_ctl"] and not discovered["qemu_system_x86_64"]:
            raise ValueError("Archive contains no reims-ctl or QEMU binary")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(root), str(target))
        discovered = discover_stack(target)
        if golden_gate_kit:
            kit = Path(golden_gate_kit).expanduser().resolve()
            if not kit.is_file():
                raise FileNotFoundError(f"Golden Gate kit not found: {kit}")
            dest_kit = target / "GoldenGateKit-macos.tar.gz"
            shutil.copy2(kit, dest_kit)
            discovered = discover_stack(target)
            discovered["golden_gate_kit"] = str(dest_kit)
        manifest = {
            "id": version_id,
            "label": label.strip() or version_id,
            "created_at": _now_iso(),
            "source": "archive",
            "source_path": source,
            "sha256": sha256 or "",
            "repo": repo.strip(),
            "commit": commit.strip(),
            "qemu_repo": qemu_repo.strip(),
            "qemu_commit": qemu_commit.strip(),
            **discovered,
        }
        _atomic_write_json(target / MANIFEST_NAME, manifest)
    return get_version(version_id) or manifest


def remove_version(version_id: str) -> bool:
    version_id = _valid_id(version_id)
    if version_id == SYSTEM_VERSION_ID:
        raise ValueError("The system version cannot be removed")
    target = versions_dir() / version_id
    if not target.exists():
        return False
    shutil.rmtree(target)
    return True


def _vm_dir_for(name: str, vm_dir: Optional[Path] = None) -> Path:
    if vm_dir:
        return Path(vm_dir).expanduser()
    return vms_root() / str(name)


def read_vm_version(name: str, vm_dir: Optional[Path] = None) -> Optional[str]:
    directory = _vm_dir_for(name, vm_dir)
    sidecar = directory / SIDECAR_NAME
    data = _read_json(sidecar)
    value = str(data.get("version") or "").strip()
    return value or None


def pin_vm(name: str, version_id: Optional[str], vm_dir: Optional[Path] = None) -> Optional[str]:
    """Pin a VM to a catalog version; None/''/'system' clears the pin."""
    directory = _vm_dir_for(name, vm_dir)
    value = str(version_id or "").strip()
    if value in ("", SYSTEM_VERSION_ID):
        sidecar = directory / SIDECAR_NAME
        try:
            sidecar.unlink()
        except FileNotFoundError:
            pass
        return None
    if get_version(value) is None:
        raise ValueError(f"Unknown reims-vgpu version: {value}")
    directory.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(directory / SIDECAR_NAME, {"version": value, "updated_at": _now_iso()})
    return value


def load_config() -> Dict[str, Any]:
    return _read_json(config_file())


def get_golden_gate_default() -> Optional[str]:
    value = str(load_config().get("golden_gate_default") or "").strip()
    return value or None


def set_golden_gate_default(version_id: Optional[str]) -> Optional[str]:
    value = str(version_id or "").strip()
    config = load_config()
    if not value or value == SYSTEM_VERSION_ID:
        config.pop("golden_gate_default", None)
        _atomic_write_json(config_file(), config)
        return None
    if get_version(value) is None:
        raise ValueError(f"Unknown reims-vgpu version: {value}")
    config["golden_gate_default"] = value
    _atomic_write_json(config_file(), config)
    return value


def resolve_vm_version(
    name: str, vm_dir: Optional[Path] = None, *, include_golden_gate_default: bool = False
) -> Optional[str]:
    """Pin for the VM; optionally the Golden Gate default; else None (system).

    The Golden Gate default only applies to newly created Golden Gate VMs, not
    to every VM on the host, so normal launches leave it out.
    """
    pinned = read_vm_version(name, vm_dir)
    if pinned:
        return pinned
    if include_golden_gate_default:
        return get_golden_gate_default()
    return None


def vm_launch_context(
    name: str,
    *,
    vm_dir: Optional[Path] = None,
    base_binary: Optional[str] = None,
    base_env: Optional[Dict[str, str]] = None,
) -> Tuple[str, Dict[str, str], Optional[str]]:
    """Return (reims-ctl binary, env, version_id) for a VM start/command."""
    env = dict(base_env if base_env is not None else os.environ)
    version_id = resolve_vm_version(name, vm_dir)
    binary = base_binary or shutil.which("reims-ctl") or "/usr/bin/reims-ctl"
    if not version_id:
        return binary, env, None
    version = get_version(version_id)
    if not version:
        raise RuntimeError(f"Pinned reims-vgpu version '{version_id}' is not installed")
    ctl = version.get("reims_ctl")
    if ctl and Path(ctl).is_file():
        binary = ctl
    qemu = version.get("qemu_system_x86_64")
    if qemu and Path(qemu).is_file():
        env["REIMS_CTL_QEMU"] = qemu
    qemu_img = version.get("qemu_img")
    if qemu_img and Path(qemu_img).is_file():
        env["REIMS_QEMU_IMG"] = qemu_img
    kit = version.get("golden_gate_kit")
    if kit and Path(kit).is_file():
        env["REIMS_GOLDEN_GATE_KIT"] = kit
    return binary, env, version_id


def _tail(path: Path, lines: int = 80) -> List[str]:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return content[-lines:]


def _vm_running(vm_dir: Path) -> bool:
    pid_file = vm_dir / "qemu.pid"
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _classify_result(
    stdout: str,
    stderr: str,
    log_tail: Sequence[str],
    running: bool,
    start_rc: int,
) -> Tuple[bool, str]:
    combined = "\n".join([stdout, stderr, *log_tail])
    fatal = _FATAL_RE.search(combined)
    if start_rc != 0:
        detail = (stderr or stdout or "").strip().splitlines()
        return False, detail[-1] if detail else f"start exited with code {start_rc}"
    if not running:
        return False, "QEMU exited during the boot observation window"
    if fatal:
        return False, f"log reported: {fatal.group(0)}"
    if any(marker in combined.lower() for marker in _GG_BOOT_MARKERS):
        return True, "started; guest graphics/boot markers seen in log"
    return True, "started; no boot marker yet (inspect logs)"


def test_golden_gate(
    vm_name: str,
    version_ids: Sequence[str],
    *,
    boot_wait: float = 25.0,
    start_timeout: float = 90.0,
    stop_timeout: float = 60.0,
    headless: bool = True,
    pin_best: bool = False,
    default_binary: Optional[str] = None,
    vm_dir: Optional[Path] = None,
    report_dir: Optional[Path] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> Dict[str, Any]:
    """Boot a Golden Gate VM with each candidate version and compare results.

    The VM must be shut down. Each candidate is started headless with its own
    matching ``reims-ctl``/QEMU (and Golden Gate kit when present), observed
    for ``boot_wait`` seconds, then force-stopped. Results are written as JSON
    under ``tests_dir()`` and returned; ``pin_best`` pins the first healthy
    candidate to the VM.
    """
    vm_dir_path = _vm_dir_for(vm_name, vm_dir)
    if not vm_dir_path.is_dir():
        raise FileNotFoundError(f"VM directory not found: {vm_dir_path}")
    if _vm_running(vm_dir_path):
        raise RuntimeError(f"VM '{vm_name}' is running; stop it before testing versions")
    candidates = [str(v).strip() for v in version_ids if str(v).strip()]
    if not candidates:
        raise ValueError("No versions selected for testing")
    for candidate in candidates:
        if get_version(candidate) is None:
            raise ValueError(f"Unknown reims-vgpu version: {candidate}")

    results: List[Dict[str, Any]] = []
    for version_id in candidates:
        version = get_version(version_id) or {}
        binary = version.get("reims_ctl") or default_binary or shutil.which("reims-ctl") or "/usr/bin/reims-ctl"
        env = dict(os.environ)
        env["REIMS_VGPU_WINDOW"] = "0"
        env["DISPLAY"] = env.get("DISPLAY") or ":0"
        qemu = version.get("qemu_system_x86_64")
        if version_id != SYSTEM_VERSION_ID and qemu and Path(qemu).is_file():
            env["REIMS_CTL_QEMU"] = qemu
        qemu_img = version.get("qemu_img")
        if version_id != SYSTEM_VERSION_ID and qemu_img and Path(qemu_img).is_file():
            env["REIMS_QEMU_IMG"] = qemu_img
        kit = version.get("golden_gate_kit")
        if kit and Path(kit).is_file():
            env["REIMS_GOLDEN_GATE_KIT"] = kit

        started_at = clock_fn()
        started = False
        start_rc = 1
        stdout = ""
        stderr = ""
        error = ""
        try:
            from reims_gui.core import version_caps

            caps = version_caps.probe_capabilities(str(binary), version_id, env=env)
            cmd = [str(binary), "start", vm_name]
            if headless and (caps.get("supports") or {}).get("start_headless", True):
                cmd.append("--headless")
            proc = runner(
                cmd,
                env=env,
                capture_output=True,
                text=True,
                timeout=start_timeout,
                check=False,
            )
            start_rc = int(getattr(proc, "returncode", 1))
            stdout = getattr(proc, "stdout", "") or ""
            stderr = getattr(proc, "stderr", "") or ""
            started = start_rc == 0
        except subprocess.TimeoutExpired:
            error = f"start timed out after {start_timeout:g}s"
            start_rc = 124
        except Exception as exc:  # pragma: no cover - defensive
            error = str(exc)
            start_rc = 1

        running = False
        if started:
            if boot_wait > 0:
                sleep_fn(boot_wait)
            running = _vm_running(vm_dir_path)
        log_path = vm_dir_path / "logs" / "qemu.log"
        log_tail = _tail(log_path)
        ok, detail = _classify_result(stdout, stderr, log_tail, running, start_rc)
        if error:
            ok, detail = False, error

        # Always attempt to stop the VM if it might still be running.
        if started or _vm_running(vm_dir_path):
            try:
                runner(
                    [str(binary), "stop", vm_name, "--force"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=stop_timeout,
                    check=False,
                )
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Failed to stop %s after test: %s", vm_name, exc)

        duration = round(max(0.0, clock_fn() - started_at), 2)
        results.append(
            {
                "version": version_id,
                "label": version.get("label", version_id),
                "ok": bool(ok),
                "detail": detail,
                "started": bool(started),
                "running": bool(running),
                "start_rc": start_rc,
                "duration_sec": duration,
                "stdout": stdout[-4000:],
                "stderr": stderr[-4000:],
                "log_tail": log_tail,
                "binary": str(binary),
                "qemu": qemu,
            }
        )

    winner = next((r["version"] for r in results if r["ok"]), None)
    if pin_best and winner:
        pin_vm(vm_name, winner, vm_dir=vm_dir_path)

    report = {
        "vm": vm_name,
        "started_at": _now_iso(),
        "boot_wait_sec": boot_wait,
        "headless": headless,
        "results": results,
        "winner": winner,
        "pinned": winner if (pin_best and winner) else None,
    }
    directory = report_dir or tests_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    report_path = directory / f"{vm_name}-{stamp}.json"
    _atomic_write_json(report_path, report)
    report["report_path"] = str(report_path)
    return report

"""VM snapshot (QCOW2 / QMP) and external backup management.

Shared by the Qt Control Center and the Reims Web service (Qt-free).


Supports:
- QCOW2 internal snapshots via `qemu-img snapshot` when the VM is stopped.
- Live VM snapshots via QEMU Machine Protocol (`savevm` / `loadvm` / `delvm`)
  over `<vm_dir>/qmp.sock` when the VM is running.
- Full external backups (QCOW2 copy/convert + VM config files) stored under
  `~/.local/share/reims-ctl/backups/<vm_name>/<backup_id>/`.
- Deterministic in-memory mock mode when `mock=True` so tests and dev servers
  run cleanly without KVM or QEMU installed.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from reims_gui.core.models import VmInfo, VmStatus

logger = logging.getLogger(__name__)

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_identifier(value: str, label: str = "name") -> str:
    cleaned = value.strip()
    if not cleaned or not _SAFE_NAME_RE.fullmatch(cleaned) or ".." in cleaned:
        raise ValueError(f"invalid_{label}")
    return cleaned


def _default_vms_root() -> Path:
    return Path.home() / ".local" / "share" / "reims-ctl" / "vms"


def _default_backups_root() -> Path:
    return Path.home() / ".local" / "share" / "reims-ctl" / "backups"


def _find_qemu_img() -> str:
    binary = shutil.which("qemu-img")
    if binary:
        return binary
    if Path("/usr/bin/qemu-img").is_file():
        return "/usr/bin/qemu-img"
    raise RuntimeError("qemu_img_not_found")


def _qmp_hmp_command(sock_path: Path, command: str, timeout: float = 60.0) -> str:
    """Execute a QEMU HMP command (e.g. savevm/loadvm/delvm) over QMP unix socket."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(str(sock_path))
        reader = sock.makefile("r", encoding="utf-8", errors="replace")

        greeting = reader.readline()
        if not greeting:
            raise RuntimeError("qmp_empty_greeting")

        sock.sendall(b'{"execute": "qmp_capabilities"}\n')
        cap_line = reader.readline()
        cap_resp = json.loads(cap_line) if cap_line else {}
        if "error" in cap_resp:
            raise RuntimeError(f"qmp_capabilities_failed: {cap_resp['error']}")

        payload = json.dumps(
            {"execute": "human-monitor-command", "arguments": {"command-line": command}}
        ).encode("utf-8") + b"\n"
        sock.sendall(payload)

        # Skip any asynchronous QMP events until we get the command response.
        while True:
            line = reader.readline()
            if not line:
                raise RuntimeError("qmp_connection_closed")
            msg = json.loads(line)
            if "event" in msg:
                continue
            if "error" in msg:
                desc = msg["error"].get("desc") or str(msg["error"])
                raise RuntimeError(f"qmp_error: {desc}")
            output = str(msg.get("return", "") or "").strip()
            if output and any(
                marker in output.lower()
                for marker in ("error:", "failed", "could not", "does not support", "not found")
            ):
                raise RuntimeError(output)
            return output


def _parse_qemu_img_snapshots(disk_path: Path) -> List[Dict[str, Any]]:
    """Return snapshots embedded in a QCOW2 disk via `qemu-img info --output=json`."""
    qemu_img = _find_qemu_img()
    res = subprocess.run(
        [qemu_img, "info", "--output=json", str(disk_path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "qemu-img info failed").strip()
        raise RuntimeError(err)
    data = json.loads(res.stdout or "{}")
    snaps = data.get("snapshots") or []
    result: List[Dict[str, Any]] = []
    for entry in snaps:
        name = str(entry.get("name") or entry.get("id") or "")
        if not name:
            continue
        date_sec = entry.get("date-sec")
        created_at = (
            datetime.fromtimestamp(int(date_sec), tz=timezone.utc).isoformat()
            if isinstance(date_sec, (int, float)) and date_sec > 0
            else _utc_now_iso()
        )
        vm_state_bytes = int(entry.get("vm-state-size") or 0)
        result.append(
            {
                "id": name,
                "name": name,
                "created_at": created_at,
                "size_bytes": vm_state_bytes,
                "size_gb": round(vm_state_bytes / (1024**3), 3),
            }
        )
    return result


class SnapshotManager:
    """Manages VM snapshots and external backups (real QEMU or mock mode)."""

    def __init__(
        self,
        mock: bool = False,
        vms_root: Optional[Path] = None,
        backups_root: Optional[Path] = None,
    ) -> None:
        self.mock = mock
        self._vms_root = vms_root
        self._backups_root = backups_root
        self._lock = threading.Lock()
        self._mock_snapshots: List[Dict[str, Any]] = []
        self._mock_backups: List[Dict[str, Any]] = []

    def _vms_dir(self) -> Path:
        return self._vms_root or _default_vms_root()

    def _backups_dir(self) -> Path:
        return self._backups_root or _default_backups_root()

    def _resolve_vm_paths(self, vm_name: str, vm: Optional[VmInfo]) -> tuple[Path, Path]:
        safe_vm = _validate_identifier(vm_name, "vm_name")
        vm_dir = self._vms_dir() / safe_vm
        disk_path = Path(vm.disk_path) if (vm and vm.disk_path) else (vm_dir / "disk.qcow2")
        return vm_dir, disk_path

    @staticmethod
    def _read_meta(meta_path: Path) -> Dict[str, Dict[str, Any]]:
        if not meta_path.is_file():
            return {}
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _write_meta(meta_path: Path, data: Dict[str, Dict[str, Any]]) -> None:
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------ Snapshots
    def list_snapshots(
        self,
        vms: List[VmInfo],
        vm_name: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if self.mock:
            with self._lock:
                items = list(self._mock_snapshots)
            if vm_name:
                items = [s for s in items if s["vm_name"] == vm_name]
            return items

        target_vms = [v for v in vms if (vm_name is None or v.name == vm_name)]
        results: List[Dict[str, Any]] = []
        for vm in target_vms:
            vm_dir, disk_path = self._resolve_vm_paths(vm.name, vm)
            if not disk_path.is_file():
                continue
            meta = self._read_meta(vm_dir / "snapshots.json")
            try:
                disk_snaps = _parse_qemu_img_snapshots(disk_path)
            except Exception as e:
                logger.warning("Failed to list snapshots for %s: %s", vm.name, e)
                continue
            for snap in disk_snaps:
                info = meta.get(snap["name"], {})
                results.append(
                    {
                        "id": snap["id"],
                        "vm_name": vm.name,
                        "name": snap["name"],
                        "description": str(info.get("description") or "Snapshot QCOW2"),
                        "created_at": str(info.get("created_at") or snap["created_at"]),
                        "size_bytes": snap["size_bytes"],
                        "size_gb": snap["size_gb"],
                        "method": str(info.get("method") or "qemu-img"),
                        "mocked": False,
                    }
                )
        results.sort(key=lambda s: s["created_at"], reverse=True)
        return results

    def create_snapshot(
        self,
        vm_name: str,
        snap_name: str,
        description: str,
        vm: Optional[VmInfo],
    ) -> Dict[str, Any]:
        safe_vm = _validate_identifier(vm_name, "vm_name")
        safe_snap = _validate_identifier(snap_name, "snapshot_name")
        desc = (description or "Snapshot manual").strip()

        if self.mock:
            if vm is None:
                raise FileNotFoundError("vm_not_found")
            record = {
                "id": safe_snap,
                "vm_name": safe_vm,
                "name": safe_snap,
                "description": desc,
                "created_at": _utc_now_iso(),
                "size_bytes": 512 * 1024 * 1024,
                "size_gb": 0.5,
                "method": "mock",
                "mocked": True,
            }
            with self._lock:
                self._mock_snapshots = [
                    s
                    for s in self._mock_snapshots
                    if not (s["vm_name"] == safe_vm and s["id"] == safe_snap)
                ]
                self._mock_snapshots.insert(0, record)
            return record

        if vm is None:
            raise FileNotFoundError("vm_not_found")
        vm_dir, disk_path = self._resolve_vm_paths(safe_vm, vm)
        if not disk_path.is_file():
            raise FileNotFoundError("vm_disk_not_found")

        qmp_sock = vm_dir / "qmp.sock"
        is_running = vm.status == VmStatus.RUNNING
        if is_running:
            if not qmp_sock.exists():
                raise RuntimeError("vm_running_without_qmp")
            _qmp_hmp_command(qmp_sock, f"savevm {safe_snap}")
            method = "qmp"
        else:
            qemu_img = _find_qemu_img()
            res = subprocess.run(
                [qemu_img, "snapshot", "-c", safe_snap, str(disk_path)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode != 0:
                raise RuntimeError((res.stderr or res.stdout or "qemu-img snapshot failed").strip())
            method = "qemu-img"

        meta_path = vm_dir / "snapshots.json"
        meta = self._read_meta(meta_path)
        created_at = _utc_now_iso()
        meta[safe_snap] = {
            "description": desc,
            "created_at": created_at,
            "method": method,
        }
        self._write_meta(meta_path, meta)

        return {
            "id": safe_snap,
            "vm_name": safe_vm,
            "name": safe_snap,
            "description": desc,
            "created_at": created_at,
            "size_bytes": 0,
            "size_gb": 0.0,
            "method": method,
            "mocked": False,
        }

    def restore_snapshot(
        self,
        vm_name: str,
        snap_id: str,
        vm: Optional[VmInfo],
    ) -> Dict[str, Any]:
        safe_vm = _validate_identifier(vm_name, "vm_name")
        safe_snap = _validate_identifier(snap_id, "snapshot_name")

        if self.mock:
            with self._lock:
                found = next(
                    (
                        s
                        for s in self._mock_snapshots
                        if s["vm_name"] == safe_vm and s["id"] == safe_snap
                    ),
                    None,
                )
            if found is None:
                raise FileNotFoundError("snapshot_not_found")
            return {"ok": True, "vm_name": safe_vm, "snapshot": safe_snap, "method": "mock"}

        if vm is None:
            raise FileNotFoundError("vm_not_found")
        vm_dir, disk_path = self._resolve_vm_paths(safe_vm, vm)
        if not disk_path.is_file():
            raise FileNotFoundError("vm_disk_not_found")

        qmp_sock = vm_dir / "qmp.sock"
        if vm.status == VmStatus.RUNNING:
            if not qmp_sock.exists():
                raise RuntimeError("vm_running_without_qmp")
            _qmp_hmp_command(qmp_sock, f"loadvm {safe_snap}")
            method = "qmp"
        else:
            qemu_img = _find_qemu_img()
            res = subprocess.run(
                [qemu_img, "snapshot", "-a", safe_snap, str(disk_path)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode != 0:
                raise RuntimeError((res.stderr or res.stdout or "qemu-img restore failed").strip())
            method = "qemu-img"

        return {"ok": True, "vm_name": safe_vm, "snapshot": safe_snap, "method": method}

    def delete_snapshot(
        self,
        vm_name: str,
        snap_id: str,
        vm: Optional[VmInfo],
    ) -> None:
        safe_vm = _validate_identifier(vm_name, "vm_name")
        safe_snap = _validate_identifier(snap_id, "snapshot_name")

        if self.mock:
            with self._lock:
                before = len(self._mock_snapshots)
                self._mock_snapshots = [
                    s
                    for s in self._mock_snapshots
                    if not (s["vm_name"] == safe_vm and s["id"] == safe_snap)
                ]
                if len(self._mock_snapshots) == before:
                    raise FileNotFoundError("snapshot_not_found")
            return

        if vm is None:
            raise FileNotFoundError("vm_not_found")
        vm_dir, disk_path = self._resolve_vm_paths(safe_vm, vm)
        if not disk_path.is_file():
            raise FileNotFoundError("vm_disk_not_found")

        qmp_sock = vm_dir / "qmp.sock"
        if vm.status == VmStatus.RUNNING:
            if not qmp_sock.exists():
                raise RuntimeError("vm_running_without_qmp")
            _qmp_hmp_command(qmp_sock, f"delvm {safe_snap}")
        else:
            qemu_img = _find_qemu_img()
            res = subprocess.run(
                [qemu_img, "snapshot", "-d", safe_snap, str(disk_path)],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode != 0:
                raise RuntimeError((res.stderr or res.stdout or "qemu-img delete failed").strip())

        meta_path = vm_dir / "snapshots.json"
        meta = self._read_meta(meta_path)
        if safe_snap in meta:
            del meta[safe_snap]
            self._write_meta(meta_path, meta)

    # ------------------------------------------------------------------ Backups
    def list_backups(self, vm_name: Optional[str] = None) -> List[Dict[str, Any]]:
        if self.mock:
            with self._lock:
                items = list(self._mock_backups)
            if vm_name:
                items = [b for b in items if b["vm_name"] == vm_name]
            return items

        root = self._backups_dir()
        if not root.is_dir():
            return []

        results: List[Dict[str, Any]] = []
        vm_dirs = [root / _validate_identifier(vm_name, "vm_name")] if vm_name else list(root.iterdir())
        for vm_backup_dir in vm_dirs:
            if not vm_backup_dir.is_dir():
                continue
            for entry in vm_backup_dir.iterdir():
                if not entry.is_dir():
                    continue
                meta_file = entry / "backup.json"
                if not meta_file.is_file():
                    continue
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    disk_file = entry / "disk.qcow2"
                    size_bytes = disk_file.stat().st_size if disk_file.is_file() else 0
                    meta["size_bytes"] = size_bytes
                    meta["size_gb"] = round(size_bytes / (1024**3), 3)
                    meta["path"] = str(entry)
                    meta["mocked"] = False
                    results.append(meta)
                except Exception:
                    continue
        results.sort(key=lambda b: b.get("created_at", ""), reverse=True)
        return results

    def create_backup(
        self,
        vm_name: str,
        label: str,
        vm: Optional[VmInfo],
    ) -> Dict[str, Any]:
        safe_vm = _validate_identifier(vm_name, "vm_name")
        clean_label = (label or f"backup-{int(time.time())}").strip()

        if self.mock:
            if vm is None:
                raise FileNotFoundError("vm_not_found")
            if vm.status == VmStatus.RUNNING:
                raise RuntimeError("vm_must_be_stopped_for_backup")
            backup_id = f"bkp-{int(time.time() * 1000)}"
            record = {
                "id": backup_id,
                "vm_name": safe_vm,
                "label": clean_label,
                "created_at": _utc_now_iso(),
                "size_bytes": 2 * 1024**3,
                "size_gb": 2.0,
                "path": f"/mock/backups/{safe_vm}/{backup_id}",
                "mocked": True,
            }
            with self._lock:
                self._mock_backups.insert(0, record)
            return record

        if vm is None:
            raise FileNotFoundError("vm_not_found")
        if vm.status == VmStatus.RUNNING:
            raise RuntimeError("vm_must_be_stopped_for_backup")

        vm_dir, disk_path = self._resolve_vm_paths(safe_vm, vm)
        if not disk_path.is_file():
            raise FileNotFoundError("vm_disk_not_found")

        backup_id = datetime.now(timezone.utc).strftime("bkp-%Y%m%d-%H%M%S")
        dest_dir = self._backups_dir() / safe_vm / backup_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_disk = dest_dir / "disk.qcow2"

        qemu_img = shutil.which("qemu-img")
        if qemu_img:
            res = subprocess.run(
                [qemu_img, "convert", "-O", "qcow2", str(disk_path), str(dest_disk)],
                capture_output=True,
                text=True,
                timeout=600,
            )
            if res.returncode != 0:
                shutil.rmtree(dest_dir, ignore_errors=True)
                raise RuntimeError((res.stderr or res.stdout or "qemu-img convert failed").strip())
        else:
            shutil.copy2(disk_path, dest_disk)

        for cfg_name in ("config.json", "vm.toml"):
            src_cfg = vm_dir / cfg_name
            if src_cfg.is_file():
                shutil.copy2(src_cfg, dest_dir / cfg_name)

        size_bytes = dest_disk.stat().st_size if dest_disk.is_file() else 0
        record = {
            "id": backup_id,
            "vm_name": safe_vm,
            "label": clean_label,
            "created_at": _utc_now_iso(),
            "size_bytes": size_bytes,
            "size_gb": round(size_bytes / (1024**3), 3),
            "path": str(dest_dir),
            "mocked": False,
        }
        (dest_dir / "backup.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        return record

    def restore_backup(
        self,
        vm_name: str,
        backup_id: str,
        vm: Optional[VmInfo],
    ) -> Dict[str, Any]:
        safe_vm = _validate_identifier(vm_name, "vm_name")
        safe_bkp = _validate_identifier(backup_id, "backup_id")

        if self.mock:
            if vm is None:
                raise FileNotFoundError("vm_not_found")
            if vm.status == VmStatus.RUNNING:
                raise RuntimeError("vm_must_be_stopped_for_backup")
            with self._lock:
                found = next(
                    (
                        b
                        for b in self._mock_backups
                        if b["vm_name"] == safe_vm and b["id"] == safe_bkp
                    ),
                    None,
                )
            if found is None:
                raise FileNotFoundError("backup_not_found")
            return {"ok": True, "vm_name": safe_vm, "backup_id": safe_bkp, "mocked": True}

        if vm is None:
            raise FileNotFoundError("vm_not_found")
        if vm.status == VmStatus.RUNNING:
            raise RuntimeError("vm_must_be_stopped_for_backup")

        src_dir = self._backups_dir() / safe_vm / safe_bkp
        src_disk = src_dir / "disk.qcow2"
        if not src_disk.is_file():
            raise FileNotFoundError("backup_not_found")

        vm_dir, disk_path = self._resolve_vm_paths(safe_vm, vm)
        vm_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_disk, disk_path)

        for cfg_name in ("config.json", "vm.toml"):
            src_cfg = src_dir / cfg_name
            if src_cfg.is_file():
                shutil.copy2(src_cfg, vm_dir / cfg_name)

        return {"ok": True, "vm_name": safe_vm, "backup_id": safe_bkp, "mocked": False}

    def delete_backup(self, vm_name: str, backup_id: str) -> None:
        safe_vm = _validate_identifier(vm_name, "vm_name")
        safe_bkp = _validate_identifier(backup_id, "backup_id")

        if self.mock:
            with self._lock:
                before = len(self._mock_backups)
                self._mock_backups = [
                    b
                    for b in self._mock_backups
                    if not (b["vm_name"] == safe_vm and b["id"] == safe_bkp)
                ]
                if len(self._mock_backups) == before:
                    raise FileNotFoundError("backup_not_found")
            return

        target = self._backups_dir() / safe_vm / safe_bkp
        if not target.is_dir():
            raise FileNotFoundError("backup_not_found")
        shutil.rmtree(target)

"""FastAPI application exposing the reims-ctl core layer over HTTP.

Routes (all under /api):
- POST   /api/login               exchange admin password for a bearer token
- POST   /api/logout              revoke the current token
- GET    /api/i18n                full translation dictionary for ?lang=
- GET    /api/vms                 list VMs (upstream/desktop/mock backend)
- POST   /api/vms                 start VM creation (background task) -> task id
- POST   /api/vms/{name}/start    start a VM
- POST   /api/vms/{name}/stop     stop a VM (?force=true for hard stop)
- DELETE /api/vms/{name}          delete a VM
- GET    /api/vms/{name}/console  console availability probe (noVNC groundwork)
- GET    /api/doctor              host diagnostics (KVM/udmabuf/Vulkan/QEMU)
- GET    /api/gpus                available physical GPUs
- GET    /api/stats               one-shot host CPU/RAM sample
- WS     /api/ws/stats            live host stats stream (token via ?token=)
- GET    /api/tasks/{task_id}     creation task progress polling

The service never imports PySide6: it only touches the Qt-free core modules
(`reims_gui.core.ctl_client`, `reims_gui.core.system_stats`).
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from reims_gui.core import web_security
from reims_gui.core.ctl_client import (
    DESKTOP_STATE_RUNNING,
    DESKTOP_STATE_SUSPENDED,
    DESKTOP_STATE_UNAVAILABLE,
    ReimsCtlClient,
    desktop_vm_mode_status,
    ensure_desktop_restored,
)
from reims_gui.core.models import DoctorHealth, GpuDevice, NewVmRequest, VmInfo
from reims_gui.core.system_stats import SystemStatsSampler
from reims_gui.i18n.translator import (
    Translator,
    detect_system_language,
    normalize_language_tag,
)

from reims_web import console as vm_console
from reims_web import host_info
from reims_web.auth import AuthManager
from reims_web.snapshots import SnapshotManager

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
STATS_INTERVAL_SECONDS = 2.0


def serialize_vm(vm: VmInfo) -> Dict[str, Any]:
    return {
        "name": vm.name,
        "status": vm.status.value,
        "cpus": vm.cpus,
        "memory_mib": vm.memory_mib,
        "memory_gib": vm.memory_gib,
        "disk_path": vm.disk_path,
        "disk_size_gb": vm.disk_size_gb,
        "graphics": vm.graphics.value,
        "gpu_name": vm.gpu_name,
        "macos_version": vm.macos_version,
        "ssh_port": vm.ssh_port,
        "pid": vm.pid,
        "ip_address": vm.ip_address,
    }


def serialize_doctor(health: DoctorHealth) -> Dict[str, Any]:
    return {
        "kvm_ok": health.kvm_ok,
        "kvm_details": health.kvm_details,
        "udmabuf_ok": health.udmabuf_ok,
        "udmabuf_details": health.udmabuf_details,
        "vulkan_ok": health.vulkan_ok,
        "vulkan_details": health.vulkan_details,
        "qemu_ok": health.qemu_ok,
        "qemu_details": health.qemu_details,
        "all_ok": health.all_ok,
    }


def serialize_gpu(gpu: GpuDevice) -> Dict[str, Any]:
    return {
        "name": gpu.name,
        "vendor_id": gpu.vendor_id,
        "device_id": gpu.device_id,
        "id_string": gpu.id_string,
        "is_default": gpu.is_default,
    }


class CreateTaskRegistry:
    """Thread-safe progress registry for background VM creation jobs."""

    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._counter = 0

    def start(self, client: ReimsCtlClient, req: NewVmRequest) -> str:
        with self._lock:
            self._counter += 1
            task_id = f"create-{self._counter}-{req.name}"
            self._tasks[task_id] = {
                "progress": 0,
                "message": "",
                "log": [],
                "done": False,
                "ok": False,
                "vm_name": req.name,
            }

        def callback(progress: int, message: str, log_line: str) -> None:
            with self._lock:
                task = self._tasks.get(task_id)
                if task is None:
                    return
                task["progress"] = progress
                task["message"] = message
                task["log"].append(log_line)
                task["log"] = task["log"][-200:]

        def worker() -> None:
            try:
                ok = client.create_vm(req, progress_callback=callback)
            except Exception as e:  # defensive: worker must never die silently
                logger.exception("create task %s failed", task_id)
                ok = False
                with self._lock:
                    task = self._tasks.get(task_id)
                    if task:
                        task["message"] = str(e)
            with self._lock:
                task = self._tasks.get(task_id)
                if task:
                    task["done"] = True
                    task["ok"] = bool(ok)

        threading.Thread(target=worker, name=f"reims-web-{task_id}", daemon=True).start()
        return task_id

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            return {
                "task_id": task_id,
                "progress": task["progress"],
                "message": task["message"],
                "log": list(task["log"]),
                "done": task["done"],
                "ok": task["ok"],
                "vm_name": task["vm_name"],
            }


def create_app(
    mock: bool = False,
    auth_manager: Optional[AuthManager] = None,
    client: Optional[ReimsCtlClient] = None,
    snapshot_manager: Optional[SnapshotManager] = None,
) -> FastAPI:
    auth = auth_manager or AuthManager.from_sources()
    ctl = client or ReimsCtlClient(mock=mock)
    sampler = SystemStatsSampler()
    tasks = CreateTaskRegistry()
    snapshots = snapshot_manager or SnapshotManager(mock=mock)

    from reims_web import __version__ as web_version

    app = FastAPI(title="Reims Web", version=web_version, docs_url=None, redoc_url=None)

    def require_auth(request: Request) -> None:
        if not auth.enabled:
            return
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        if not token:
            token = request.headers.get("X-Auth-Token", "").strip()
        if not auth.validate_token(token):
            raise HTTPException(status_code=401, detail="unauthorized")

    @app.post("/api/login")
    def login(body: Dict[str, Any]) -> Dict[str, Any]:
        password = str(body.get("password", ""))
        totp_code = str(body.get("totp_code", "")).strip()
        if not auth.check_password(password):
            raise HTTPException(status_code=403, detail="invalid_password")
        if auth.totp_enabled:
            if not totp_code:
                return {
                    "requires_2fa": True,
                    "auth_required": auth.enabled,
                    "totp_required": True,
                }
            if not auth.check_totp(totp_code):
                raise HTTPException(status_code=403, detail="invalid_totp")
        return {
            "token": auth.create_session(),
            "auth_required": auth.enabled,
            "totp_required": auth.totp_enabled,
            "requires_2fa": False,
        }

    @app.post("/api/logout")
    def logout(request: Request) -> Dict[str, bool]:
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.startswith("Bearer ") else ""
        auth.revoke_token(token)
        return {"ok": True}

    @app.get("/api/auth/status")
    def auth_status() -> Dict[str, bool]:
        return auth.status_dict()

    @app.get("/api/web-security", dependencies=[Depends(require_auth)])
    def get_web_security() -> Dict[str, Any]:
        svc = web_security.get_web_service_status(mock=mock)
        return {
            "auth_enabled": auth.enabled,
            "totp_enabled": auth.totp_enabled,
            "service": {
                "enabled": svc.enabled,
                "active": svc.active,
                "available": svc.available,
                "detail": svc.detail,
            },
        }

    @app.post("/api/web-security/auth", dependencies=[Depends(require_auth)])
    def update_web_auth(body: Dict[str, Any]) -> Dict[str, Any]:
        enabled = bool(body.get("enabled", False))
        new_password = body.get("password")
        if new_password is not None:
            new_password = str(new_password)
        try:
            auth.configure_auth(enabled=enabled, new_password=new_password or None)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        token = auth.create_session() if auth.enabled else None
        return {
            "ok": True,
            "auth_enabled": auth.enabled,
            "totp_enabled": auth.totp_enabled,
            "token": token,
        }

    @app.post("/api/web-security/2fa/setup", dependencies=[Depends(require_auth)])
    def setup_web_2fa() -> Dict[str, str]:
        if not auth.enabled:
            raise HTTPException(status_code=400, detail="auth_must_be_enabled")
        return auth.begin_totp_setup()

    @app.post("/api/web-security/2fa/confirm", dependencies=[Depends(require_auth)])
    def confirm_web_2fa(body: Dict[str, Any]) -> Dict[str, bool]:
        code = str(body.get("code", "")).strip()
        try:
            ok = auth.confirm_totp_setup(code)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        if not ok:
            raise HTTPException(status_code=403, detail="invalid_totp")
        return {"ok": True, "totp_enabled": True}

    @app.post("/api/web-security/2fa/disable", dependencies=[Depends(require_auth)])
    def disable_web_2fa() -> Dict[str, bool]:
        auth.disable_totp()
        return {"ok": True, "totp_enabled": False}

    @app.post("/api/web-security/service/disable", dependencies=[Depends(require_auth)])
    def disable_web_service() -> Dict[str, Any]:
        if mock:
            ok, detail = web_security.set_web_service_enabled(False, mock=True)
            if not ok:
                raise HTTPException(status_code=500, detail=detail)
            return {"ok": True, "detail": detail}

        def _deferred_disable() -> None:
            import time
            time.sleep(0.4)
            web_security.set_web_service_enabled(False, mock=False)

        threading.Thread(target=_deferred_disable, daemon=True).start()
        return {"ok": True, "detail": "disabling"}

    @app.get("/api/i18n")
    def i18n(
        lang: str = Query(default="", pattern=r"^[a-z]{2}(_[A-Z]{2})?$"),
    ) -> Dict[str, Any]:
        if lang and not re.match(r"^[a-z]{2}(_[A-Z]{2})?$", lang):
            raise HTTPException(status_code=422, detail="invalid_lang")
        translator = Translator.get_instance()
        # The host machine's language is the default. Browsers on the LAN can
        # have a different UI language (and Accept-Language often advertises a
        # website preference unrelated to the OS); the console belongs to the
        # Reims host, so it must not flip to the client's language on its own.
        system_code = detect_system_language()
        code = normalize_language_tag(lang) or system_code
        translations = translator._translations.get(code) or translator._translations.get("en_US", {})
        # Read-only: a request must never flip the language of other clients.
        return {
            "current": code,
            "system": system_code,
            "supported": ["en_US", "pt_BR", "es_ES"],
            "translations": translations,
        }

    @app.get("/api/vms", dependencies=[Depends(require_auth)])
    def list_vms() -> List[Dict[str, Any]]:
        return [serialize_vm(vm) for vm in ctl.list_vms()]

    @app.post("/api/vms", dependencies=[Depends(require_auth)])
    def create_vm(body: Dict[str, Any]) -> Dict[str, str]:
        name = str(body.get("name", "")).strip()
        if not name:
            raise HTTPException(status_code=422, detail="name_required")
        req = NewVmRequest(
            name=name,
            macos_release=str(body.get("macos_release", "tahoe")),
            cpus=int(body.get("cpus", 4)),
            memory_mib=int(body.get("memory_mib", 8192)),
            disk_size_gb=int(body.get("disk_size_gb", 64)),
            gpu=_resolve_gpu(body.get("gpu_name")),
            use_online_installer=not bool(body.get("offline_installer", False)),
            custom_installer_path=body.get("custom_installer_path") or None,
            offline_installer=bool(body.get("offline_installer", False)),
            existing_disk_path=body.get("existing_disk_path") or None,
            disk_mode=str(body.get("disk_mode", "copy")),
            opencore_path=body.get("opencore_path") or None,
            ipsw=body.get("ipsw") or None,
            vm_dir=body.get("vm_dir") or None,
            graphics=str(body.get("graphics", "reims-vgpu")),
            displays=int(body.get("displays", 1)),
            resolution=body.get("resolution") or None,
            refresh_rate=str(body.get("refresh_rate")).strip() if body.get("refresh_rate") else None,
            borderless=body.get("borderless") if "borderless" in body else None,
            audio_enabled=body.get("audio_enabled") if "audio_enabled" in body else None,
            network_enabled=body.get("network_enabled") if "network_enabled" in body else None,
            ssh_port=int(body["ssh_port"]) if body.get("ssh_port") is not None else None,
            mac_address=body.get("mac_address") or None,
            forwards=[str(f).strip() for f in (body.get("forwards") or []) if str(f).strip()]
            if isinstance(body.get("forwards"), list)
            else [],
            prev_lang=str(body.get("prev_lang") or "").strip(),
            logs_enabled=body.get("logs_enabled") if "logs_enabled" in body else None,
            vgpu_version=body.get("vgpu_version") or None,
        )
        return {"task_id": tasks.start(ctl, req)}

    def _resolve_gpu(gpu_name: Any) -> Optional[GpuDevice]:
        if not gpu_name or str(gpu_name).lower() == "auto":
            return None
        for gpu in ctl.list_gpus():
            if gpu.name == str(gpu_name):
                return gpu
        return None

    @app.get("/api/tasks/{task_id}", dependencies=[Depends(require_auth)])
    def task_status(task_id: str) -> Dict[str, Any]:
        task = tasks.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task_not_found")
        return task

    @app.post("/api/vms/{name}/start", dependencies=[Depends(require_auth)])
    def start_vm(name: str) -> Dict[str, bool]:
        if not ctl.start_vm(name):
            detail = str(getattr(ctl, "last_start_error", "") or "").strip()
            raise HTTPException(status_code=500, detail=detail or "start_failed")
        return {"ok": True}

    @app.post("/api/vms/{name}/stop", dependencies=[Depends(require_auth)])
    def stop_vm(name: str, force: bool = False, timeout: Optional[int] = None) -> Dict[str, bool]:
        if not ctl.stop_vm(name, force=force, timeout=timeout):
            raise HTTPException(status_code=500, detail="stop_failed")
        return {"ok": True}

    @app.delete("/api/vms/{name}", dependencies=[Depends(require_auth)])
    def delete_vm(name: str, keep_files: bool = False) -> Dict[str, bool]:
        if not ctl.delete_vm(name, keep_files=keep_files):
            raise HTTPException(status_code=500, detail="delete_failed")
        return {"ok": True}

    @app.get("/api/vms/{name}/console", dependencies=[Depends(require_auth)])
    def console(name: str) -> Dict[str, Any]:
        if not vm_console.is_console_available(mock=mock):
            return {"available": False, "reason": "console_display_unavailable", "name": name}
        width, height = vm_console.get_screen_size(mock=mock)
        return {
            "available": True,
            "name": name,
            "stream_url": f"/api/vms/{name}/screen.mjpeg",
            "input_url": f"/api/vms/{name}/input",
            "width": width,
            "height": height,
        }

    @app.get("/api/vms/{name}/screen.mjpeg")
    async def screen_mjpeg(name: str, request: Request, token: str = "") -> StreamingResponse:
        if auth.enabled:
            auth_header = request.headers.get("Authorization", "")
            bearer = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
            if not auth.validate_token(bearer or token):
                raise HTTPException(status_code=401, detail="unauthorized")
        if not vm_console.is_console_available(mock=mock):
            raise HTTPException(status_code=503, detail="console_display_unavailable")

        async def _frame_stream():
            while True:
                if await request.is_disconnected():
                    break
                frame = await asyncio.to_thread(vm_console.capture_jpeg_frame, 65, mock)
                if frame:
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                        + frame
                        + b"\r\n"
                    )
                if mock:
                    break
                await asyncio.sleep(0.08)

        return StreamingResponse(
            _frame_stream(),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    @app.post("/api/vms/{name}/input", dependencies=[Depends(require_auth)])
    async def console_input(name: str, body: Dict[str, Any]) -> Dict[str, bool]:
        ok = await asyncio.to_thread(vm_console.send_input, body, mock)
        if not ok:
            raise HTTPException(status_code=400, detail="input_failed")
        return {"ok": True}

    @app.get("/api/doctor", dependencies=[Depends(require_auth)])
    def doctor() -> Dict[str, Any]:
        return serialize_doctor(ctl.run_doctor())

    def _desktop_state() -> str:
        if mock:
            return DESKTOP_STATE_RUNNING
        return desktop_vm_mode_status()

    @app.get("/api/desktop", dependencies=[Depends(require_auth)])
    def desktop_status() -> Dict[str, Any]:
        """Report whether VM mode left the host desktop suspended.

        `restore_available` is true when the reims-desktop-suspend helper is
        installed; `state` is one of running/suspended/unavailable.
        """
        state = _desktop_state()
        return {
            "state": state,
            "suspended": state == DESKTOP_STATE_SUSPENDED,
            "restore_available": state != DESKTOP_STATE_UNAVAILABLE,
        }

    @app.post("/api/desktop/restore", dependencies=[Depends(require_auth)])
    def restore_desktop() -> Dict[str, Any]:
        """Restore the desktop if VM mode left it suspended.

        Never touches a healthy desktop; a no-op returns restored=false.
        """
        state = _desktop_state()
        if state == DESKTOP_STATE_UNAVAILABLE:
            raise HTTPException(status_code=503, detail="desktop_helper_unavailable")
        restored = ensure_desktop_restored() if state == DESKTOP_STATE_SUSPENDED else False
        return {"ok": True, "restored": bool(restored), "state": _desktop_state()}

    @app.get("/api/gpus", dependencies=[Depends(require_auth)])
    def gpus() -> List[Dict[str, Any]]:
        return [serialize_gpu(gpu) for gpu in ctl.list_gpus()]

    @app.get("/api/vgpu/versions", dependencies=[Depends(require_auth)])
    def list_vgpu_versions() -> List[Dict[str, Any]]:
        return ctl.list_vgpu_versions()

    @app.get("/api/vgpu/default", dependencies=[Depends(require_auth)])
    def get_vgpu_default() -> Dict[str, Any]:
        return {"version": ctl.get_golden_gate_default_version()}

    @app.get("/api/vgpu/capabilities", dependencies=[Depends(require_auth)])
    def get_vgpu_capabilities(version: Optional[str] = None) -> Dict[str, Any]:
        try:
            return ctl.get_version_capabilities(version)
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @app.get("/api/vms/{name}/vgpu-capabilities", dependencies=[Depends(require_auth)])
    def get_vm_vgpu_capabilities(name: str) -> Dict[str, Any]:
        try:
            return ctl.get_vm_capabilities(name)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/vgpu/default", dependencies=[Depends(require_auth)])
    def set_vgpu_default(body: Dict[str, Any]) -> Dict[str, Any]:
        try:
            value = ctl.set_golden_gate_default_version(body.get("version"))
            return {"ok": True, "version": value}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/vms/{name}/vgpu-version", dependencies=[Depends(require_auth)])
    def get_vm_vgpu_version(name: str) -> Dict[str, Any]:
        return {"name": name, "version": ctl.get_vm_vgpu_version(name)}

    @app.post("/api/vms/{name}/vgpu-version", dependencies=[Depends(require_auth)])
    def set_vm_vgpu_version(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        try:
            value = ctl.set_vm_vgpu_version(name, body.get("version") or None)
            return {"ok": True, "name": name, "version": value}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/vms/{name}/vgpu-test", dependencies=[Depends(require_auth)])
    def test_vm_vgpu_versions(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        versions = body.get("versions") or []
        if not isinstance(versions, list):
            raise HTTPException(status_code=422, detail="versions_required")
        versions = [str(v).strip() for v in versions if str(v).strip()]
        if not versions:
            raise HTTPException(status_code=422, detail="versions_required")
        try:
            report = ctl.test_golden_gate_versions(
                name,
                versions,
                boot_wait=float(body.get("boot_wait", 25.0)),
                headless=bool(body.get("headless", True)),
                pin_best=bool(body.get("pin_best", False)),
            )
            return {"ok": bool(report.get("winner")), **report}
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/host", dependencies=[Depends(require_auth)])
    def host() -> Dict[str, Any]:
        vms = ctl.list_vms()
        return host_info.get_host_overview(vms, mock=mock)

    @app.get("/api/vms/{name}/logs", dependencies=[Depends(require_auth)])
    def vm_logs(name: str, tail: int = 120, serial: bool = False) -> Dict[str, Any]:
        return {
            "name": name,
            "serial": serial,
            "lines": host_info.read_vm_logs(name, tail_lines=tail, serial=serial, mock=mock),
        }

    @app.post("/api/vms/{name}/installer", dependencies=[Depends(require_auth)])
    def insert_installer(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        path = str(body.get("path", "")).strip()
        if not path:
            raise HTTPException(status_code=422, detail="path_required")
        try:
            return {"ok": True, "message": ctl.insert_installer(name, path)}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.delete("/api/vms/{name}/installer", dependencies=[Depends(require_auth)])
    def eject_installer(name: str) -> Dict[str, Any]:
        try:
            return {"ok": True, "message": ctl.eject_installer(name)}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/vms/{name}/update-opencore", dependencies=[Depends(require_auth)])
    def update_opencore(name: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        boot_sel = body.get("boot_selection") if body else None
        try:
            return {"ok": True, "message": ctl.update_opencore(name, boot_selection=boot_sel)}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/vms/{name}/usb", dependencies=[Depends(require_auth)])
    def list_vm_usb(name: str) -> List[Dict[str, Any]]:
        return ctl.list_usb_devices(vm_name=name)

    @app.post("/api/vms/{name}/usb", dependencies=[Depends(require_auth)])
    def update_vm_usb(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        add = [str(x) for x in (body.get("add") or [])]
        remove = [str(x) for x in (body.get("remove") or [])]
        try:
            return {"ok": True, "message": ctl.change_usb_devices(name, add=add, remove=remove)}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/vms/{name}/disks", dependencies=[Depends(require_auth)])
    def list_vm_disks(name: str) -> List[Dict[str, Any]]:
        return ctl.list_host_disks(vm_name=name)

    @app.post("/api/vms/{name}/disks", dependencies=[Depends(require_auth)])
    def update_vm_disks(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        add = [str(x) for x in (body.get("add") or [])]
        remove = [str(x) for x in (body.get("remove") or [])]
        try:
            return {"ok": True, "message": ctl.change_host_disks(name, add=add, remove=remove)}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/vms/{name}/disk/resize", dependencies=[Depends(require_auth)])
    def resize_vm_disk(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        raw_add = body.get("add_gb")
        raw_new = body.get("new_size_gb")
        try:
            add_gb = int(raw_add) if raw_add is not None else None
            new_size_gb = int(raw_new) if raw_new is not None else None
            resulting_gb = ctl.resize_vm_disk(
                name, add_gb=add_gb, new_size_gb=new_size_gb
            )
            return {
                "ok": True,
                "name": name,
                "disk_size_gb": resulting_gb,
                "message": f"Disco expandido para {resulting_gb:.0f} GB",
            }
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/vms/{name}/report", dependencies=[Depends(require_auth)])
    def report_vm(name: str) -> Dict[str, Any]:
        try:
            return {"ok": True, "path": ctl.generate_report(name)}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/downloads", dependencies=[Depends(require_auth)])
    def list_downloads() -> List[Dict[str, str]]:
        return ctl.list_downloads()

    @app.delete("/api/downloads/{item_name}", dependencies=[Depends(require_auth)])
    def delete_download(item_name: str) -> Dict[str, Any]:
        try:
            return {"ok": True, "message": ctl.delete_download(item_name)}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/vms/{name}/settings", dependencies=[Depends(require_auth)])
    def get_vm_settings(name: str) -> Dict[str, Any]:
        vm = next((v for v in ctl.list_vms() if v.name == name), None)
        if vm is None and not mock:
            raise HTTPException(status_code=404, detail="vm_not_found")
        try:
            return host_info.read_vm_settings(name, vm=vm, mock=mock)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="vm_settings_not_found")

    @app.patch("/api/vms/{name}/settings", dependencies=[Depends(require_auth)])
    def patch_vm_settings(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return host_info.update_vm_settings(
                name, body, ctl_binary=ctl.binary_path, mock=mock
            )
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="vm_settings_not_found")
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    def _find_vm(name: str) -> Optional[VmInfo]:
        return next((v for v in ctl.list_vms() if v.name == name), None)

    @app.get("/api/snapshots", dependencies=[Depends(require_auth)])
    def list_snapshots(vm_name: Optional[str] = None) -> List[Dict[str, Any]]:
        try:
            return snapshots.list_snapshots(ctl.list_vms(), vm_name=vm_name)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))

    @app.post("/api/vms/{name}/snapshots", dependencies=[Depends(require_auth)])
    def create_snapshot(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        snap_name = str(body.get("name", "")).strip()
        description = str(body.get("description", "Snapshot manual")).strip()
        try:
            return snapshots.create_snapshot(name, snap_name, description, _find_vm(name))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))

    @app.post("/api/vms/{name}/snapshots/{snap_id}/restore", dependencies=[Depends(require_auth)])
    def restore_snapshot(name: str, snap_id: str) -> Dict[str, Any]:
        try:
            return snapshots.restore_snapshot(name, snap_id, _find_vm(name))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))

    @app.delete("/api/vms/{name}/snapshots/{snap_id}", dependencies=[Depends(require_auth)])
    def delete_snapshot(name: str, snap_id: str) -> Dict[str, bool]:
        try:
            snapshots.delete_snapshot(name, snap_id, _find_vm(name))
            return {"ok": True}
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))

    @app.get("/api/backups", dependencies=[Depends(require_auth)])
    def list_backups(vm_name: Optional[str] = None) -> List[Dict[str, Any]]:
        try:
            return snapshots.list_backups(vm_name=vm_name)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))

    @app.post("/api/vms/{name}/backups", dependencies=[Depends(require_auth)])
    def create_backup(name: str, body: Dict[str, Any]) -> Dict[str, Any]:
        label = str(body.get("label", "")).strip()
        try:
            return snapshots.create_backup(name, label, _find_vm(name))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))

    @app.post("/api/vms/{name}/backups/{backup_id}/restore", dependencies=[Depends(require_auth)])
    def restore_backup(name: str, backup_id: str) -> Dict[str, Any]:
        try:
            return snapshots.restore_backup(name, backup_id, _find_vm(name))
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))

    @app.delete("/api/vms/{name}/backups/{backup_id}", dependencies=[Depends(require_auth)])
    def delete_backup(name: str, backup_id: str) -> Dict[str, bool]:
        try:
            snapshots.delete_backup(name, backup_id)
            return {"ok": True}
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))

    def _serialize_stats(sample: Any) -> Dict[str, Any]:
        disk_io = sample.disk_io_mbps
        net = sample.net_mbps
        cpu_temp = sample.cpu_temp_celsius
        gpu_pct = sample.gpu_percent
        gpu_temp = sample.gpu_temp_celsius
        if mock:
            if disk_io is None:
                disk_io = 12.4
            if net is None:
                net = 4.8
            if cpu_temp is None:
                cpu_temp = 54.2
        return {
            "cpu_percent": sample.cpu_percent,
            "ram_percent": sample.ram_percent,
            "ram_used_gb": sample.ram_used_gb,
            "ram_total_gb": sample.ram_total_gb,
            "disk_io_mbps": disk_io,
            "net_mbps": net,
            "cpu_temp_celsius": cpu_temp,
            "gpu_percent": gpu_pct,
            "gpu_temp_celsius": gpu_temp,
        }

    @app.get("/api/stats", dependencies=[Depends(require_auth)])
    def stats() -> Dict[str, Any]:
        sample = sampler.sample()
        if sample is None:
            raise HTTPException(status_code=503, detail="stats_unavailable")
        return _serialize_stats(sample)

    @app.websocket("/api/ws/stats")
    async def ws_stats(websocket: WebSocket, token: str = "") -> None:
        if auth.enabled and not auth.validate_token(token):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        try:
            while True:
                sample = sampler.sample()
                if sample is not None:
                    await websocket.send_json(_serialize_stats(sample))
                await asyncio.sleep(STATS_INTERVAL_SECONDS)
        except WebSocketDisconnect:
            logger.debug("stats websocket client disconnected")
        except Exception as e:
            logger.debug("stats websocket closed: %s", e)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    @app.middleware("http")
    async def cache_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/assets/"):
            # Vite emits content-hashed filenames: safe to cache forever.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            # index.html and /api/i18n must always reflect the latest build and
            # host language; cached HTML would keep loading the old bundle.
            response.headers["Cache-Control"] = "no-store"
        return response

    # Static SPA last, so /api/* takes precedence.
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

    app.state.ctl_client = ctl
    app.state.auth_manager = auth
    app.state.tasks = tasks
    return app

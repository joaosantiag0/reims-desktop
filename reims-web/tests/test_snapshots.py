"""Tests for VM snapshots (QCOW2 / QMP) and external backups."""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover
    HAS_FASTAPI = False

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_gui.core.models import GraphicsType, VmInfo, VmStatus
from reims_web.app import create_app
from reims_web.auth import AuthManager
from reims_web.snapshots import SnapshotManager, _qmp_hmp_command


class TestSnapshotManagerRealFlows(unittest.TestCase):
    """Exercise SnapshotManager against temporary VM/backup directories."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vms_root = self.root / "vms"
        self.backups_root = self.root / "backups"
        self.vm_dir = self.vms_root / "TestVM"
        self.vm_dir.mkdir(parents=True)
        self.disk_path = self.vm_dir / "disk.qcow2"
        self.disk_path.write_bytes(b"QCOW2-TEST-DATA")
        (self.vm_dir / "config.json").write_text('{"name":"TestVM"}', encoding="utf-8")

        self.stopped_vm = VmInfo(
            name="TestVM",
            status=VmStatus.STOPPED,
            cpus=4,
            memory_mib=8192,
            disk_path=str(self.disk_path),
            disk_size_gb=64,
            graphics=GraphicsType.REIMS_VGPU,
        )
        self.running_vm = VmInfo(
            name="TestVM",
            status=VmStatus.RUNNING,
            cpus=4,
            memory_mib=8192,
            disk_path=str(self.disk_path),
            disk_size_gb=64,
            graphics=GraphicsType.REIMS_VGPU,
            pid=12345,
        )
        self.mgr = SnapshotManager(
            mock=False,
            vms_root=self.vms_root,
            backups_root=self.backups_root,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_create_list_restore_delete_without_qemu_img(self):
        # Force shutil.copy2 fallback when qemu-img is unavailable.
        with patch("reims_web.snapshots.shutil.which", return_value=None):
            created = self.mgr.create_backup("TestVM", "pre-upgrade", self.stopped_vm)
            self.assertEqual(created["vm_name"], "TestVM")
            self.assertEqual(created["label"], "pre-upgrade")
            self.assertFalse(created["mocked"])

            backups = self.mgr.list_backups(vm_name="TestVM")
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0]["id"], created["id"])

            # Mutate original disk, then restore backup and verify contents.
            self.disk_path.write_bytes(b"CORRUPTED")
            res = self.mgr.restore_backup("TestVM", created["id"], self.stopped_vm)
            self.assertTrue(res["ok"])
            self.assertEqual(self.disk_path.read_bytes(), b"QCOW2-TEST-DATA")

            self.mgr.delete_backup("TestVM", created["id"])
            self.assertEqual(self.mgr.list_backups(vm_name="TestVM"), [])

    def test_backup_rejects_running_vm(self):
        with self.assertRaises(RuntimeError) as ctx:
            self.mgr.create_backup("TestVM", "live", self.running_vm)
        self.assertEqual(str(ctx.exception), "vm_must_be_stopped_for_backup")

    def test_invalid_identifiers_rejected(self):
        with self.assertRaises(ValueError):
            self.mgr.create_snapshot("../evil", "snap1", "desc", self.stopped_vm)
        with self.assertRaises(ValueError):
            self.mgr.create_snapshot("TestVM", "bad snap;rm", "desc", self.stopped_vm)

    def test_qmp_hmp_command_roundtrip(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as short_tmp:
            sock_path = Path(short_tmp) / "qmp.sock"
            received: list[str] = []

            def server() -> None:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as srv:
                    srv.bind(str(sock_path))
                    srv.listen(1)
                    conn, _ = srv.accept()
                    with conn:
                        reader = conn.makefile("r", encoding="utf-8")
                        conn.sendall(b'{"QMP": {"version": {"qemu": {"major": 9}}}}\n')
                        received.append(reader.readline().strip())
                        conn.sendall(b'{"return": {}}\n')
                        received.append(reader.readline().strip())
                        conn.sendall(b'{"event": "STOP"}\n')
                        conn.sendall(b'{"return": ""}\n')

            t = threading.Thread(target=server, daemon=True)
            t.start()
            for _ in range(50):
                if sock_path.exists():
                    break
                threading.Event().wait(0.02)

            out = _qmp_hmp_command(sock_path, "savevm snap-live", timeout=5.0)
            t.join(timeout=2.0)
            self.assertEqual(out, "")
            self.assertIn("qmp_capabilities", received[0])
            self.assertEqual(json.loads(received[1])["arguments"]["command-line"], "savevm snap-live")

    def test_desktop_ctl_enables_qmp_socket(self):
        ctl_path = (
            Path(__file__).resolve().parents[2]
            / "packaging"
            / "templates"
            / "reims-vgpu"
            / "usr"
            / "bin"
            / "reims-desktop-ctl"
        )
        content = ctl_path.read_text(encoding="utf-8")
        self.assertIn("qmp.sock", content)
        self.assertIn("-qmp", content)


@unittest.skipUnless(HAS_FASTAPI, "fastapi/httpx not installed")
class TestSnapshotAndBackupApi(unittest.TestCase):
    """Exercise snapshot and backup HTTP endpoints in mock mode."""

    def setUp(self):
        self.auth = AuthManager("s3cret")
        self.client = ReimsCtlClient(mock=True)
        self.app = create_app(mock=True, auth_manager=self.auth, client=self.client)
        self.tc = TestClient(self.app)
        token = self.tc.post("/api/login", json={"password": "s3cret"}).json()["token"]
        self.headers = {"Authorization": f"Bearer {token}"}

    def test_snapshot_crud_and_restore(self):
        res = self.tc.post(
            "/api/vms/macOS-Tahoe-Dev/snapshots",
            headers=self.headers,
            json={"name": "pre-update", "description": "Before Xcode"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        snap = res.json()
        self.assertEqual(snap["name"], "pre-update")

        listed = self.tc.get("/api/snapshots", headers=self.headers, params={"vm_name": "macOS-Tahoe-Dev"})
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()), 1)

        restored = self.tc.post(
            "/api/vms/macOS-Tahoe-Dev/snapshots/pre-update/restore",
            headers=self.headers,
        )
        self.assertEqual(restored.status_code, 200)
        self.assertTrue(restored.json()["ok"])

        deleted = self.tc.delete(
            "/api/vms/macOS-Tahoe-Dev/snapshots/pre-update",
            headers=self.headers,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.tc.get("/api/snapshots", headers=self.headers).json(), [])

    def test_backup_crud_and_running_guard(self):
        # Running VM cannot be backed up directly.
        res_fail = self.tc.post(
            "/api/vms/macOS-Tahoe-Dev/backups",
            headers=self.headers,
            json={"label": "should-fail"},
        )
        self.assertEqual(res_fail.status_code, 409)

        # Stopped VM succeeds.
        res_ok = self.tc.post(
            "/api/vms/macOS-Sequoia-Test/backups",
            headers=self.headers,
            json={"label": "clean-install"},
        )
        self.assertEqual(res_ok.status_code, 200, res_ok.text)
        bkp = res_ok.json()

        listed = self.tc.get("/api/backups", headers=self.headers)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()), 1)

        restored = self.tc.post(
            f"/api/vms/macOS-Sequoia-Test/backups/{bkp['id']}/restore",
            headers=self.headers,
        )
        self.assertEqual(restored.status_code, 200)

        deleted = self.tc.delete(
            f"/api/vms/macOS-Sequoia-Test/backups/{bkp['id']}",
            headers=self.headers,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.tc.get("/api/backups", headers=self.headers).json(), [])


if __name__ == "__main__":
    unittest.main()

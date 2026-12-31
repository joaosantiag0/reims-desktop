"""Integration tests for the Reims Web FastAPI application (mock ctl backend).

Skipped gracefully when fastapi/httpx are not installed, so the shared test
suites keep passing on any environment (per agents.md).
"""
from __future__ import annotations

import unittest

try:
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except ImportError:  # pragma: no cover
    HAS_FASTAPI = False

from reims_gui.core.ctl_client import ReimsCtlClient
from reims_web.app import create_app
from reims_web.auth import AuthManager


@unittest.skipUnless(HAS_FASTAPI, "fastapi/httpx not installed")
class TestWebApiWithAuth(unittest.TestCase):
    """API surface exercised through the mock ctl (no KVM/Vulkan needed)."""

    def setUp(self):
        self.auth = AuthManager("s3cret")
        self.client = ReimsCtlClient(mock=True)
        self.app = create_app(mock=True, auth_manager=self.auth, client=self.client)
        self.tc = TestClient(self.app)
        res = self.tc.post("/api/login", json={"password": "s3cret"})
        assert res.status_code == 200, res.text
        self.headers = {"Authorization": f"Bearer {res.json()['token']}"}

    # ------------------------------------------------------------ auth
    def test_login_rejects_wrong_password(self):
        res = self.tc.post("/api/login", json={"password": "nope"})
        self.assertEqual(res.status_code, 403)

    def test_protected_routes_require_token(self):
        for path in ("/api/vms", "/api/doctor", "/api/gpus", "/api/stats", "/api/desktop"):
            res = self.tc.get(path)
            self.assertEqual(res.status_code, 401, path)

    def test_logout_revokes_token(self):
        token = self.tc.post("/api/login", json={"password": "s3cret"}).json()["token"]
        self.tc.post("/api/logout", headers={"Authorization": f"Bearer {token}"})
        res = self.tc.get("/api/vms", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(res.status_code, 401)

    def test_web_security_auth_2fa_and_service_disable(self):
        import tempfile
        from pathlib import Path
        from reims_gui.core.web_security import totp_code

        with tempfile.TemporaryDirectory() as tmp:
            auth = AuthManager(None, config_path=Path(tmp) / "web-auth.json")
            app = create_app(mock=True, auth_manager=auth, client=self.client)
            tc = TestClient(app)

            # Enable password auth
            res = tc.post("/api/web-security/auth", json={"enabled": True, "password": "newpw"})
            self.assertEqual(res.status_code, 200)
            token = res.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            # Begin & confirm 2FA
            setup = tc.post("/api/web-security/2fa/setup", headers=headers).json()
            bad = tc.post("/api/web-security/2fa/confirm", headers=headers, json={"code": "999999"})
            if totp_code(setup["secret"]) != "999999":
                self.assertEqual(bad.status_code, 403)
            ok = tc.post(
                "/api/web-security/2fa/confirm",
                headers=headers,
                json={"code": totp_code(setup["secret"])},
            )
            self.assertEqual(ok.status_code, 200)

            # Login step 1 returns requires_2fa without token
            step1 = tc.post("/api/login", json={"password": "newpw"})
            self.assertEqual(step1.status_code, 200)
            self.assertTrue(step1.json()["requires_2fa"])
            self.assertNotIn("token", step1.json())

            # Login step 2 with valid TOTP returns token
            step2 = tc.post(
                "/api/login",
                json={"password": "newpw", "totp_code": totp_code(setup["secret"])},
            )
            self.assertEqual(step2.status_code, 200)
            self.assertIn("token", step2.json())

            # Disable 2FA and service (mock)
            self.assertEqual(tc.post("/api/web-security/2fa/disable", headers=headers).status_code, 200)
            svc_res = tc.post("/api/web-security/service/disable", headers=headers)
            self.assertEqual(svc_res.status_code, 200)
            self.assertTrue(svc_res.json()["ok"])

    # ------------------------------------------------------------ vms
    def test_list_vms_returns_mock_fleet(self):
        res = self.tc.get("/api/vms", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        vms = res.json()
        self.assertEqual(len(vms), 2)
        self.assertEqual({v["name"] for v in vms}, {"macOS-Tahoe-Dev", "macOS-Sequoia-Test"})
        statuses = {v["name"]: v["status"] for v in vms}
        self.assertEqual(statuses["macOS-Tahoe-Dev"], "running")
        self.assertEqual(statuses["macOS-Sequoia-Test"], "stopped")
        for vm in vms:
            for field in ("name", "status", "cpus", "memory_mib", "memory_gib", "gpu_name", "macos_version"):
                self.assertIn(field, vm)

    def test_start_and_stop_vm(self):
        res = self.tc.post("/api/vms/macOS-Sequoia-Test/start", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        res = self.tc.post("/api/vms/macOS-Sequoia-Test/stop", headers=self.headers)
        self.assertEqual(res.status_code, 200)

    def test_start_unknown_vm_fails(self):
        res = self.tc.post("/api/vms/nope/start", headers=self.headers)
        self.assertEqual(res.status_code, 500)

    def test_start_failure_returns_backend_detail(self):
        from unittest import mock

        detail = "USB device X is mounted at /media/user/USB; unmount it first"
        with mock.patch.object(self.client, "start_vm", return_value=False):
            self.client.last_start_error = detail
            res = self.tc.post(
                "/api/vms/macOS-Tahoe-Dev/start", headers=self.headers
            )
        self.assertEqual(res.status_code, 500)
        self.assertEqual(res.json()["error"], detail)

    def test_delete_vm(self):
        res = self.tc.delete("/api/vms/macOS-Sequoia-Test", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        names = [v["name"] for v in self.tc.get("/api/vms", headers=self.headers).json()]
        self.assertNotIn("macOS-Sequoia-Test", names)

    def test_create_vm_task_flow(self):
        body = {
            "name": "WebCreated",
            "macos_release": "sequoia",
            "cpus": 4,
            "memory_mib": 8192,
            "disk_size_gb": 64,
        }
        res = self.tc.post("/api/vms", headers=self.headers, json=body)
        self.assertEqual(res.status_code, 200)
        task_id = res.json()["task_id"]
        # Mock creation is quick: poll until the worker thread finishes.
        import time

        task = None
        for _ in range(50):
            task = self.tc.get(f"/api/tasks/{task_id}", headers=self.headers).json()
            if task["done"]:
                break
            time.sleep(0.05)
        self.assertTrue(task["done"])
        self.assertTrue(task["ok"])
        self.assertGreaterEqual(task["progress"], 100)
        names = [v["name"] for v in self.tc.get("/api/vms", headers=self.headers).json()]
        self.assertIn("WebCreated", names)

    def test_create_vm_accepts_extended_fields(self):
        from unittest import mock

        captured = {}
        def fake_create(req, progress_callback=None):
            captured["req"] = req
            if progress_callback:
                progress_callback(100, "done", "done")
            return True

        body = {
            "name": "Extended",
            "macos_release": "tahoe",
            "cpus": 4,
            "memory_mib": 8192,
            "disk_size_gb": 64,
            "ipsw": "latest",
            "opencore_path": "/tmp/opencore.qcow2",
            "prev_lang": "pt-BR:0",
            "refresh_rate": "60",
            "forwards": ["tcp:0.0.0.0:1445-:445"],
            "logs_enabled": True,
        }
        with mock.patch.object(self.client, "create_vm", side_effect=fake_create):
            res = self.tc.post("/api/vms", headers=self.headers, json=body)
            self.assertEqual(res.status_code, 200)
            task_id = res.json()["task_id"]
            import time
            for _ in range(50):
                task = self.tc.get(f"/api/tasks/{task_id}", headers=self.headers).json()
                if task["done"]:
                    break
                time.sleep(0.02)
        req = captured["req"]
        self.assertEqual(req.ipsw, "latest")
        self.assertEqual(req.opencore_path, "/tmp/opencore.qcow2")
        self.assertEqual(req.prev_lang, "pt-BR:0")
        self.assertEqual(req.refresh_rate, "60")
        self.assertEqual(req.forwards, ["tcp:0.0.0.0:1445-:445"])
        self.assertTrue(req.logs_enabled)

    def test_create_vm_golden_gate_passes_ipsw_and_release(self):
        from unittest import mock

        captured = {}

        def fake_create(req, progress_callback=None):
            captured["req"] = req
            if progress_callback:
                progress_callback(100, "done", "done")
            return True

        ipsw = "/tmp/UniversalMac_27.2.1_26B131_Restore.ipsw"
        body = {
            "name": "Golden-Gate",
            "macos_release": "golden-gate",
            "cpus": 4,
            "memory_mib": 8192,
            "disk_size_gb": 100,
            "ipsw": ipsw,
        }
        with mock.patch.object(self.client, "create_vm", side_effect=fake_create):
            res = self.tc.post("/api/vms", headers=self.headers, json=body)
            self.assertEqual(res.status_code, 200)
            task_id = res.json()["task_id"]
            import time

            task = None
            for _ in range(50):
                task = self.tc.get(f"/api/tasks/{task_id}", headers=self.headers).json()
                if task["done"]:
                    break
                time.sleep(0.02)
        self.assertTrue(task["done"])
        req = captured["req"]
        self.assertEqual(req.macos_release, "golden-gate")
        self.assertEqual(req.ipsw, ipsw)

    def test_i18n_exposes_about_credits(self):
        res = self.tc.get("/api/i18n?lang=en_US")
        self.assertEqual(res.status_code, 200)
        translations = res.json()["translations"]
        self.assertEqual(
            translations["about.credit.reims_vgpu_title"],
            "reims-vgpu (upstream)",
        )
        self.assertIn("tqmane/reims-golden-gate", translations["about.credit.reims_golden_gate_title"])
        self.assertIn("nullmoth/liberator", translations["about.credit.liberator_title"])
        self.assertIn("PolyForm Noncommercial", translations["about.credit.liberator_desc"])
        self.assertIn("Apple Inc.", translations["about.disclaimer"])

    def test_create_vm_requires_name(self):
        res = self.tc.post("/api/vms", headers=self.headers, json={})
        self.assertEqual(res.status_code, 422)

    def test_unknown_task_404(self):
        res = self.tc.get("/api/tasks/create-999-x", headers=self.headers)
        self.assertEqual(res.status_code, 404)

    def test_console_probe_reports_stream_and_input(self):
        res = self.tc.get("/api/vms/macOS-Tahoe-Dev/console", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["available"])
        self.assertEqual(data["stream_url"], "/api/vms/macOS-Tahoe-Dev/screen.mjpeg")
        self.assertEqual(data["input_url"], "/api/vms/macOS-Tahoe-Dev/input")

    def test_console_stream_and_input_endpoints(self):
        token = self.headers["Authorization"].split(" ", 1)[1]
        res_stream = self.tc.get(f"/api/vms/macOS-Tahoe-Dev/screen.mjpeg?token={token}")
        self.assertEqual(res_stream.status_code, 200)
        self.assertIn("multipart/x-mixed-replace", res_stream.headers["content-type"])
        self.assertIn(b"--frame", res_stream.content)

        res_input = self.tc.post(
            "/api/vms/macOS-Tahoe-Dev/input",
            headers=self.headers,
            json={"type": "click", "x": 0.5, "y": 0.5, "button": 1},
        )
        self.assertEqual(res_input.status_code, 200)
        self.assertTrue(res_input.json()["ok"])

    # ------------------------------------------------------------ host info
    def test_doctor_endpoint(self):
        res = self.tc.get("/api/doctor", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        for field in ("kvm_ok", "udmabuf_ok", "vulkan_ok", "qemu_ok", "all_ok"):
            self.assertIn(field, data)
        self.assertTrue(data["all_ok"])

    # ------------------------------------------------------------ desktop
    def test_desktop_status_in_mock_is_running(self):
        res = self.tc.get("/api/desktop", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["state"], "running")
        self.assertFalse(data["suspended"])
        self.assertTrue(data["restore_available"])

    def test_restore_desktop_endpoint_in_mock_is_noop(self):
        res = self.tc.post("/api/desktop/restore", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["ok"])
        self.assertFalse(data["restored"])
        self.assertEqual(data["state"], "running")

    def _real_desktop_client(self) -> "TestClient":
        # mock=False so /api/desktop consults the (patched) host helper instead
        # of the mock backend's canned "running" state.
        app = create_app(mock=False, auth_manager=self.auth, client=self.client)
        tc = TestClient(app)
        token = tc.post("/api/login", json={"password": "s3cret"}).json()["token"]
        return tc, {"Authorization": f"Bearer {token}"}

    def test_desktop_status_reports_suspended_and_restores(self):
        from unittest import mock

        tc, headers = self._real_desktop_client()
        with mock.patch("reims_web.app.desktop_vm_mode_status", return_value="suspended"), \
             mock.patch("reims_web.app.ensure_desktop_restored", return_value=True):
            status = tc.get("/api/desktop", headers=headers).json()
            self.assertTrue(status["suspended"])
            res = tc.post("/api/desktop/restore", headers=headers)
            self.assertEqual(res.status_code, 200)
            self.assertTrue(res.json()["restored"])

    def test_restore_desktop_503_without_helper(self):
        from unittest import mock

        tc, headers = self._real_desktop_client()
        with mock.patch("reims_web.app.desktop_vm_mode_status", return_value="unavailable"):
            res = tc.post("/api/desktop/restore", headers=headers)
            self.assertEqual(res.status_code, 503)

    def test_gpus_endpoint(self):
        res = self.tc.get("/api/gpus", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        gpus = res.json()
        self.assertEqual(len(gpus), 2)
        self.assertIn("id_string", gpus[0])

    def test_stats_endpoint(self):
        res = self.tc.get("/api/stats", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        for field in (
            "cpu_percent",
            "ram_percent",
            "ram_used_gb",
            "ram_total_gb",
            "disk_io_mbps",
            "net_mbps",
            "cpu_temp_celsius",
            "gpu_percent",
            "gpu_temp_celsius",
        ):
            self.assertIn(field, data)
        self.assertGreaterEqual(data["cpu_percent"], 0.0)
        self.assertIsNotNone(data["cpu_temp_celsius"])
        self.assertIsNotNone(data["disk_io_mbps"])
        self.assertIsNotNone(data["net_mbps"])

    def test_i18n_endpoint_returns_requested_language(self):
        res = self.tc.get("/api/i18n", params={"lang": "en_US"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["current"], "en_US")
        self.assertEqual(data["translations"]["app.title"], "Reims Desktop")
        self.assertIn("pt_BR", data["supported"])

    def test_i18n_endpoint_defaults_to_host_language_not_browser(self):
        import os
        from unittest import mock

        env = {
            "LANG": "pt_BR.UTF-8",
            "LANGUAGE": "",
            "LC_ALL": "",
            "LC_MESSAGES": "",
            "LC_CTYPE": "",
        }
        # A browser asking for English (or anything else) must not override the
        # Reims host's own language when no explicit ?lang= is requested.
        with mock.patch.dict(os.environ, env):
            res = self.tc.get(
                "/api/i18n", headers={"accept-language": "en-US,en;q=0.9"}
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["system"], "pt_BR")
        self.assertEqual(data["current"], "pt_BR")
        self.assertEqual(data["translations"]["vm.status.running"], "Executando")

    def test_i18n_endpoint_explicit_lang_overrides_host(self):
        import os
        from unittest import mock

        env = {
            "LANG": "pt_BR.UTF-8",
            "LANGUAGE": "",
            "LC_ALL": "",
            "LC_MESSAGES": "",
            "LC_CTYPE": "",
        }
        with mock.patch.dict(os.environ, env):
            res = self.tc.get("/api/i18n", params={"lang": "en_US"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["system"], "pt_BR")
        self.assertEqual(data["current"], "en_US")
        self.assertEqual(data["translations"]["vm.status.running"], "Running")

    def test_i18n_endpoint_does_not_mutate_global_language(self):
        from reims_gui.i18n.translator import Translator

        translator = Translator.get_instance()
        original = translator.current_language
        try:
            self.tc.get("/api/i18n", params={"lang": "en_US"})
            self.assertEqual(translator.current_language, original)
        finally:
            translator.set_language(original)

    def test_i18n_rejects_bad_lang(self):
        res = self.tc.get("/api/i18n", params={"lang": "../etc"})
        self.assertEqual(res.status_code, 422)

    def test_vm_settings_and_maintenance_endpoints(self):
        res = self.tc.get("/api/vms/macOS-Tahoe-Dev/settings", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        for key in (
            "displays",
            "refresh_rate",
            "capture",
            "audio_backend",
            "log_level",
            "mac_address",
            "forwards",
            "stop_timeout_secs",
            "extra_args",
            "shared_folder",
            "extra_env",
        ):
            self.assertIn(key, data)

        patch_res = self.tc.patch(
            "/api/vms/macOS-Tahoe-Dev/settings",
            headers=self.headers,
            json={
                **data,
                "displays": 3,
                "refresh_rate": "60",
                "capture": False,
                "audio_backend": "none",
                "log_level": "debug",
                "mac_address": "52:54:00:aa:bb:cc",
                "forwards": ["tcp:0.0.0.0:1445-:445"],
                "stop_timeout_secs": 30,
                "shared_folder": "/tmp",
                "extra_env": {"REIMS_VGPU_WINDOW": "0"},
            },
        )
        self.assertEqual(patch_res.status_code, 200)
        patched = patch_res.json()
        self.assertEqual(patched["displays"], 3)
        self.assertEqual(patched["refresh_rate"], "60")
        self.assertEqual(patched["forwards"], ["tcp:0.0.0.0:1445-:445"])
        self.assertEqual(patched["shared_folder"], "/tmp")
        self.assertFalse(patched["capture"])
        self.assertEqual(patched["audio_backend"], "none")
        self.assertEqual(patched["extra_env"], {"REIMS_VGPU_WINDOW": "0"})

        self.assertEqual(
            self.tc.post(
                "/api/vms/macOS-Tahoe-Dev/installer",
                headers=self.headers,
                json={"path": "/tmp/BaseSystem.dmg"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.tc.delete("/api/vms/macOS-Tahoe-Dev/installer", headers=self.headers).status_code,
            200,
        )
        self.assertEqual(
            self.tc.post(
                "/api/vms/macOS-Tahoe-Dev/update-opencore",
                headers=self.headers,
                json={"boot_selection": True},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.tc.post("/api/vms/macOS-Tahoe-Dev/report", headers=self.headers).status_code,
            200,
        )
        self.assertEqual(
            self.tc.get("/api/vms/macOS-Tahoe-Dev/logs?serial=true", headers=self.headers).status_code,
            200,
        )

        usb_res = self.tc.get("/api/vms/macOS-Tahoe-Dev/usb", headers=self.headers)
        self.assertEqual(usb_res.status_code, 200)
        self.assertGreaterEqual(len(usb_res.json()), 1)

        disks_res = self.tc.get("/api/vms/macOS-Tahoe-Dev/disks", headers=self.headers)
        self.assertEqual(disks_res.status_code, 200)
        self.assertGreaterEqual(len(disks_res.json()), 1)

        dl_res = self.tc.get("/api/downloads", headers=self.headers)
        self.assertEqual(dl_res.status_code, 200)
        self.assertGreaterEqual(len(dl_res.json()), 1)
        self.assertEqual(
            self.tc.delete(f"/api/downloads/{dl_res.json()[0]['name']}", headers=self.headers).status_code,
            200,
        )

        # Disk resize: stopped VM succeeds, running VM returns 409, shrink returns 422, missing returns 404
        resize_res = self.tc.post(
            "/api/vms/macOS-Sequoia-Test/disk/resize",
            json={"add_gb": 20},
            headers=self.headers,
        )
        self.assertEqual(resize_res.status_code, 200)
        self.assertEqual(resize_res.json()["disk_size_gb"], 100.0)

        shrink_res = self.tc.post(
            "/api/vms/macOS-Sequoia-Test/disk/resize",
            json={"new_size_gb": 50},
            headers=self.headers,
        )
        self.assertEqual(shrink_res.status_code, 422)

        running_res = self.tc.post(
            "/api/vms/macOS-Tahoe-Dev/disk/resize",
            json={"add_gb": 20},
            headers=self.headers,
        )
        self.assertEqual(running_res.status_code, 409)

        missing_res = self.tc.post(
            "/api/vms/No-Such-VM/disk/resize",
            json={"add_gb": 20},
            headers=self.headers,
        )
        self.assertEqual(missing_res.status_code, 404)


@unittest.skipUnless(HAS_FASTAPI, "fastapi/httpx not installed")
class TestVgpuVersionApi(unittest.TestCase):
    def setUp(self):
        self.auth = AuthManager("s3cret")
        self.client = ReimsCtlClient(mock=True)
        self.app = create_app(mock=True, auth_manager=self.auth, client=self.client)
        self.tc = TestClient(self.app)
        res = self.tc.post("/api/login", json={"password": "s3cret"})
        self.headers = {"Authorization": f"Bearer {res.json()['token']}"}

    def test_list_versions_pin_default_and_test(self):
        res = self.tc.get("/api/vgpu/versions", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        ids = [v["id"] for v in res.json()]
        self.assertIn("gg-000f4824-335289fb", ids)

        res = self.tc.post(
            "/api/vms/macOS-Tahoe-Dev/vgpu-version",
            json={"version": "gg-000f4824-335289fb"},
            headers=self.headers,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["version"], "gg-000f4824-335289fb")
        res = self.tc.get("/api/vms/macOS-Tahoe-Dev/vgpu-version", headers=self.headers)
        self.assertEqual(res.json()["version"], "gg-000f4824-335289fb")

        res = self.tc.post(
            "/api/vgpu/default",
            json={"version": "gg-000f4824-335289fb"},
            headers=self.headers,
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            self.tc.get("/api/vgpu/default", headers=self.headers).json()["version"],
            "gg-000f4824-335289fb",
        )

        caps = self.tc.get("/api/vgpu/capabilities", headers=self.headers)
        self.assertEqual(caps.status_code, 200)
        self.assertTrue(caps.json()["supports"]["set_forward"])
        vm_caps = self.tc.get(
            "/api/vms/macOS-Tahoe-Dev/vgpu-capabilities", headers=self.headers
        )
        self.assertEqual(vm_caps.status_code, 200)
        self.assertEqual(vm_caps.json()["version_id"], "system")

        res = self.tc.post(
            "/api/vms/macOS-Tahoe-Dev/vgpu-test",
            json={
                "versions": ["gg-000f4824-335289fb", "system"],
                "boot_wait": 0,
                "pin_best": True,
            },
            headers=self.headers,
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["winner"], "gg-000f4824-335289fb")
        self.assertEqual(len(body["results"]), 2)

    def test_vgpu_endpoints_require_auth(self):
        for path in ("/api/vgpu/versions", "/api/vgpu/default", "/api/vms/x/vgpu-version"):
            self.assertEqual(self.tc.get(path).status_code, 401, path)


@unittest.skipUnless(HAS_FASTAPI, "fastapi/httpx not installed")
class TestWebApiOpenMode(unittest.TestCase):
    """Without a configured password the API is open (local/dev usage)."""

    def setUp(self):
        self.app = create_app(
            mock=True, auth_manager=AuthManager(None), client=ReimsCtlClient(mock=True)
        )
        self.tc = TestClient(self.app)

    def test_open_mode_allows_access_without_token(self):
        res = self.tc.get("/api/vms")
        self.assertEqual(res.status_code, 200)
        vms = res.json()
        self.assertGreaterEqual(len(vms), 1)
        by_name = {vm["name"]: vm for vm in vms}
        self.assertEqual(by_name["macOS-Tahoe-Dev"]["ip_address"], "10.0.2.15 (NAT)")
        self.assertIsNone(by_name["macOS-Sequoia-Test"]["ip_address"])

    def test_auth_status_reports_open(self):
        res = self.tc.get("/api/auth/status")
        self.assertFalse(res.json()["auth_required"])

    def test_static_index_served_at_root(self):
        res = self.tc.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Reims", res.text)

    def test_html_and_api_are_not_cached_but_hashed_assets_are(self):
        import re

        index = self.tc.get("/")
        self.assertEqual(index.headers.get("cache-control"), "no-store")
        self.assertEqual(
            self.tc.get("/api/i18n").headers.get("cache-control"), "no-store"
        )
        match = re.search(r"/assets/index-[A-Za-z0-9_-]+\.js", index.text)
        self.assertIsNotNone(match, "built JS bundle missing from index.html")
        asset = self.tc.get(match.group(0))
        self.assertEqual(asset.status_code, 200)
        self.assertIn("immutable", asset.headers.get("cache-control", ""))


if __name__ == "__main__":
    unittest.main()

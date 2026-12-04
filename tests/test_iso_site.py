"""Testes do deploy do site de ISOs (nginx + Traefik na VPS)."""
from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestIsoSiteDeploy(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.workflow = REPO_ROOT / ".github" / "workflows" / "deploy-isos.yml"
        cls.site_dir = REPO_ROOT / "deploy" / "iso-site"
        cls.scripts_dir = REPO_ROOT / "deploy" / "scripts"

    def test_workflow_uses_vps_and_traefik(self) -> None:
        self.assertTrue(self.workflow.exists(), "deploy-isos.yml ausente")
        content = self.workflow.read_text(encoding="utf-8")

        for expected in (
            "reims-desktop.stageapps.com.br",
            "VPS_SSH_KEY",
            "VPS_PUBLIC_IP",
            "TRAEFIK_API_KEY",
            "register_domain",
            "sync-isos.sh",
            "manifest.json",
            "workflow_run",
        ):
            self.assertIn(expected, content, f"deploy-isos.yml sem '{expected}'")

    def test_deploy_scripts_are_valid_shell(self) -> None:
        for name in ("sync-isos.sh", "traefik-domain-api.sh"):
            script = self.scripts_dir / name
            self.assertTrue(script.exists(), f"{name} ausente")
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"{name}: {res.stderr}")

    def test_sync_keeps_n_isos_and_writes_manifest(self) -> None:
        content = (self.scripts_dir / "sync-isos.sh").read_text(encoding="utf-8")
        for expected in ("KEEP", "manifest.json", "index.html", "sha256sum", "api.github.com"):
            self.assertIn(expected, content, f"sync-isos.sh sem '{expected}'")

    def test_site_scaffolding(self) -> None:
        nginx = self.site_dir / "nginx.conf"
        compose = self.site_dir / "docker-compose.yml"
        self.assertTrue(nginx.exists())
        self.assertTrue(compose.exists())

        nginx_text = nginx.read_text(encoding="utf-8")
        self.assertIn("application/octet-stream", nginx_text)
        self.assertIn("manifest.json", nginx_text)

        compose_text = compose.read_text(encoding="utf-8")
        self.assertIn("nginx:1.27-alpine", compose_text)
        self.assertIn("ISO_SITE_PORT", compose_text)

    def test_iso_site_workflow_is_valid_yaml(self) -> None:
        try:
            import yaml
        except ImportError:  # pragma: no cover - PyYAML vem nas deps de teste
            self.skipTest("PyYAML ausente")
        data = yaml.safe_load(self.workflow.read_text(encoding="utf-8"))
        self.assertIn("jobs", data)
        self.assertIn("publish", data["jobs"])


if __name__ == "__main__":
    unittest.main()

"""Testes do deploy do site de ISOs (nginx + Traefik na VPS)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestIsoSiteDeploy(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.workflow = REPO_ROOT / ".github" / "workflows" / "deploy-isos.yml"
        cls.lubuntu_workflow = REPO_ROOT / ".github" / "workflows" / "build-iso-lubuntu.yml"
        cls.site_dir = REPO_ROOT / "deploy" / "iso-site"
        cls.scripts_dir = REPO_ROOT / "deploy" / "scripts"

    def test_workflow_uses_vps_and_traefik(self) -> None:
        self.assertTrue(self.workflow.exists(), "deploy-isos.yml ausente")
        content = self.workflow.read_text(encoding="utf-8")

        for expected in (
            "reims-desktop.stageapps.com.br",
            "TS_OAUTH_CLIENT_ID",
            "TS_OAUTH_CLIENT_SECRET",
            "tailscale/github-action",
            "prod-deploy",
            "VPS_PUBLIC_IP",
            "TRAEFIK_API_KEY",
            "register_domain",
            "sync-isos.sh",
            "render-iso-site.sh",
            "manifest.json",
            "workflow_run",
        ):
            self.assertIn(expected, content, f"deploy-isos.yml sem '{expected}'")
        self.assertNotIn("VPS_SSH_KEY", content)

    def test_lubuntu_workflow_publishes_to_the_site(self) -> None:
        """O ISO de 2,7 GiB não cabe no Release: precisa ir para a VPS."""
        self.assertTrue(self.lubuntu_workflow.exists(), "build-iso-lubuntu.yml ausente")
        content = self.lubuntu_workflow.read_text(encoding="utf-8")

        for expected in (
            "publish-local-iso.sh",
            "render-iso-site.sh",
            "rsync",
            "MAX_ISO_BYTES",
            "steps.gh_limit.outputs.fits",
            "reims-desktop.stageapps.com.br",
            "TS_OAUTH_CLIENT_ID",
            "TS_OAUTH_CLIENT_SECRET",
            "tailscale/github-action",
            "prod-deploy",
        ):
            self.assertIn(expected, content, f"build-iso-lubuntu.yml sem '{expected}'")
        self.assertNotIn("VPS_SSH_KEY", content)

    def test_deploy_scripts_are_valid_shell(self) -> None:
        for name in (
            "sync-isos.sh",
            "render-iso-site.sh",
            "publish-local-iso.sh",
            "traefik-domain-api.sh",
        ):
            script = self.scripts_dir / name
            self.assertTrue(script.exists(), f"{name} ausente")
            self.assertTrue(script.stat().st_mode & 0o111, f"{name} sem bit de execução")
            res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"{name}: {res.stderr}")

    def test_sync_keeps_n_isos_and_writes_manifest(self) -> None:
        content = (self.scripts_dir / "sync-isos.sh").read_text(encoding="utf-8")
        for expected in ("KEEP", "manifest.json", "sha256sum", "api.github.com", ".github-managed"):
            self.assertIn(expected, content, f"sync-isos.sh sem '{expected}'")
        # Não pode apagar ISOs que o próprio sync não baixou (ex.: o Lubuntu grande).
        self.assertIn("render-iso-site.sh", content)

    def test_site_scaffolding(self) -> None:
        nginx = self.site_dir / "nginx.conf"
        compose = self.site_dir / "docker-compose.yml"
        self.assertTrue(nginx.exists())
        self.assertTrue(compose.exists())

        nginx_text = nginx.read_text(encoding="utf-8")
        self.assertIn("application/octet-stream", nginx_text)
        self.assertIn("manifest.json", nginx_text)
        self.assertIn("deny all", nginx_text)

        compose_text = compose.read_text(encoding="utf-8")
        self.assertIn("nginx:1.27-alpine", compose_text)
        self.assertIn("ISO_SITE_PORT", compose_text)

    def test_workflows_are_valid_yaml(self) -> None:
        try:
            import yaml
        except ImportError:  # pragma: no cover - PyYAML vem nas deps de teste
            self.skipTest("PyYAML ausente")
        data = yaml.safe_load(self.workflow.read_text(encoding="utf-8"))
        self.assertIn("publish", data["jobs"])

        lubuntu = yaml.safe_load(self.lubuntu_workflow.read_text(encoding="utf-8"))
        # O build é o primeiro de três jobs: build -> smoke test -> publish.
        self.assertIn("build-iso", lubuntu["jobs"])
        self.assertIn("install-smoke", lubuntu["jobs"])
        self.assertIn("publish", lubuntu["jobs"])


@unittest.skipUnless(sys.platform.startswith("linux"), "scripts usam stat/date do GNU")
class TestIsoSiteScripts(unittest.TestCase):
    """Executa render/publish de verdade (só em Linux, como o CI/VPS)."""

    scripts_dir = REPO_ROOT / "deploy" / "scripts"

    def _run(self, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [*args],
            capture_output=True,
            text=True,
            env={**__import__("os").environ, **(env or {})},
        )

    def test_render_builds_the_manifest_from_metas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            iso = dest / "reims-os-24.04-amd64-0.2.0.iso"
            iso.write_bytes(b"x" * 4096)
            iso.with_name(iso.name + ".meta").write_text(
                "version=0.2.0\nflavor=minimal\nname=Reims Desktop 0.2.0\n"
                "published_at=2026-12-02T08:59:47Z\nsource=github\n",
                encoding="utf-8",
            )

            res = self._run("bash", str(self.scripts_dir / "render-iso-site.sh"), str(dest))
            self.assertEqual(res.returncode, 0, res.stderr)

            manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["isos"]), 1)
            entry = manifest["isos"][0]
            self.assertEqual(entry["version"], "0.2.0")
            self.assertEqual(entry["flavor"], "minimal")
            self.assertEqual(entry["label"], "Reims Desktop 0.2.0")
            self.assertEqual(entry["url"], "/reims-os-24.04-amd64-0.2.0.iso")
            self.assertEqual(entry["size"], 4096)
            self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")

            sidecar = (dest / "reims-os-24.04-amd64-0.2.0.iso.sha256").read_text(encoding="utf-8")
            self.assertIn(entry["sha256"], sidecar)
            self.assertIn("reims-os-24.04-amd64-0.2.0.iso", sidecar)
            index = (dest / "index.html").read_text(encoding="utf-8")
            self.assertIn("Reims Desktop 0.2.0", index)
            # O label vem depois do sha256 na linha TSV: sem o 7º campo ele
            # vazava para dentro do checksum exibido (e o link ficava sem nome).
            self.assertNotIn("\t", index)
            self.assertIn(f'<code>{entry["sha256"]}</code>', index)
            self.assertIn("github.com/joaosantiag0/reims-desktop/releases", index)

    def test_publish_local_iso_renames_and_prunes_previous(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / ".incoming").mkdir()
            new_iso = dest / ".incoming" / "reims-os-lubuntu-24.04-amd64.iso"
            new_iso.write_bytes(b"lubuntu" * 512)
            # versão local anterior, de outro flavor, não pode ser apagada
            keep = dest / "reims-os-24.04-amd64-0.1.0.iso"
            keep.write_bytes(b"minimal")
            keep.with_name(keep.name + ".meta").write_text(
                "version=0.1.0\nflavor=minimal\nname=x\nsource=local\n", encoding="utf-8"
            )
            old = dest / "reims-os-lubuntu-24.04-amd64-0.2.0.iso"
            old.write_bytes(b"old")
            old.with_name(old.name + ".meta").write_text(
                "version=0.2.0\nflavor=lubuntu\nname=x\nsource=local\n", encoding="utf-8"
            )

            res = self._run(
                "bash",
                str(self.scripts_dir / "publish-local-iso.sh"),
                str(new_iso),
                "v0.3.0",
                "lubuntu",
                env={"REIMS_ISO_DIR": str(dest)},
            )
            self.assertEqual(res.returncode, 0, res.stderr)

            published = dest / "reims-os-lubuntu-24.04-amd64-0.3.0.iso"
            self.assertTrue(published.exists(), "ISO não foi renomeada com a versão")
            self.assertTrue(published.with_name(published.name + ".sha256").exists())
            meta = published.with_name(published.name + ".meta").read_text(encoding="utf-8")
            self.assertIn("version=0.3.0", meta)
            self.assertIn("source=local", meta)

            self.assertFalse(old.exists(), "versão local antiga do mesmo flavor não foi removida")
            self.assertTrue(keep.exists(), "ISO de outro flavor foi removida por engano")

            manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
            versions = {(e["version"], e["flavor"]) for e in manifest["isos"]}
            self.assertIn(("0.3.0", "lubuntu"), versions)
            self.assertIn(("0.1.0", "minimal"), versions)
            self.assertNotIn(("0.2.0", "lubuntu"), versions)


if __name__ == "__main__":
    unittest.main()

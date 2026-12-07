"""Contract tests for the install-verification pipeline and the promotion lock.

These pin the two things the user asked for, because both are easy to weaken
later without any visible symptom until a broken ISO ships again:

1. A real installation is tested (offline, empty disk, then boot the installed
   disk) and a failure blocks publication.
2. main is only reachable through nightly, and a tag only publishes when its
   commit went through nightly and its ISO installed.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

sys.path.insert(0, str(REPO_ROOT / "scripts"))


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _text(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def _runs(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job.get("steps", []))


def _triggers(doc: dict) -> dict:
    # PyYAML lê a chave `on:` como booleano True.
    return doc.get("on", doc.get(True, {}))


class TestInstallSmokeWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = _load("test-install.yml")
        cls.text = _text("test-install.yml")
        cls.job = cls.doc["jobs"]["install-smoke"]

    def test_is_reusable_and_manually_dispatchable(self):
        triggers = _triggers(self.doc)
        self.assertIn("workflow_call", triggers)
        self.assertIn("workflow_dispatch", triggers)

    def test_validates_iso_before_booting_it(self):
        runs = _runs(self.job)
        self.assertIn("install_smoke_test.py", runs)
        # O harness valida tamanho/SHA256/El Torito antes de qualquer VM.
        self.assertIn("--iso", runs)

    def test_runs_a_real_vm_with_uefi(self):
        runs = _runs(self.job)
        self.assertIn("qemu-system-x86", runs)
        self.assertIn("ovmf", runs)
        self.assertIn("xorriso", runs)

    def test_requires_kvm_and_fails_instead_of_silently_using_tcg(self):
        runs = _runs(self.job)
        self.assertIn("/dev/kvm", runs)
        self.assertIn("99-kvm4all.rules", runs)
        self.assertIn("--accel kvm", runs)

    def test_uploads_the_serial_logs_even_on_failure(self):
        logs = next(s for s in self.job["steps"] if "upload-artifact" in s.get("uses", ""))
        self.assertEqual(logs["if"], "always()")
        self.assertIn("install-serial.log", logs["with"]["path"])
        self.assertIn("verify-serial.log", logs["with"]["path"])

    def test_publishes_a_consumable_success_marker(self):
        marker_steps = [s for s in self.job["steps"] if "install-smoke-passed" in s.get("run", "")]
        self.assertTrue(marker_steps, "o gate de publicação depende do marcador")
        upload = next(
            s for s in self.job["steps"]
            if "upload-artifact" in s.get("uses", "")
            and "install-smoke-passed" in str(s.get("with", {}).get("path", ""))
        )
        self.assertEqual(upload["if"], "success()")


class TestIsoPublishIsGated(unittest.TestCase):
    """Uma falha no smoke test deve impedir site e Release."""

    @classmethod
    def setUpClass(cls):
        cls.doc = _load("build-iso-lubuntu.yml")

    def test_publish_depends_on_the_smoke_test(self):
        needs = self.doc["jobs"]["publish"]["needs"]
        self.assertIn("install-smoke", needs)
        self.assertIn("build-iso", needs)

    def test_smoke_test_uses_the_iso_that_was_just_built(self):
        smoke = self.doc["jobs"]["install-smoke"]
        self.assertEqual(smoke["uses"], "./.github/workflows/test-install.yml")
        self.assertEqual(smoke["with"]["iso_artifact"], "reims-os-lubuntu-iso")
        # Precisa rodar depois do build (consome o artifact dele).
        self.assertEqual(smoke["needs"], "build-iso")

    def test_building_the_iso_produces_the_artifact_the_gate_consumes(self):
        build = self.doc["jobs"]["build-iso"]
        upload = next(s for s in build["steps"] if "upload-artifact" in s.get("uses", ""))
        self.assertEqual(upload["with"]["name"], "reims-os-lubuntu-iso")

    def test_publish_rechecks_the_checksum_of_the_tested_file(self):
        runs = _runs(self.doc["jobs"]["publish"])
        self.assertIn("sha256sum -c", runs)

    def test_nightly_builds_and_tests_but_does_not_publish(self):
        """O site é produção: nightly valida, não publica."""
        branches = _triggers(self.doc)["push"].get("branches") or []
        self.assertIn("nightly", branches)
        self.assertEqual(
            self.doc["jobs"]["publish"]["if"], "github.ref != 'refs/heads/nightly'"
        )

    def test_deploy_isos_ignores_the_nightly_build(self):
        deploy = _load("deploy-isos.yml")
        self.assertIn("head_branch", deploy["jobs"]["publish"]["if"])
        self.assertIn("nightly", deploy["jobs"]["publish"]["if"])


class TestRemasterFailsWithoutGrubModules(unittest.TestCase):
    def test_remaster_exits_when_efi_modules_are_missing(self):
        """Aviso virou erro: nunca publicar um ISO que só instala com rede."""
        text = (REPO_ROOT / "iso-builder" / "scripts" / "remaster_iso.sh").read_text(
            encoding="utf-8"
        )
        marker = "ausente no rootfs do ISO"
        self.assertIn(marker, text)
        tail = text[text.index(marker):]
        self.assertIn("exit 1", tail.split("# Restaura resolv.conf")[0])


class TestIsoBuilderTestsRunInCi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = _load("ci.yml")
        cls.text = _text("ci.yml")

    def test_required_job_runs_the_remaster_suite(self):
        runs = _runs(self.doc["jobs"]["test-and-package"])
        self.assertIn("discover -s iso-builder/tests", runs)

    def test_required_job_is_still_named_for_the_branch_protection(self):
        self.assertIn("test-and-package", self.doc["jobs"])


class TestPromotionWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = _load("promote.yml")
        cls.job = cls.doc["jobs"]["verify-promotion"]
        cls.text = _text("promote.yml")

    def test_triggers_on_pr_to_main_and_manual_dispatch(self):
        triggers = _triggers(self.doc)
        self.assertEqual(triggers["pull_request"]["branches"], ["main"])
        self.assertIn("workflow_dispatch", triggers)

    def test_rejects_prs_that_bypass_nightly(self):
        reject = next(s for s in self.job["steps"] if s.get("name", "").startswith("Reject"))
        self.assertIn("'nightly'", reject["if"])
        self.assertIn("exit 1", reject["run"])

    def test_job_runs_for_every_pr_so_a_skip_cannot_unblock(self):
        # Um job "skipped" não reprova o PR: a recusa precisa ser um step que
        # roda e falha, não um `if` no job.
        self.assertNotIn("if", self.job)

    def test_calls_the_promotion_gate(self):
        runs = _runs(self.job)
        self.assertIn("promotion_gate.py promotion", runs)

    def test_blocked_promotion_explains_the_fix(self):
        runs = _runs(self.job)
        self.assertIn("Promoção bloqueada", runs)
        self.assertIn("feature/* -> development -> nightly -> main", runs)


class TestContributingManualSteps(unittest.TestCase):
    """A lista de passos manuais precisa continuar correta.

    Duas armadilhas já apareceram aqui e ambas quebrariam a proteção da branch
    sem sintoma visível: exigir `verify-release-path` em PRs (ele só roda em
    tag) e exigir `install-smoke` sem o prefixo do workflow reutilizável.
    """

    @classmethod
    def setUpClass(cls):
        cls.text = (REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")

    def test_lists_the_three_required_checks(self):
        for check in ("test-and-package", "verify-promotion", "install-smoke"):
            self.assertIn(check, self.text)

    def test_does_not_require_the_tag_only_gate_on_main(self):
        self.assertIn("Do **not** require `verify-release-path` here", self.text)

    def test_documents_the_reusable_workflow_check_prefix(self):
        self.assertIn("install-smoke / install-smoke", self.text)
        self.assertIn("<caller job> / <called job>", self.text)

    def test_approvals_are_zero_for_a_solo_maintainer(self):
        self.assertIn("Required approvals: **0**", self.text)

    def test_describes_the_iso_files_as_present_but_not_activated(self):
        # A frase antiga dizia "not enabled in production", que é falsa para a
        # ISO: os arquivos vão para a imagem. O que vale é "not activated".
        self.assertNotIn("Nothing in that path is copied into", self.text)
        self.assertIn("not activated in a\nnormal installation", self.text)


class TestReleaseGateWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = _load("release.yml")
        cls.gate = cls.doc["jobs"]["verify-release-path"]

    def test_gate_resolves_the_tag_commit_not_the_branch_sha(self):
        runs = _runs(self.gate)
        self.assertIn("git rev-parse HEAD", runs)
        self.assertNotIn("--commit \"${GITHUB_SHA}\"", runs)

    def test_gate_requires_main_and_nightly(self):
        runs = _runs(self.gate)
        self.assertIn("promotion_gate.py release", runs)

    def test_gate_requires_the_iso_to_have_installed(self):
        runs = _runs(self.gate)
        self.assertIn("smoke_validated_on_nightly", runs)


if __name__ == "__main__":
    unittest.main()

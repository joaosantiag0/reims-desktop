"""Guards the branch model: main = production, nightly = rolling, development = tests-only.

Branch master is gone. CI triggers on main + nightly + development (tests-only),
release/publishing workflows trigger on main + nightly, the nightly channel must
never publish to the stable APT root, and stable releases must not be produced from nightly.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

sys.path.insert(0, str(REPO_ROOT / "scripts"))
import check_published_apt as chk  # noqa: E402

RETIRED_BRANCHES = ("master",)


def _workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _triggers(doc: dict) -> dict:
    # PyYAML lê a chave `on:` como booleano True.
    return doc.get("on", doc.get(True, {}))


def _branch_filters(doc: dict) -> list[str]:
    """Every branch name referenced by push/pull_request triggers."""
    branches: list[str] = []
    triggers = _triggers(doc)
    for event in ("push", "pull_request"):
        block = triggers.get(event) or {}
        branches.extend(block.get("branches") or [])
    return branches


class TestNoRetiredBranches(unittest.TestCase):

    def test_no_workflow_references_master_or_development(self):
        offenders: list[str] = []
        for path in sorted(WORKFLOWS.glob("*.yml")):
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
            for branch in _branch_filters(doc):
                if branch in RETIRED_BRANCHES:
                    offenders.append(f"{path.name}: {branch}")
        self.assertEqual(offenders, [], "retired branches still referenced")


class TestBranchTriggers(unittest.TestCase):

    def test_ci_runs_on_main_and_nightly(self):
        branches = set(_branch_filters(_workflow("ci.yml")))
        self.assertEqual(branches, {"main", "nightly", "development"})

    def test_flasher_runs_on_main_and_nightly(self):
        branches = set(_branch_filters(_workflow("build-flasher.yml")))
        self.assertEqual(branches, {"main", "nightly"})

    def test_apt_repo_publishes_from_main_and_nightly(self):
        doc = _workflow("apt-repo.yml")
        self.assertEqual(set(_triggers(doc)["push"]["branches"]), {"main", "nightly"})


class TestNightlyRunsOnSchedule(unittest.TestCase):
    """The nightly cron fires from `main`, not from `nightly`.

    `schedule` always uses the repository's default branch as the event ref, and
    the default is `main`. Gating on `github.ref == 'refs/heads/nightly'` made
    every scheduled run end as "skipped" (run 47855359327), so the daily nightly
    simply did not exist — only the push to `nightly` ran.
    """

    @classmethod
    def setUpClass(cls):
        cls.doc = _workflow("nightly.yml")
        cls.job = cls.doc["jobs"]["nightly"]
        cls.nightly_text = (WORKFLOWS / "nightly.yml").read_text(encoding="utf-8")

    def test_schedule_trigger_still_exists(self):
        self.assertIn("schedule", _triggers(self.doc))

    def test_job_gate_admits_the_schedule_event(self):
        condition = self.job["if"]
        self.assertIn("github.event_name == 'schedule'", condition)
        # A push from `nightly` is still accepted.
        self.assertIn("github.ref == 'refs/heads/nightly'", condition)

    def test_work_is_checked_out_from_nightly_not_the_event_ref(self):
        checkout = next(
            step for step in self.job["steps"]
            if str(step.get("uses", "")).startswith("actions/checkout")
        )
        self.assertEqual(checkout["with"]["ref"], "nightly")

    def test_release_tag_targets_the_checked_out_commit(self):
        """On `schedule`, github.sha/github.ref_name belong to main.

        The `nightly-build` tag and the pre-release body must point at the HEAD
        the checkout brought (the nightly), otherwise the nightly Release would
        publish main's packages.
        """
        resolve = next(
            step for step in self.job["steps"] if step.get("id") == "target"
        )
        self.assertIn("git rev-parse HEAD", resolve["run"])

        tag_step = next(
            step for step in self.job["steps"]
            if "refs/tags/nightly-build" in str(step.get("run", ""))
        )
        self.assertIn("${{ steps.target.outputs.sha }}", tag_step["run"])
        self.assertNotIn("$GITHUB_SHA", tag_step["run"])

        release = next(
            step for step in self.job["steps"]
            if "action-gh-release" in str(step.get("uses", ""))
        )
        self.assertIn("${{ steps.target.outputs.sha }}", release["with"]["body"])
        self.assertNotIn("${{ github.sha }}", release["with"]["body"])


class TestNightlyChannelIsolation(unittest.TestCase):
    """Nightly must publish under /nightly, never over the stable root."""

    @classmethod
    def setUpClass(cls):
        cls.apt_text = (WORKFLOWS / "apt-repo.yml").read_text(encoding="utf-8")
        cls.nightly_text = (WORKFLOWS / "nightly.yml").read_text(encoding="utf-8")

    def test_apt_workflow_uses_destination_dir(self):
        self.assertIn("destination_dir:", self.apt_text)
        self.assertIn("PUBLISH_DIR", self.apt_text)

    def test_nightly_dir_is_a_subpath_of_stable(self):
        self.assertIn('PUBLISH_DIR=nightly', self.apt_text)
        # Raiz para stable: PUBLISH_DIR vazio, não "." (destination_dir "." não
        # é equivalente à raiz para keep_files).
        self.assertIn('echo "PUBLISH_DIR="', self.apt_text)

    def test_nightly_deploy_empties_only_its_own_subdir(self):
        # `empty_dest_dir` não é um input de peaceiris/actions-gh-pages@v4 (o
        # GitHub ignora inputs desconhecidos em silêncio, então o nightly
        # acumulava pool/debs antigos). O input real é `keep_files`: com
        # destination_dir ele roda `git rm -r '*'` dentro da subpasta, e na
        # raiz (keep_files=true) preserva /nightly.
        deploy = next(
            step
            for step in yaml.safe_load(self.apt_text)["jobs"]["build-and-deploy-apt"]["steps"]
            if "actions-gh-pages" in str(step.get("uses", ""))
        )
        inputs = deploy["with"]
        self.assertNotIn("empty_dest_dir", inputs, "input inexistente no @v4 (era ignorado)")
        self.assertEqual(inputs["keep_files"], "${{ env.IS_NIGHTLY != 'true' }}")

    def test_concurrency_is_per_channel(self):
        # Um grupo compartilhado deixaria um push no nightly cancelar o publish
        # de produção (observado: run da main cancelado em 4s).
        self.assertIn("group: apt-repo-publish-${{ github.ref_name }}", self.apt_text)

    def test_nightly_version_uses_nightly_prefix(self):
        # apt-repo.yml derives the base version from the latest vX.Y.Z tag and
        # sets the channel prefix (+build on stable, +nightly on nightly).
        self.assertIn('prefix="nightly"', self.apt_text)
        self.assertIn('prefix="build"', self.apt_text)
        self.assertIn(
            'REIMS_VERSION="$(python3 scripts/resolve_version.py --channel "${prefix}")"',
            self.apt_text,
        )

    def test_verify_uses_channel_url(self):
        # O verify-publicado aponta para o canal certo: raiz para stable,
        # .../nightly para o nightly (montado por concatenação no script).
        self.assertIn('base_url="${base_url}/nightly"', self.apt_text)
        self.assertIn('base_url="https://joaosantiag0.github.io/reims-desktop"', self.apt_text)
        self.assertIn('--base-url "${base_url}"', self.apt_text)

    def test_nightly_release_is_prerelease_and_not_latest(self):
        doc = yaml.safe_load(self.nightly_text)
        step = next(
            s for s in doc["jobs"]["nightly"]["steps"]
            if "action-gh-release" in str(s.get("uses", ""))
        )
        self.assertTrue(step["with"]["prerelease"])
        self.assertFalse(step["with"]["make_latest"])

    def test_nightly_release_tag_does_not_collide_with_the_branch(self):
        """Uma tag `nightly` colide com a branch homônima no `git push`.

        `git push origin refs/tags/nightly` falha com "dst refspec nightly
        matches more than one"; a release usa `nightly-build` como tag.
        """
        self.assertIn("refs/tags/nightly-build", self.nightly_text)
        self.assertIn("tag_name: nightly-build", self.nightly_text)
        self.assertNotIn("refs/tags/nightly\n", self.nightly_text)

    def test_nightly_does_not_attach_vgpu_or_publish_root(self):
        self.assertNotIn("reims-vgpu_*.deb", self.nightly_text)
        self.assertNotIn("publish_dir", self.nightly_text)


class TestStableReleaseGuard(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.doc = _workflow("release.yml")
        cls.release_text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")

    def test_release_is_gated_on_main_or_tags(self):
        """A release só existe para main/tags; a checagem fica no job de gate.

        O `if` saiu do job de build: o primeiro job agora é o gate de caminho
        (verify-release-path), que carrega a condição. O contrato continua o
        mesmo — nightly nunca publica estável.
        """
        condition = self.doc["jobs"]["verify-release-path"]["if"]
        self.assertIn("refs/heads/main", condition)
        self.assertIn("refs/tags/v", condition)
        self.assertNotIn("nightly", condition)

    def test_build_job_depends_on_the_path_gate(self):
        self.assertEqual(
            self.doc["jobs"]["build-and-release"]["needs"], "verify-release-path"
        )

    def test_release_rejects_tags_outside_the_promotion_path(self):
        """development -> nightly -> main -> tag, checado antes de artefatos."""
        gate_job = self.doc["jobs"]["verify-release-path"]
        runs = "\n".join(step.get("run", "") for step in gate_job["steps"])
        self.assertIn("promotion_gate.py release", runs)
        self.assertNotIn("smoke_validated_on_nightly", runs)

    def test_release_workflow_has_no_branch_push_trigger(self):
        push = _triggers(_workflow("release.yml")).get("push") or {}
        # Só tags: um push em nightly nunca gera Release estável.
        self.assertNotIn("branches", push)
        self.assertEqual(push.get("tags"), ["v*"])


class TestReadmeMatchesBranchModel(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    def test_readme_documents_main_and_nightly(self):
        self.assertIn("**`main`**", self.text)
        self.assertIn("**`nightly`**", self.text)

    def test_readme_says_master_retired_and_development_is_staging(self):
        # `development` NÃO está aposentado: é o estágio de integração do fluxo
        # feature/* -> development -> nightly -> main. Só `master` foi retirado.
        self.assertIn("`master` is retired", self.text)
        self.assertIn("`development` is a staging branch", self.text)
        self.assertNotIn("`master` and `development` were retired", self.text)

    def test_readme_no_longer_tells_users_to_use_development(self):
        self.assertNotIn("--branch development", self.text)
        self.assertNotIn("`development`/`main`/`master`", self.text)

    def test_readme_documents_nightly_apt_path(self):
        self.assertIn("/nightly", self.text)


class TestCIFanOut(unittest.TestCase):
    """O CI separa o check rápido do build caro (e não constrói duas vezes).

    Regressões que estes testes travam:
      * o job exigido pela proteção da main precisa continuar existindo com o
        mesmo nome (`test-and-package`);
      * o build completo não pode voltar para dentro do job de testes (ele
        reconstruía os .deb depois de os testes já terem construído tudo);
      * o build não pode rodar em `development`.
    """

    @classmethod
    def setUpClass(cls):
        cls.doc = _workflow("ci.yml")
        cls.text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        cls.jobs = cls.doc["jobs"]

    def test_required_status_check_job_still_exists(self):
        # required_status_checks da main exige o contexto "test-and-package".
        self.assertIn("test-and-package", self.jobs)

    def test_fast_job_runs_unit_suites_and_no_build(self):
        steps = self.jobs["test-and-package"]["steps"]
        runs = "\n".join(s.get("run", "") for s in steps)
        for suite in (
            "discover -s tests -p",
            "cd reims-gui",
            "discover -s reims-web/tests",
        ):
            self.assertIn(suite, runs)
        self.assertNotIn("build_all.sh", runs, "o build saiu do job de testes rápidos")

    def test_packaging_job_builds_once_and_is_path_filtered(self):
        packaging = self.jobs["packaging"]
        self.assertEqual(packaging["if"], "needs.changes.outputs.packaging == 'true'")
        runs = "\n".join(s.get("run", "") for s in packaging["steps"])
        self.assertEqual(runs.count("build_all.sh"), 1)
        self.assertIn("build_all.sh --mock", runs, "CI não pode compilar o upstream")

    def test_packaging_job_skips_build_on_development(self):
        steps = self.jobs["packaging"]["steps"]
        build = next(s for s in steps if "build_all.sh" in s.get("run", ""))
        self.assertIn("development", build["if"])

    def test_path_filter_covers_what_lands_in_a_deb_or_iso(self):
        filters = self.jobs["changes"]["steps"][-1]["with"]["filters"]
        for area in ("packaging/**", "iso-builder/**", "reims-gui/**", "reims-web/**", "scripts/**"):
            self.assertIn(f"- '{area}'", filters)

    def test_superseded_runs_are_cancelled(self):
        concurrency = self.doc["concurrency"]
        self.assertEqual(concurrency["group"], "ci-${{ github.workflow }}-${{ github.ref }}")
        self.assertTrue(concurrency["cancel-in-progress"])

    def test_changes_job_uses_a_blobless_history(self):
        # fetch-depth 0 num repo com ~270 MB de pack levaria o clone inteiro
        # para dentro do job de detecção; o filtro só precisa das árvores.
        checkout = self.jobs["changes"]["steps"][0]
        self.assertEqual(checkout["with"]["filter"], "blob:none")
        self.assertEqual(checkout["with"]["fetch-depth"], 0)


class TestPackagingTestsDoNotBuildUpstream(unittest.TestCase):
    """Os testes de empacotamento nunca devem disparar o build real do upstream."""

    def test_build_all_invocations_use_mock(self):
        text = (REPO_ROOT / "packaging" / "tests" / "test_packaging.py").read_text(encoding="utf-8")
        self.assertIn('"build_all.sh"), "--mock"', text)
        self.assertNotIn('cmd = [str(self.scripts_dir / "build_all.sh")]', text)

    def test_build_reims_binaries_mock_is_honoured(self):
        text = (REPO_ROOT / "packaging" / "scripts" / "build_reims_binaries.sh").read_text(encoding="utf-8")
        self.assertIn("--mock|--stable|--simulated)", text)


class TestLubuntuIsoWorkflow(unittest.TestCase):
    """O único workflow de ISO é o remaster do Lubuntu.

    O build minimal (debootstrap) foi removido: `build_iso.sh` e
    `build-iso.yml` não existem mais. O remaster embute o reims-vgpu
    simulado (`--mock`) de propósito — o stack real tem ~1,5 GB e o
    firstboot do sistema instalado baixa o pacote real da Release.
    """

    def test_minimal_iso_workflow_is_gone(self):
        self.assertFalse((WORKFLOWS / "build-iso.yml").exists())

    def test_lubuntu_workflow_builds_and_slims_the_remaster(self):
        text = (WORKFLOWS / "build-iso-lubuntu.yml").read_text(encoding="utf-8")
        self.assertIn("remaster_iso.sh", text)
        self.assertIn("slim_iso.sh", text)
        self.assertIn("build_all.sh --mock", text)
        self.assertIn("verify_iso_commit.sh", text)

    def test_iso_packages_are_versioned_above_the_published_apt_repo(self):
        """First boot must not replace newer ISO packages with older APT ones.

        Both build-iso-lubuntu.yml and apt-repo.yml resolve the latest vX.Y.Z
        release tag via scripts/resolve_version.py and emit
        <base>+build.<UTC>+<sha>.
        """
        text = (WORKFLOWS / "build-iso-lubuntu.yml").read_text(encoding="utf-8")
        version_line = 'REIMS_VERSION="$(python3 scripts/resolve_version.py --channel build)"'
        self.assertIn(version_line, text)
        self.assertLess(
            text.index(version_line),
            text.index("build_all.sh --mock"),
            "REIMS_VERSION must be exported before build_all.sh",
        )
        apt = (WORKFLOWS / "apt-repo.yml").read_text(encoding="utf-8")
        self.assertIn('prefix="build"', apt)
        self.assertIn(
            'REIMS_VERSION="$(python3 scripts/resolve_version.py --channel "${prefix}")"',
            apt,
        )
        self.assertIn("fetch-depth: 0", apt)
        nightly = (WORKFLOWS / "nightly.yml").read_text(encoding="utf-8")
        self.assertIn('resolve_version.py --channel nightly', nightly)
        self.assertIn("fetch-depth: 0", nightly)
        upstream = (WORKFLOWS / "build-upstream-vgpu.yml").read_text(encoding="utf-8")
        self.assertIn('resolve_version.py --channel upstream', upstream)
        self.assertIn("fetch-depth: 0", upstream)


class TestReleaseWorkflowCompleteness(unittest.TestCase):
    """O release roda os mesmos testes do CI, então precisa das mesmas deps."""

    @classmethod
    def setUpClass(cls):
        cls.release_text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        cls.ci_text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")

    def test_release_installs_every_requirement_file_the_tests_need(self):
        # test_branch_model imports PyYAML, que vem por uvicorn[standard] em
        # reims-web/requirements.txt; sem ele o release falhava no import.
        for req in ("reims-gui/requirements.txt", "reims-web/requirements.txt"):
            self.assertIn(req, self.release_text, f"release.yml must install {req}")

    def test_release_lists_the_same_packages_as_ci(self):
        # reims-web estava de fora: a release saía sem esse .deb.
        for pkg in ("dist/reims-core_*.deb", "dist/reims-gui_*.deb", "dist/reims-web_*.deb"):
            self.assertIn(pkg, self.release_text, f"release.yml must attach {pkg}")

    def test_release_derives_version_from_the_tag(self):
        self.assertIn('REIMS_VERSION="${tag#v}"', self.release_text)
        self.assertNotIn("Version: 0.1.0", self.release_text)

    def test_release_uses_the_resolved_tag_not_ref_name(self):
        """Em dispatch, github.ref_name é a branch: a tag vem de steps.ref."""
        self.assertIn("id: ref", self.release_text)
        self.assertIn('tag=${GITHUB_REF#refs/tags/}', self.release_text)
        self.assertIn("tag_name: ${{ steps.ref.outputs.tag }}", self.release_text)
        self.assertNotIn("github.ref_name || inputs.tag_name", self.release_text)


class TestBuildAllCleansDist(unittest.TestCase):
    """build_all.sh precisa limpar dist/ para não vazar .deb antigos.

    Os globs da Release (dist/reims-*_*.deb) anexaram pacotes 0.1.0 junto com
    os 0.1.3 da v0.1.3 quando dist/ vinha de um build anterior.
    """

    @classmethod
    def setUpClass(cls):
        cls.text = (REPO_ROOT / "packaging" / "scripts" / "build_all.sh").read_text(encoding="utf-8")

    def test_build_all_removes_stale_debs(self):
        self.assertIn('rm -f "${DIST_DIR}"/reims-*.deb', self.text)

    def test_cleanup_runs_before_compiling(self):
        cleanup = self.text.index('rm -f "${DIST_DIR}"/reims-*.deb')
        first_build = self.text.index('build_core_deb.sh')
        self.assertLess(cleanup, first_build)


class TestNightlyVersionFormat(unittest.TestCase):
    """O checker precisa aceitar e auditar a versão nightly."""

    def test_nightly_version_is_parsed(self):
        version = f"0.1.0+nightly.20261130120000+{chk_commit()}"
        self.assertEqual(chk.version_commit(version), chk_commit())

    def test_nightly_version_passes_evaluate(self):
        commit = chk_commit()
        version = f"0.1.0+nightly.20261130120000+{commit}"
        versions = {name: version for name in chk.EXPECTED_PACKAGES}
        ok, problems = chk.evaluate(versions, commit, {"REIMS_COMMIT": commit})
        self.assertTrue(ok, problems)

    def test_malformed_nightly_version_rejected(self):
        self.assertIsNone(chk.version_commit("0.1.0+nightly.notatimestamp"))


def chk_commit() -> str:
    return "abcdef123456"


if __name__ == "__main__":
    unittest.main()

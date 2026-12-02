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
        # O nightly limpa apenas a própria subpasta (pool/debs antigos não
        # acumulam). A raiz preserva /nightly via checkout do gh-pages que o
        # peaceiris faz quando destination_dir não é usado.
        self.assertIn("empty_dest_dir: ${{ env.IS_NIGHTLY == 'true' }}", self.apt_text)

    def test_concurrency_is_per_channel(self):
        # Um grupo compartilhado deixaria um push no nightly cancelar o publish
        # de produção (observado: run da main cancelado em 4s).
        self.assertIn("group: apt-repo-publish-${{ github.ref_name }}", self.apt_text)

    def test_nightly_version_uses_nightly_prefix(self):
        # O apt-repo.yml precisa montar 0.1.0+nightly.<ts>+<sha> no canal
        # nightly (o README e o checker dependem desse prefixo).
        self.assertIn('prefix="nightly"', self.apt_text)
        self.assertIn('prefix="build"', self.apt_text)
        self.assertIn('REIMS_VERSION="0.1.0+${prefix}.', self.apt_text)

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

    def test_release_only_from_main_or_tags(self):
        doc = _workflow("release.yml")
        condition = doc["jobs"]["build-and-release"]["if"]
        self.assertIn("refs/heads/main", condition)
        self.assertIn("refs/tags/v", condition)
        self.assertNotIn("nightly", condition)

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

    def test_readme_says_master_and_development_retired(self):
        self.assertIn("`master` and `development` were retired", self.text)

    def test_readme_no_longer_tells_users_to_use_development(self):
        self.assertNotIn("--branch development", self.text)
        self.assertNotIn("`development`/`main`/`master`", self.text)

    def test_readme_documents_nightly_apt_path(self):
        self.assertIn("/nightly", self.text)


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

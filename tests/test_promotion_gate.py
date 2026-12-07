"""Tests for the release/promotion gate (scripts/promotion_gate.py).

The gate is what stops a stable release from being cut from a commit that never
went through nightly or never installed. A regression here would silently
reopen the hole that let 0.4.0 ship an ISO that could not install offline, so
the rules are pinned precisely.
"""
from __future__ import annotations

import sys
import unittest
from unittest import mock
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import promotion_gate as gate  # noqa: E402

OK = gate.Fact(True, "ok")
NO = gate.Fact(False, "não")


class TestDecisionRendering(unittest.TestCase):
    """O log precisa distinguir o que passou do que bloqueou.

    Antes, toda linha saía com prefixo "OK", inclusive as falhas — o relatório
    real da promoção imprimia "OK a ISO não passou no smoke test", que é o
    oposto do que aconteceu.
    """

    def test_blockers_are_rendered_as_fail(self):
        d = gate.Decision(ok=False, reasons=["passou"], blockers=["não passou"])
        text = d.render("x")
        self.assertIn("OK   passou", text)
        self.assertIn("FAIL não passou", text)
        self.assertNotIn("OK   não passou", text)

    def test_promotion_blocker_text_is_a_fail_line(self):
        d = gate.evaluate_promotion(
            nightly_head="abc",
            nightly_run=gate.Fact(True, "ok"),
            install_smoke=gate.Fact(False, "nenhum run"),
        )
        self.assertFalse(d.ok)
        self.assertTrue(all(not b.startswith("OK") for b in d.blockers))
        self.assertIn("FAIL", d.render("x"))


class TestReleaseGate(unittest.TestCase):
    def _evaluate(self, **overrides):
        kwargs = dict(
            tag_commit="abc123",
            is_ancestor_of_main=OK,
            in_nightly_history=OK,
            install_smoke=OK,
        )
        kwargs.update(overrides)
        return gate.evaluate_release(**kwargs)

    def test_path_development_nightly_main_tag_passes(self):
        d = self._evaluate()
        self.assertTrue(d.ok, d.render("x"))

    def test_tag_not_on_main_blocks(self):
        d = self._evaluate(is_ancestor_of_main=NO)
        self.assertFalse(d.ok)
        self.assertTrue(any("ancestral da main" in r for r in d.blockers))

    def test_tag_that_skipped_nightly_blocks(self):
        """The core requirement: main is only reachable through nightly."""
        d = self._evaluate(in_nightly_history=gate.Fact(False, "não está na história do nightly"))
        self.assertFalse(d.ok)
        self.assertTrue(any("nightly" in r for r in d.blockers))

    def test_tag_without_install_smoke_blocks(self):
        d = self._evaluate(install_smoke=gate.Fact(False, "nenhum run"))
        self.assertFalse(d.ok)
        self.assertTrue(any("smoke test" in r for r in d.blockers))

    def test_stale_nightly_blocks(self):
        d = self._evaluate(nightly_age_hours=200.0, max_age_hours=72)
        self.assertFalse(d.ok)
        self.assertTrue(any("200" in r for r in d.blockers))

    def test_one_blocker_is_enough_to_fail(self):
        d = self._evaluate(is_ancestor_of_main=OK, in_nightly_history=NO,
                           install_smoke=NO)
        self.assertFalse(d.ok)

    def test_blocked_decision_mentions_the_required_path(self):
        text = self._evaluate(is_ancestor_of_main=NO).render("release")
        self.assertIn("development -> nightly -> main -> tag v* -> release", text)


class TestPromotionGate(unittest.TestCase):
    def _evaluate(self, **overrides):
        kwargs = dict(nightly_head="abc123", nightly_run=OK, install_smoke=OK)
        kwargs.update(overrides)
        return gate.evaluate_promotion(**kwargs)

    def test_healthy_nightly_can_be_promoted(self):
        d = self._evaluate(ahead_of_main=gate.Fact(True, "3 commit(s)"))
        self.assertTrue(d.ok, d.render("x"))

    def test_failed_nightly_run_blocks_promotion(self):
        d = self._evaluate(nightly_run=gate.Fact(False, "último run falhou"))
        self.assertFalse(d.ok)
        self.assertTrue(any("run bem-sucedido" in r for r in d.blockers))

    def test_missing_install_smoke_blocks_promotion(self):
        d = self._evaluate(install_smoke=gate.Fact(False, "nunca rodou"))
        self.assertFalse(d.ok)
        self.assertTrue(any("smoke test" in r for r in d.blockers))

    def test_old_nightly_blocks_promotion(self):
        d = self._evaluate(nightly_age_hours=100.0, max_age_hours=72)
        self.assertFalse(d.ok)
        self.assertTrue(any("100" in r for r in d.blockers))

    def test_old_smoke_test_blocks_promotion(self):
        d = self._evaluate(smoke_age_hours=100.0, max_age_hours=72)
        self.assertFalse(d.ok)

    def test_nothing_to_promote_is_a_warning_not_a_failure(self):
        d = self._evaluate(ahead_of_main=gate.Fact(False, "0 commit(s)"))
        self.assertTrue(d.ok)
        self.assertTrue(any("nada novo" in w for w in d.warnings))


class TestFreshness(unittest.TestCase):
    def _now(self):
        return datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)

    def test_recent_timestamp_is_fresh(self):
        created = (self._now() - timedelta(hours=3)).isoformat().replace("+00:00", "Z")
        fresh, age = gate.is_fresh(created, 72, now=self._now())
        self.assertTrue(fresh)
        self.assertAlmostEqual(age, 3.0, delta=0.1)

    def test_old_timestamp_is_stale(self):
        created = (self._now() - timedelta(hours=100)).isoformat().replace("+00:00", "Z")
        fresh, age = gate.is_fresh(created, 72, now=self._now())
        self.assertFalse(fresh)
        self.assertGreater(age, 72)

    def test_garbage_timestamp_is_never_fresh(self):
        fresh, age = gate.is_fresh("não-é-uma-data", 72, now=self._now())
        self.assertFalse(fresh)
        self.assertEqual(age, float("inf"))

    def test_naive_timestamp_is_treated_as_utc(self):
        fresh, _ = gate.is_fresh("2026-12-06T09:00:00", 72, now=self._now())
        self.assertTrue(fresh)


class TestRunSelection(unittest.TestCase):
    def test_latest_successful_ignores_failures_and_cancellations(self):
        runs = [
            {"conclusion": "failure", "head_sha": "a", "created_at": "x", "id": 1},
            {"conclusion": "cancelled", "head_sha": "a", "created_at": "x", "id": 2},
            {"conclusion": "success", "head_sha": "a", "created_at": "x", "id": 3},
        ]
        self.assertEqual(gate.latest_successful(runs)["id"], 3)

    def test_latest_successful_filters_by_sha(self):
        runs = [
            {"conclusion": "success", "head_sha": "bbb", "created_at": "x", "id": 1},
            {"conclusion": "success", "head_sha": "aaa", "created_at": "x", "id": 2},
        ]
        self.assertEqual(gate.latest_successful(runs, sha="aaa")["id"], 2)

    def test_no_success_returns_none(self):
        runs = [{"conclusion": "failure", "head_sha": "a", "created_at": "x", "id": 1}]
        self.assertIsNone(gate.latest_successful(runs))


class TestRunResolution(unittest.TestCase):
    """As funções que falam com git/gh, com subprocess simulado."""

    def test_git_is_ancestor_true(self):
        with mock.patch.object(gate, "_run", return_value=_cp(0)):
            self.assertTrue(gate.git_is_ancestor("abc", "main").ok)

    def test_git_is_ancestor_false(self):
        with mock.patch.object(gate, "_run", side_effect=[_cp(0), _cp(1)]):
            fact = gate.git_is_ancestor("abc", "main")
        self.assertFalse(fact.ok)
        self.assertIn("não está na história", fact.detail)

    def test_git_fetch_failure_is_reported(self):
        with mock.patch.object(gate, "_run", return_value=_cp(128, stderr="boom")):
            fact = gate.git_is_ancestor("abc", "main")
        self.assertFalse(fact.ok)
        self.assertIn("boom", fact.detail)

    def test_gh_runs_tolerates_missing_workflow(self):
        with mock.patch.object(gate, "_run", return_value=_cp(1)):
            self.assertEqual(gate.gh_runs("Não Existe"), [])

    def test_gh_runs_parses_the_json(self):
        runs = [{"id": 1}]
        with mock.patch.object(gate, "_run", side_effect=[
            _cp(0, stdout="42\n"),
            _cp(0, stdout=json.dumps(runs)),
        ]):
            self.assertEqual(gate.gh_runs("Nightly"), runs)

    def test_gh_runs_survives_invalid_json(self):
        with mock.patch.object(gate, "_run", side_effect=[
            _cp(0, stdout="42\n"),
            _cp(0, stdout="{not json"),
        ]):
            self.assertEqual(gate.gh_runs("Nightly"), [])

    def test_smoke_passed_for_commit_requires_success_and_sha(self):
        runs = [{"conclusion": "success", "head_sha": "abc", "created_at": _recent(), "id": 7}]
        artifacts = [{"name": gate.SMOKE_MARKER_ARTIFACT, "expired": False}]
        with mock.patch.object(gate, "gh_runs", side_effect=lambda wf, **k: runs if "smoke" in wf.lower() else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=artifacts):
            self.assertTrue(gate.smoke_passed_for_commit("abc", 72).ok)
            self.assertFalse(gate.smoke_passed_for_commit("def", 72).ok)

    def test_green_run_without_the_marker_is_not_evidence(self):
        """`conclusion: success` sozinho não prova que o smoke rodou.

        Um run pode concluir verde sem que o passo de teste tenha executado
        (por exemplo, um `if:` que o pulou). O marcador só é publicado em
        `success()` do job de teste.
        """
        runs = [{"conclusion": "success", "head_sha": "abc", "created_at": _recent(), "id": 7}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: runs if "smoke" in wf.lower() else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=[]):
            self.assertFalse(gate.smoke_passed_for_commit("abc", 72).ok)

    def test_smoke_is_found_inside_the_iso_build_run(self):
        """Reusable workflows não têm run próprio: o job vive no run chamador.

        E o nome do job na API NÃO é o nome escrito no workflow: o GitHub
        prefixa com o job chamador ("install-smoke / install-smoke"). Comparar
        com igualdade encontrava nada e bloqueava toda release.
        """
        iso_runs = [{"id": 55, "head_sha": "abc", "created_at": _recent(), "conclusion": "success"}]
        jobs = [
            {"name": "build-iso", "conclusion": "success"},
            {"name": "install-smoke / install-smoke", "conclusion": "success"},
            {"name": "install-smoke / publish", "conclusion": "skipped"},
        ]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: iso_runs if "ISO" in wf else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=jobs), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=[]):
            fact = gate.smoke_passed_for_commit("abc", 72)
        self.assertTrue(fact.ok, fact.detail)
        self.assertIn("install-smoke", fact.detail)

    def test_bare_job_name_still_matches_for_dispatch(self):
        """Sem chamador (dispatch) o nome vem sem prefixo."""
        iso_runs = [{"id": 55, "head_sha": "abc", "created_at": _recent(), "conclusion": "success"}]
        jobs = [{"name": "install-smoke", "conclusion": "success"}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: iso_runs if "ISO" in wf else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=jobs), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=[]):
            self.assertTrue(gate.smoke_passed_for_commit("abc", 72).ok)

    def test_prefixed_job_of_another_job_does_not_match(self):
        """`build-iso / install-smoke` não é o job do smoke test."""
        self.assertFalse(gate.job_name_matches("build-iso / publish", "install-smoke"))
        self.assertFalse(gate.job_name_matches("install-smoke / publish", "install-smoke"))
        self.assertTrue(gate.job_name_matches("install-smoke / install-smoke", "install-smoke"))
        self.assertTrue(gate.job_name_matches("install-smoke", "install-smoke"))
        self.assertFalse(gate.job_name_matches("", "install-smoke"))

    def test_no_bare_equality_against_a_reusable_job_name(self):
        """Trava o bug: comparar o nome do job do workflow reutilizável com ==.

        O GitHub reporta o job como "<caller job> / <called job>", então uma
        igualdade contra o nome escrito em test-install.yml nunca casa e a
        evidência some silenciosamente em todo run real.
        """
        source = (REPO_ROOT / "scripts" / "promotion_gate.py").read_text(encoding="utf-8")
        self.assertNotIn('job.get("name") == "install-smoke"', source)
        self.assertIn("job_name_matches", source)

    def test_marker_artifact_is_the_primary_evidence(self):
        """A evidência preferida é o artefato, que não depende de nenhum nome."""
        source = (REPO_ROOT / "scripts" / "promotion_gate.py").read_text(encoding="utf-8")
        self.assertIn("smoke_artifact_for_run", source)
        self.assertEqual(gate.SMOKE_MARKER_ARTIFACT, "install-smoke-passed")

    def test_success_marker_artifact_is_name_independent_evidence(self):
        """O artefato sobrevive a qualquer renomeação de job."""
        iso_runs = [{"id": 55, "head_sha": "abc", "created_at": _recent(), "conclusion": "success"}]
        artifacts = [{"name": gate.SMOKE_MARKER_ARTIFACT, "expired": False}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: iso_runs if "ISO" in wf else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=artifacts):
            fact = gate.smoke_passed_for_commit("abc", 72)
        self.assertTrue(fact.ok, fact.detail)
        self.assertIn("artefato", fact.detail)

    def test_expired_marker_artifact_is_not_evidence(self):
        iso_runs = [{"id": 55, "head_sha": "abc", "created_at": _recent(), "conclusion": "success"}]
        artifacts = [{"name": gate.SMOKE_MARKER_ARTIFACT, "expired": True}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: iso_runs if "ISO" in wf else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=artifacts):
            self.assertFalse(gate.smoke_passed_for_commit("abc", 72).ok)

    def test_similar_artifact_name_is_not_the_marker(self):
        iso_runs = [{"id": 55, "head_sha": "abc", "created_at": _recent(), "conclusion": "success"}]
        artifacts = [{"name": "install-smoke-passed-bak", "expired": False}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: iso_runs if "ISO" in wf else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=artifacts):
            self.assertFalse(gate.smoke_passed_for_commit("abc", 72).ok)

    def test_failed_smoke_job_inside_the_run_is_not_evidence(self):
        iso_runs = [{"id": 55, "head_sha": "abc", "created_at": _recent(), "conclusion": "failure"}]
        jobs = [{"name": "install-smoke", "conclusion": "failure"}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: iso_runs if "ISO" in wf else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=jobs):
            self.assertFalse(gate.smoke_passed_for_commit("abc", 72).ok)

    def test_smoke_for_another_commit_is_ignored(self):
        iso_runs = [{"id": 55, "head_sha": "other", "created_at": _recent(), "conclusion": "success"}]
        jobs = [{"name": "install-smoke", "conclusion": "success"}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: iso_runs if "ISO" in wf else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=jobs):
            self.assertFalse(gate.smoke_passed_for_commit("abc", 72).ok)

    def test_smoke_evidence_reports_the_age_without_string_parsing(self):
        """A idade vem do timestamp, não do texto da mensagem."""
        runs = [{"conclusion": "success", "head_sha": "abc",
                 "created_at": "2020-01-01T00:00:00Z", "id": 7}]
        artifacts = [{"name": gate.SMOKE_MARKER_ARTIFACT, "expired": False}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: runs if "smoke" in wf.lower() else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=artifacts):
            fact, age = gate.smoke_evidence_for_commit("abc", 72, 0.0)
        self.assertFalse(fact.ok)
        self.assertGreater(age, 72)


    def test_smoke_evidence_falls_back_to_the_known_age(self):
        # Sem nenhuma evidência, a idade do nightly é a informação útil.
        with mock.patch.object(gate, "gh_runs", return_value=[]), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=[]):
            fact, age = gate.smoke_evidence_for_commit("abc", 72, 12.5)
        self.assertFalse(fact.ok)
        self.assertEqual(age, 12.5)

    def test_old_smoke_run_is_not_evidence(self):
        runs = [{"conclusion": "success", "head_sha": "abc",
                 "created_at": "2020-01-01T00:00:00Z", "id": 7}]
        artifacts = [{"name": gate.SMOKE_MARKER_ARTIFACT, "expired": False}]
        with mock.patch.object(gate, "gh_runs",
                               side_effect=lambda wf, **k: runs if "smoke" in wf.lower() else []), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "gh_run_artifacts", return_value=artifacts):
            fact = gate.smoke_passed_for_commit("abc", 72)
        self.assertFalse(fact.ok)
        self.assertIn(">", fact.detail)

    def test_nightly_validated_requires_the_commit_in_its_history(self):
        runs = [{"conclusion": "success", "head_sha": "nightlyhead",
                 "created_at": _recent(), "id": 9}]
        with mock.patch.object(gate, "gh_runs", return_value=runs), \
             mock.patch.object(gate, "_is_ancestor", return_value=True):
            fact, age = gate.nightly_validated("abc", 72)
        self.assertTrue(fact.ok)
        self.assertIsNotNone(age)

    def test_nightly_validated_rejects_commits_outside_the_run(self):
        runs = [{"conclusion": "success", "head_sha": "nightlyhead",
                 "created_at": _recent(), "id": 9}]
        with mock.patch.object(gate, "gh_runs", return_value=runs), \
             mock.patch.object(gate, "_is_ancestor", return_value=False):
            fact, _ = gate.nightly_validated("abc", 72)
        self.assertFalse(fact.ok)

    def test_no_successful_nightly_at_all(self):
        with mock.patch.object(gate, "gh_runs", return_value=[]):
            fact, age = gate.nightly_validated("abc", 72)
        self.assertFalse(fact.ok)
        self.assertIsNone(age)

    def test_smoke_validated_on_nightly_accepts_the_head_run(self):
        nightly = [{"conclusion": "success", "head_sha": "head", "created_at": _recent(), "id": 1}]
        iso = [{"conclusion": "success", "head_sha": "head", "created_at": _recent(), "id": 2}]
        jobs = [{"name": "install-smoke", "conclusion": "success"}]

        def fake_runs(workflow, **kwargs):
            return iso if "ISO" in workflow else nightly

        with mock.patch.object(gate, "gh_runs", side_effect=fake_runs), \
             mock.patch.object(gate, "gh_run_jobs", return_value=jobs), \
             mock.patch.object(gate, "_is_ancestor", return_value=True):
            self.assertTrue(gate.smoke_validated_on_nightly("abc", 72).ok)

    def test_smoke_validated_on_nightly_blocks_when_the_iso_failed(self):
        nightly = [{"conclusion": "success", "head_sha": "head", "created_at": _recent(), "id": 1}]

        def fake_runs(workflow, **kwargs):
            return [] if "ISO" in workflow or "smoke" in workflow.lower() else nightly

        with mock.patch.object(gate, "gh_runs", side_effect=fake_runs), \
             mock.patch.object(gate, "gh_run_jobs", return_value=[]), \
             mock.patch.object(gate, "_is_ancestor", return_value=True):
            fact = gate.smoke_validated_on_nightly("abc", 72)
        self.assertFalse(fact.ok)
        self.assertIn("smoke", fact.detail)

    def test_commit_without_any_nightly_is_not_evidence(self):
        with mock.patch.object(gate, "gh_runs", return_value=[]):
            self.assertFalse(gate.smoke_validated_on_nightly("abc", 72).ok)


def _cp(returncode: int, stdout: str = "", stderr: str = "") -> gate.subprocess.CompletedProcess:
    return gate.subprocess.CompletedProcess(args=[], returncode=returncode,
                                            stdout=stdout, stderr=stderr)


def _recent() -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")


class TestCli(unittest.TestCase):
    def test_parser_defaults(self):
        args = gate.build_parser().parse_args(["release", "--tag", "v1.0.0", "--commit", "abc"])
        self.assertEqual(args.max_age_hours, 72)
        self.assertEqual(args.command, "release")

    def test_release_subcommand_requires_commit(self):
        with self.assertRaises(SystemExit):
            gate.build_parser().parse_args(["release", "--tag", "v1.0.0"])


if __name__ == "__main__":
    unittest.main()

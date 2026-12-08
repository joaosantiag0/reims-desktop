"""Tests for the release/promotion gate (scripts/promotion_gate.py).

The gate is what stops a stable release from being cut from a commit that never
went through nightly. A regression here would silently reopen that hole, so the
rules are pinned precisely.

The install smoke test is deliberately NOT part of this gate: it is a manual,
optional workflow, so requiring its evidence would block every promotion.
"""
from __future__ import annotations

import sys
import unittest
from unittest import mock
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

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
            nightly_run=gate.Fact(False, "nenhum run"),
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

    def test_stale_nightly_blocks(self):
        d = self._evaluate(nightly_age_hours=200.0, max_age_hours=72)
        self.assertFalse(d.ok)
        self.assertTrue(any("200" in r for r in d.blockers))

    def test_one_blocker_is_enough_to_fail(self):
        d = self._evaluate(is_ancestor_of_main=OK, in_nightly_history=NO)
        self.assertFalse(d.ok)

    def test_blocked_decision_mentions_the_required_path(self):
        text = self._evaluate(is_ancestor_of_main=NO).render("release")
        self.assertIn("development -> nightly -> main -> tag v* -> release", text)


class TestPromotionGate(unittest.TestCase):
    def _evaluate(self, **overrides):
        kwargs = dict(nightly_head="abc123", nightly_run=OK)
        kwargs.update(overrides)
        return gate.evaluate_promotion(**kwargs)

    def test_healthy_nightly_can_be_promoted(self):
        d = self._evaluate(ahead_of_main=gate.Fact(True, "3 commit(s)"))
        self.assertTrue(d.ok, d.render("x"))

    def test_failed_nightly_run_blocks_promotion(self):
        d = self._evaluate(nightly_run=gate.Fact(False, "último run falhou"))
        self.assertFalse(d.ok)
        self.assertTrue(any("run bem-sucedido" in r for r in d.blockers))

    def test_old_nightly_blocks_promotion(self):
        d = self._evaluate(nightly_age_hours=100.0, max_age_hours=72)
        self.assertFalse(d.ok)
        self.assertTrue(any("100" in r for r in d.blockers))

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


class TestTheSmokeTestIsNotAGate(unittest.TestCase):
    """O install smoke test virou opcional: exigi-lo travaria toda promoção.

    O workflow continua existindo para disparo manual, mas nem a promoção nem o
    release podem depender de evidência dele — nada roda o smoke
    automaticamente para produzi-la.
    """

    @classmethod
    def setUpClass(cls):
        cls.source = (REPO_ROOT / "scripts" / "promotion_gate.py").read_text(encoding="utf-8")

    def test_the_gate_has_no_smoke_lookup_left(self):
        for removed in (
            "smoke_validated_on_nightly",
            "smoke_evidence_for_commit",
            "smoke_passed_for_commit",
            "SMOKE_MARKER_ARTIFACT",
            "install-smoke",
        ):
            self.assertNotIn(removed, self.source)

    def test_evaluate_functions_do_not_take_smoke_facts(self):
        import inspect
        self.assertNotIn("install_smoke", inspect.signature(gate.evaluate_release).parameters)
        self.assertNotIn("install_smoke", inspect.signature(gate.evaluate_promotion).parameters)

    def test_the_smoke_workflow_is_still_dispatchable(self):
        doc = yaml.safe_load(
            (REPO_ROOT / ".github" / "workflows" / "test-install.yml").read_text(encoding="utf-8")
        )
        triggers = doc.get("on", doc.get(True, {}))
        self.assertIn("workflow_dispatch", triggers)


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

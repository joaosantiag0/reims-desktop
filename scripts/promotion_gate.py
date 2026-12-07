#!/usr/bin/env python3
"""Promotion gate: prove a commit went development -> nightly -> main -> tag.

Why
---
Tags used to be cut from anywhere: ``release.yml`` would happily build a stable
release from a commit that never ran on ``nightly`` and never passed an install
test. That is how an ISO that could not install offline shipped as 0.4.0.

Rules encoded here
------------------
A tag ``v*`` may publish only when all of these hold:

1. the tagged commit is an ancestor of ``main`` (production);
2. the tagged commit already passed ``nightly`` (it is an ancestor of the head
   commit of a recent, successful ``nightly`` run), i.e. it went through the
   rolling channel first;
3. the ISO published for that commit passed the install smoke test.

A ``nightly -> main`` promotion may happen only when the head of ``nightly`` has
fresh, successful ``nightly`` and install-smoke runs.

The decision logic is pure (``evaluate_*``) so it can be unit tested without
network or GitHub: the CLI resolves facts with ``git``/``gh`` and the tests feed
the functions directly.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable

DEFAULT_MAX_AGE_HOURS = 72
NIGHTLY_WORKFLOW = "Reims Desktop Nightly"
INSTALL_SMOKE_WORKFLOW = "Install smoke test (ISO)"
BUILD_ISO_WORKFLOW = "Build Reims Desktop ISO (Lubuntu remaster)"
# Artefato publicado (somente em sucesso) pelo test-install.yml. É a evidência
# que não depende do nome do job, que muda quando o workflow é reutilizável.
SMOKE_MARKER_ARTIFACT = "install-smoke-passed"


@dataclass
class Fact:
    """A resolved piece of evidence, with the reason it could not be resolved."""

    ok: bool
    detail: str


@dataclass
class Decision:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def render(self, title: str) -> str:
        lines = [f"=== {title} ==="]
        for r in self.reasons:
            lines.append(f"OK   {r}")
        for b in self.blockers:
            lines.append(f"FAIL {b}")
        for w in self.warnings:
            lines.append(f"WARN {w}")
        if not self.ok:
            lines.append("")
            lines.append("BLOQUEADO: a promoção/publicação não pode continuar.")
            lines.append(
                "Caminho exigido: feature/* -> development -> nightly -> main -> tag v* -> release"
            )
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Pure decision logic
# --------------------------------------------------------------------------- #

def evaluate_release(
    *,
    tag_commit: str,
    is_ancestor_of_main: Fact,
    in_nightly_history: Fact,
    install_smoke: Fact,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    nightly_age_hours: float | None = None,
) -> Decision:
    """Decide whether a ``v*`` tag may publish.

    ``in_nightly_history`` must already encode "the tag commit is contained in
    the history that a recent successful nightly run validated".
    """
    d = Decision(ok=True)

    if is_ancestor_of_main.ok:
        d.reasons.append(f"commit {tag_commit} é ancestral da main")
    else:
        d.ok = False
        d.blockers.append(
            f"commit {tag_commit} NÃO é ancestral da main ({is_ancestor_of_main.detail})"
        )

    if in_nightly_history.ok:
        d.reasons.append(f"commit {tag_commit} passou pelo nightly ({in_nightly_history.detail})")
    else:
        d.ok = False
        d.blockers.append(
            f"commit {tag_commit} não passou por um nightly recente e bem-sucedido "
            f"({in_nightly_history.detail})"
        )

    if nightly_age_hours is not None and nightly_age_hours > max_age_hours:
        d.ok = False
        d.blockers.append(
            f"o nightly que validou este commit tem {nightly_age_hours:.1f}h "
            f"(limite {max_age_hours}h): rode o nightly novamente"
        )

    # A execução do smoke test é evidência SEPARADA da do nightly: uma ISO pode
    # ter sido construída num nightly que ficou verde nos testes unitários e
    # mesmo assim não instalar (foi o bug do 0.4.0).
    if install_smoke.ok:
        d.reasons.append(f"a ISO validada no nightly instalou offline ({install_smoke.detail})")
    else:
        d.ok = False
        d.blockers.append(
            f"a ISO do nightly que contém este commit não passou no smoke test "
            f"de instalação ({install_smoke.detail})"
        )

    return d


def evaluate_promotion(
    *,
    nightly_head: str,
    nightly_run: Fact,
    install_smoke: Fact,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    nightly_age_hours: float | None = None,
    smoke_age_hours: float | None = None,
    ahead_of_main: Fact | None = None,
) -> Decision:
    """Decide whether ``nightly`` may be merged into ``main``."""
    d = Decision(ok=True)

    if nightly_run.ok:
        d.reasons.append(f"nightly @ {nightly_head} tem run bem-sucedido ({nightly_run.detail})")
    else:
        d.ok = False
        d.blockers.append(
            f"nightly @ {nightly_head} não tem run bem-sucedido ({nightly_run.detail})"
        )

    if nightly_age_hours is not None and nightly_age_hours > max_age_hours:
        d.ok = False
        d.blockers.append(
            f"o último nightly bem-sucedido tem {nightly_age_hours:.1f}h "
            f"(limite {max_age_hours}h): rode o nightly novamente"
        )

    if install_smoke.ok:
        d.reasons.append(f"a ISO do nightly passou no smoke test ({install_smoke.detail})")
    else:
        d.ok = False
        d.blockers.append(
            f"a ISO do nightly não passou no smoke test de instalação ({install_smoke.detail})"
        )

    if smoke_age_hours is not None and smoke_age_hours > max_age_hours:
        d.ok = False
        d.blockers.append(
            f"o último smoke test de instalação tem {smoke_age_hours:.1f}h "
            f"(limite {max_age_hours}h)"
        )

    if ahead_of_main is not None:
        if ahead_of_main.ok:
            d.reasons.append(f"nightly tem commits à frente da main ({ahead_of_main.detail})")
        else:
            d.warnings.append(
                f"nightly não tem nada novo para promover ({ahead_of_main.detail})"
            )

    return d


def is_fresh(created_at: str, max_age_hours: int, now: datetime | None = None) -> tuple[bool, float]:
    """Parse a GitHub timestamp and report (fresh?, age in hours)."""
    text = created_at.strip().replace("Z", "+00:00")
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return False, float("inf")
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    age = (now - when).total_seconds() / 3600.0
    return age <= max_age_hours, age


# --------------------------------------------------------------------------- #
# Fact resolution (git / gh)
# --------------------------------------------------------------------------- #

def _run(cmd: Iterable[str], *, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, check=check)


def _is_ancestor(ancestor: str, descendant: str) -> bool:
    """merge-base --is-ancestor, buscando o objeto quando ele não existe local.

    O head do nightly que vem da API pode estar à frente da main e não existir
    no clone (mesmo com fetch-depth 0, que só traz o histórico do ref que foi
    feito checkout). Sem isso, `merge-base` falharia com "unknown revision" e
    bloquearia uma release legítima.
    """
    res = _run(["git", "merge-base", "--is-ancestor", ancestor, descendant])
    if res.returncode in (0, 1):
        return res.returncode == 0
    # Código 128: objeto ausente. Busca o commit e tenta de novo.
    if _run(["git", "fetch", "--no-tags", "--quiet", "origin", descendant]).returncode != 0:
        return False
    return _run(["git", "merge-base", "--is-ancestor", ancestor, descendant]).returncode == 0


def git_is_ancestor(ancestor: str, descendant_ref: str, remote: str = "origin") -> Fact:
    fetch = _run(["git", "fetch", "--no-tags", remote, descendant_ref])
    if fetch.returncode != 0:
        return Fact(False, f"git fetch {remote} {descendant_ref} falhou: {fetch.stderr.strip()}")
    res = _run(["git", "merge-base", "--is-ancestor", ancestor, "FETCH_HEAD"])
    if res.returncode == 0:
        return Fact(True, f"{ancestor[:12]} é ancestral de {remote}/{descendant_ref}")
    if res.returncode == 1:
        return Fact(False, f"{ancestor[:12]} não está na história de {remote}/{descendant_ref}")
    return Fact(False, f"merge-base falhou: {res.stderr.strip()}")


def gh_runs(workflow: str, *, branch: str | None = None, sha: str | None = None,
            limit: int = 30) -> list[dict]:
    cmd = [
        "gh", "api",
        f"/repos/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/workflows",
        "--paginate",
        "-q", f".workflows[] | select(.name == \"{workflow}\") | .id",
    ]
    res = _run(cmd)
    if res.returncode != 0 or not res.stdout.strip():
        return []
    workflow_id = res.stdout.split()[0]
    query = f"/repos/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/workflows/{workflow_id}/runs?per_page={limit}"
    if branch:
        query += f"&branch={branch}"
    res = _run(["gh", "api", query, "-q", ".workflow_runs"])
    if res.returncode != 0:
        return []
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError:
        return []


def gh_run_jobs(run_id: int) -> list[dict]:
    """Jobs of a workflow run (name + conclusion)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    res = _run([
        "gh", "api",
        f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100",
        "-q", ".jobs",
    ])
    if res.returncode != 0:
        return []
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError:
        return []


def gh_run_artifacts(run_id: int) -> list[dict]:
    """Artifacts attached to a workflow run."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    res = _run([
        "gh", "api",
        f"/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100",
        "-q", ".artifacts",
    ])
    if res.returncode != 0:
        return []
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError:
        return []


def job_name_matches(name: str, expected: str) -> bool:
    """Does a job name from the API refer to ``expected``?

    A job defined in a **reusable workflow** is not reported under its bare
    name. GitHub prefixes it with the calling job: a job ``install-smoke`` in
    ``test-install.yml``, called from ``build-iso-lubuntu.yml``, shows up as
    ``install-smoke / install-smoke`` (caller / called). Comparing with ``==``
    therefore matches nothing, forever, on every real run — the failure is
    silent because the lookup only decides whether evidence exists.

    Compare the last segment instead, and keep accepting the bare name for the
    dispatch case (where the workflow runs on its own and has no prefix).
    """
    if not name:
        return False
    return name.rsplit(" / ", 1)[-1].strip() == expected


def smoke_artifact_for_run(run_id: int, marker: str = SMOKE_MARKER_ARTIFACT) -> dict | None:
    """The success marker artifact published by test-install.yml, if any.

    This is the name-independent proof that the smoke test passed: the workflow
    only uploads it on ``success()``, so its presence cannot be faked by a job
    that was skipped or cancelled.
    """
    for artifact in gh_run_artifacts(run_id):
        if artifact.get("name") == marker and not artifact.get("expired", False):
            return artifact
    return None


def latest_successful(runs: list[dict], sha: str | None = None) -> dict | None:
    for run in runs:
        if run.get("conclusion") != "success":
            continue
        if sha and run.get("head_sha") != sha:
            continue
        return run
    return None


def smoke_passed_for_commit(sha: str, max_age_hours: int) -> Fact:
    """Look for a successful install-smoke job that tested this exact commit.

    ``test-install.yml`` is a *reusable* workflow: when it is called from
    ``build-iso-lubuntu.yml`` it does not produce a run of its own — the job and
    its conclusion live inside the caller's run. So the evidence is searched in
    two places:

    1. jobs named ``install-smoke`` inside runs of the ISO build workflow (the
       normal path, called with ``uses:``);
    2. runs of ``test-install.yml`` itself (manual ``workflow_dispatch``).
    """
    fact, _ = smoke_evidence_for_commit(sha, max_age_hours, 0)
    return fact


def smoke_evidence_for_commit(sha: str, max_age_hours: int, age_floor: float) -> tuple[Fact, float]:
    """Like :func:`smoke_passed_for_commit`, also returning the age in hours.

    ``age_floor`` is the age the caller already knows about (the nightly that
    contained this commit), so a run lookup that finds nothing still reports a
    meaningful age instead of ``inf``.
    """
    evidence: list[tuple[str, dict]] = []

    for run in gh_runs(BUILD_ISO_WORKFLOW, limit=30):
        if run.get("head_sha") != sha:
            continue

        # 1. O marcador de artefato é a prova independente do nome do job: só é
        #    publicado em `success()` pelo test-install.yml.
        if smoke_artifact_for_run(run["id"]) is not None:
            evidence.append((f"artefato {SMOKE_MARKER_ARTIFACT} do run {run['id']}", run))
            continue

        # 2. Fallback pelo job. O nome na API é "caller / called" quando o
        #    workflow é reutilizável, então comparar o nome exato nunca casaria.
        for job in gh_run_jobs(run["id"]):
            if job_name_matches(job.get("name", ""), "install-smoke") \
                    and job.get("conclusion") == "success":
                evidence.append((f"job install-smoke do run {run['id']}", run))
                break

    for run in gh_runs(INSTALL_SMOKE_WORKFLOW, limit=50):
        # Dispatch direto do test-install.yml: não há caller, então o run é do
        # próprio workflow. Ainda assim exigimos o marcador (ou o job), porque
        # `conclusion: success` sozinho não prova que o smoke rodou — um run
        # pode concluir verde sem que o passo de teste tenha sido executado.
        if run.get("head_sha") != sha or run.get("conclusion") != "success":
            continue
        if smoke_artifact_for_run(run["id"]) is not None:
            evidence.append((f"run {run['id']}", run))
            continue
        for job in gh_run_jobs(run["id"]):
            if job_name_matches(job.get("name", ""), "install-smoke") \
                    and job.get("conclusion") == "success":
                evidence.append((f"run {run['id']}", run))
                break

    if not evidence:
        return (
            Fact(
                False,
                f"nenhum smoke test de instalação bem-sucedido para {sha[:12]} "
                f"(workflow '{INSTALL_SMOKE_WORKFLOW}')",
            ),
            age_floor,
        )

    for label, run in evidence:
        fresh, age = is_fresh(run["created_at"], max_age_hours)
        if fresh:
            return Fact(True, f"{label} concluído em {run['created_at']}"), age
    _, age = is_fresh(evidence[0][1]["created_at"], max_age_hours)
    return (
        Fact(False, f"o smoke test de {sha[:12]} tem {age:.0f}h (> {max_age_hours}h)"),
        age,
    )


def smoke_validated_on_nightly(sha: str, max_age_hours: int) -> Fact:
    """Did the nightly that contains ``sha`` pass the install smoke test?

    This is the non-circular evidence for a tag. Requiring a smoke run for the
    tagged commit itself would deadlock: the ISO for a tag is only built *after*
    the tag is pushed, so a tag could never satisfy it. What can be proven
    before publishing is that the commit reached a nightly head, and that the
    ISO built for that nightly head installed successfully.

    ``build-iso-lubuntu.yml`` builds and smoke-tests the ISO on every push to
    ``nightly`` (it does not publish it), so this evidence normally exists.
    """
    runs = gh_runs(NIGHTLY_WORKFLOW, branch="nightly", limit=50)
    candidates = [
        r for r in runs
        if r.get("conclusion") == "success"
        and _is_ancestor(sha, r["head_sha"])
    ]
    if not candidates:
        return Fact(
            False,
            f"{sha[:12]} não está na história de nenhum nightly bem-sucedido",
        )
    for run in candidates:
        fresh, age = is_fresh(run["created_at"], max_age_hours)
        if not fresh:
            continue
        head = run["head_sha"]
        smoke = smoke_passed_for_commit(head, max_age_hours)
        if smoke.ok:
            return Fact(True, f"nightly {head[:12]} passou no smoke test ({smoke.detail})")
        return Fact(False, f"a ISO do nightly {head[:12]} não passou no smoke test ({smoke.detail})")
    return Fact(False, "o nightly que contém este commit está fora da janela de validade")


def nightly_validated(sha: str, max_age_hours: int) -> tuple[Fact, float | None]:
    """Is ``sha`` contained in what the last successful nightly run validated?"""
    runs = gh_runs(NIGHTLY_WORKFLOW, branch="nightly", limit=50)
    run = latest_successful(runs)
    if run is None:
        return Fact(False, "nenhum run bem-sucedido do nightly"), None
    fresh, age = is_fresh(run["created_at"], max_age_hours)
    head = run["head_sha"]
    if not fresh:
        return Fact(False, f"último nightly tem {age:.0f}h (> {max_age_hours}h)"), age
    if not _is_ancestor(sha, head):
        return (
            Fact(False, f"{sha[:12]} não está na história do nightly {head[:12]}"),
            age,
        )
    return Fact(True, f"nightly {head[:12]} ({run['created_at']})"), age


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def cmd_release(args: argparse.Namespace) -> int:
    tag_commit = args.commit
    main_fact = git_is_ancestor(tag_commit, "main")
    nightly_fact, nightly_age = nightly_validated(tag_commit, args.max_age_hours)
    # Evidência não circular: o smoke test que conta é o do nightly que contém
    # o commit (o ISO de uma tag só é construído depois do push da tag).
    smoke_fact = smoke_validated_on_nightly(tag_commit, args.max_age_hours)
    decision = evaluate_release(
        tag_commit=tag_commit,
        is_ancestor_of_main=main_fact,
        in_nightly_history=nightly_fact,
        install_smoke=smoke_fact,
        max_age_hours=args.max_age_hours,
        nightly_age_hours=nightly_age,
    )
    print(decision.render(f"release gate: tag {args.tag}"))
    return 0 if decision.ok else 1


def cmd_promotion(args: argparse.Namespace) -> int:
    head = args.commit
    runs = gh_runs(NIGHTLY_WORKFLOW, branch="nightly", limit=50)
    run = latest_successful(runs, sha=head)
    if run is None:
        nightly_fact, nightly_age = Fact(False, f"nenhum run bem-sucedido para {head[:12]}"), None
    else:
        fresh, age = is_fresh(run["created_at"], args.max_age_hours)
        if fresh:
            nightly_fact, nightly_age = Fact(True, f"run {run['id']} em {run['created_at']}"), age
        else:
            nightly_fact, nightly_age = Fact(False, f"run de {head[:12]} tem {age:.0f}h"), age

    smoke_fact, smoke_age = smoke_evidence_for_commit(
        head, args.max_age_hours, nightly_age if nightly_age is not None else 0.0
    )
    if smoke_age == float("inf"):
        smoke_age = None

    behind = _run(["git", "rev-list", "--count", f"origin/main..{head}"])
    ahead_fact = None
    if behind.returncode == 0 and behind.stdout.strip().isdigit():
        count = int(behind.stdout.strip())
        ahead_fact = Fact(count > 0, f"{count} commit(s) à frente da main")

    decision = evaluate_promotion(
        nightly_head=head,
        nightly_run=nightly_fact,
        install_smoke=smoke_fact,
        max_age_hours=args.max_age_hours,
        nightly_age_hours=nightly_age,
        smoke_age_hours=smoke_age,
        ahead_of_main=ahead_fact,
    )
    print(decision.render(f"promotion gate: nightly {head[:12]} -> main"))
    return 0 if decision.ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    rel = sub.add_parser("release", help="verifica se uma tag v* pode publicar")
    rel.add_argument("--tag", required=True)
    rel.add_argument("--commit", required=True)
    rel.add_argument("--max-age-hours", type=int, default=DEFAULT_MAX_AGE_HOURS)
    rel.set_defaults(func=cmd_release)

    promo = sub.add_parser("promotion", help="verifica se nightly pode ir para main")
    promo.add_argument("--commit", required=True, help="HEAD da nightly")
    promo.add_argument("--max-age-hours", type=int, default=DEFAULT_MAX_AGE_HOURS)
    promo.set_defaults(func=cmd_promotion)

    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

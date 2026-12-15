#!/usr/bin/env python3
"""Promotion gate: prove a commit went development -> nightly -> main -> tag.

Why
---
Tags used to be cut from anywhere: ``release.yml`` would happily build a stable
release from a commit that never ran on ``nightly``. Keeping the rule below
matters because the rolling channel is the only place a batch of commits is
exercised together before production.

Rules encoded here
------------------
A tag ``v*`` may publish only when both of these hold:

1. the tagged commit is an ancestor of ``main`` (production);
2. the tagged commit already passed ``nightly`` (it is an ancestor of the head
   commit of a recent, successful ``nightly`` run), i.e. it went through the
   rolling channel first.

A ``nightly -> main`` promotion may happen only when the head of ``nightly`` has
a fresh, successful ``nightly`` run.

The install smoke test (``test-install.yml``) is **not** part of this gate: it
is an optional, manually dispatched workflow. Requiring its evidence here would
block every promotion, because the ISO build no longer runs it.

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

    return d


def evaluate_promotion(
    *,
    nightly_head: str,
    nightly_run: Fact,
    max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
    nightly_age_hours: float | None = None,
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


def latest_successful(runs: list[dict], sha: str | None = None) -> dict | None:
    for run in runs:
        if run.get("conclusion") != "success":
            continue
        if sha and run.get("head_sha") != sha:
            continue
        return run
    return None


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
    decision = evaluate_release(
        tag_commit=tag_commit,
        is_ancestor_of_main=main_fact,
        in_nightly_history=nightly_fact,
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

    behind = _run(["git", "rev-list", "--count", f"origin/main..{head}"])
    ahead_fact = None
    if behind.returncode == 0 and behind.stdout.strip().isdigit():
        count = int(behind.stdout.strip())
        ahead_fact = Fact(count > 0, f"{count} commit(s) à frente da main")

    decision = evaluate_promotion(
        nightly_head=head,
        nightly_run=nightly_fact,
        max_age_hours=args.max_age_hours,
        nightly_age_hours=nightly_age,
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

# Contributing to Reims Desktop

Reims Desktop is an independent community project. Please keep every artifact
published to GitHub (commits, PRs, issues, docs, workflow names and steps) in
**English**; Portuguese and Spanish belong only in the product's locale files
(`reims-gui/locales/`, `reims-web/locales/`).

## Branch and release flow

```
feature/*  ->  development  ->  nightly  ->  main  ->  tag v*  ->  release
   work        tests only       rolling    production   gate        publish
```

There is **no direct path to `main`**. Each arrow is enforced in CI, not by
convention:

| Step | Enforced by | What blocks it |
| :--- | :--- | :--- |
| `feature/*` → `development` | `ci.yml` (`test-and-package`) | unit suites, `iso-builder` remaster tests |
| `development` → `nightly` | `ci.yml` + `nightly.yml` | the same tests, plus the nightly package build |
| `nightly` → `main` | `promote.yml` | no recent successful nightly run, or no recent successful install smoke test for the nightly HEAD; PRs not opened from `nightly` fail outright |
| `main` → tag `v*` | `release.yml` (`verify-release-path`) | tag not an ancestor of `main`, commit that never reached a successful nightly, or a nightly whose ISO did not install |
| publish | `build-iso-lubuntu.yml` | `install-smoke` failing (the ISO never reaches the site or the Release) |

Practical steps:

1. Branch from `development` (`feature/short-name`).
2. Open the PR against `development`; wait for `test-and-package`.
3. Merge `development` → `nightly` when the batch is ready. Nightly builds and
   smoke-tests the ISO but does not publish it.
4. Open `nightly` → `main`. `promote.yml` must pass; any other source branch is
   rejected.
5. Tag from `main`: `git tag v0.5.0 && git push origin v0.5.0`. The tag job
   re-runs the whole path check before building anything.

## The install smoke test

`build-iso-lubuntu.yml` builds the ISO, then calls `test-install.yml`, and only
then publishes. The test is deliberate about time: it boots the real ISO under
UEFI, installs it with **no network** onto an empty disk, and then boots the
installed disk without the ISO.

Reproduce it locally (Linux with `/dev/kvm`; macOS works with `--accel tcg`, but
it is very slow):

```bash
# 1. Validate size/checksum/boot record and print the QEMU lines, starting nothing:
python3 scripts/install_smoke_test.py --iso dist/reims-os-lubuntu-24.04-amd64.iso \
  --workdir build/install-smoke --dry-run

# 2. Run it for real (needs qemu-system-x86, qemu-utils, ovmf, xorriso):
sudo apt-get install -y qemu-system-x86 qemu-utils ovmf xorriso
python3 scripts/install_smoke_test.py --iso dist/reims-os-lubuntu-24.04-amd64.iso \
  --workdir build/install-smoke --accel kvm --disk-gib 24 --mem-mb 4096 --smp 4

# 3. Unit tests for the harness (no VM, no KVM, runs anywhere):
python3 -m unittest tests.test_install_smoke tests.test_install_pipeline -v
```

Artifacts on failure: `build/install-smoke/install-serial.log` (Calamares and
the installer script), `verify-serial.log` (the installed system's first boot)
and `summary.json`. In CI the same files are uploaded as `install-smoke-logs`.

If the guest never reaches `REIMS-AUTOINSTALL-OK`, look at `install-serial.log`
for the last lines the installer printed. If it reaches it but the second phase
fails, `verify-serial.log` lists exactly which check failed
(`REIMS-VERIFY FAIL ...`).

### How the unattended mode works (and why it is safe)

Everything lives in `iso-builder/live/autoinstall/` and only activates when QEMU
passes `opt/reims/autoinstall=1` through `fw_cfg` (what the CI harness does) or
when the kernel command line explicitly says `reims.autoinstall=1`. A normal
machine has neither, so the script exits immediately.

The Lubuntu 24.04 ISO ships Calamares 3.3.5, which predates `autoProceed`, so the
test drives it with:

- `settings-auto.conf` / `partition-auto.conf` — a test-only Calamares config
  that preselects `erase` partitioning (applied without a click), disables
  cancel, and quits when finished;
- the Qt VNC platform plugin — Calamares runs headless and the harness sends the
  single remaining "Next" keystroke over RFB;
- `reims-install-verify` — a one-shot unit written to the target system that runs
  on the first boot of the installed disk, prints `REIMS-VERIFY ...` lines on the
  serial console and powers the VM off.

Nothing in that path is shipped in `reims-*.deb`, and it is **not activated in a
normal installation**: the unit exists in the live ISO but the script exits in
under a second unless QEMU passes `opt/reims/autoinstall=1` through `fw_cfg`,
which a real machine cannot do. The files are present on the ISO (they have to
be, that is how the test installs it) — "present" is not "enabled".

## Local checks before pushing

```bash
python3 -m unittest discover -s tests -p "test_*.py"
python3 -m unittest discover -s iso-builder/tests -p "test_*.py"
PYTHONPATH=reims-gui/src python3 -m unittest discover -s reims-gui/tests -p "test_*.py"
python3 -m unittest discover -s packaging/tests -p "test_*.py"
```

Workflow syntax and the promotion gate:

```bash
python3 -c "import yaml,pathlib;[yaml.safe_load(p.read_text()) for p in pathlib.Path('.github/workflows').glob('*.yml')]"
python3 -m unittest tests.test_install_pipeline tests.test_branch_model -v

# Dry-run the release gate against a commit (needs `gh` authenticated):
python3 scripts/promotion_gate.py release --tag v0.5.0 --commit "$(git rev-parse HEAD)"
python3 scripts/promotion_gate.py promotion --commit "$(git rev-parse origin/nightly)"
```

## Manual GitHub configuration (cannot live in this repo)

These settings are repository state, not files. They must be configured in
**Settings → Rules / Rulesets** and **Settings → Actions**:

1. **Branch ruleset for `main`**
   - Require a pull request before merging; **block direct pushes**.
   - Required approvals: **0** (solo maintainer; the gates below are automated).
   - Required status checks: `test-and-package`, `verify-promotion`,
     `install-smoke`.
     Do **not** require `verify-release-path` here: it only runs on a `v*` tag
     push or a manual dispatch, so requiring it on `main` would make every PR
     wait for a check that never runs there.
   - Require branches to be up to date before merging.
   - Restrict *who can push* (bypass list) to the release maintainer.
2. **Branch ruleset for `nightly`**
   - Require a pull request from `development` (or at least require
     `test-and-package`), and block force-pushes on the branch while allowing
     the `nightly-build` **tag** to be force-moved by the workflow.
3. **Tag ruleset for `v*`**
   - Restrict tag creation and deletion to maintainers. This is what stops a tag
     from being cut outside `main` even if `release.yml` is edited later.
4. **Required check names are prefixed when the job lives in a reusable workflow**
   - `install-smoke` is a job inside `test-install.yml`, which is called with
     `uses:` from `build-iso-lubuntu.yml`. GitHub reports such a job as
     `<caller job> / <called job>` — for the required check that means entering
     **`install-smoke / install-smoke`**. Adding the bare `install-smoke` will
     leave the requirement pending forever.
   - Checks only appear in the picker after they have run at least once, so
     trigger one ISO build before adding them.
5. **Actions permissions**
   - Settings → Actions → General: allow GitHub Actions to create and approve
     pull requests is **not** required; keep the default `GITHUB_TOKEN` read-only
     and grant write per workflow (already declared in the YAML).
   - Ensure `nightly` and `main` are not protected against the workflows' own
     pushes only if you keep `apt-repo.yml` deploying from them.
6. **Secrets** (Settings → Secrets and variables → Actions)
   - `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`, `VPS_KNOWN_HOSTS`, `VPS_PUBLIC_IP`
     for the ISO site; `TRAEFIK_API_KEY`, `TRAEFIK_PROJECT_ID` for the domain
     route.
7. **KVM on the runner**
   - The smoke test needs `/dev/kvm`. Standard `ubuntu-24.04` runners expose it
     on amd64; the workflow fails fast with a clear message if it is missing.
     If the repository moves to runners without KVM, use a larger or self-hosted
     runner labelled for virtualization and point `runs-on` at it.
8. **Environment (optional but recommended)**
   - Create a `production` environment with required reviewers and attach it to
     the `publish` job in `build-iso-lubuntu.yml` and to `build-and-release` in
     `release.yml`, so a human approves the final publish even when the gates are
     green.

## Code standards

- Python: `from __future__ import annotations`, type hints, `logging`, and no
  hardcoded UI strings (use `t("key")` plus the locale files).
- Shell: start with `set -euo pipefail` (or `set -uo pipefail` when a failure
  must be collected, as in the verifier) and stay ShellCheck-clean.
- Never bundle Apple binaries, ROMs, firmware or macOS assets. macOS recovery
  media is downloaded by the end user from Apple's servers.
- Commit messages follow Conventional Commits, in English.

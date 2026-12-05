# Guidelines for AI Agents (agents.md)

This document establishes operational guidelines, best practices, and mandatory standards for any AI Agent working in the **Reims Desktop** repository and its subprojects (such as `reims-gui`, `.deb` packaging scripts, and ISO automation).

---

## 1. Automated Testing (Mandatory)

> [!IMPORTANT]
> **Always create and run automated tests whenever possible.**

* **Proactive Coverage:** Any new feature, bug fix, or code refactoring must be accompanied by relevant automated tests (unit tests, integration tests, or smoke tests).
* **Execution Before Completion:** The agent must **never** consider a task complete without first running all test suites locally and verifying that all tests pass with 100% success.
* **Isolation and Mock Modes:** Because this project interfaces with hardware virtualization (KVM, Vulkan, `/dev/udmabuf`, dedicated GPUs), always maintain test and mock modes that allow the test suite to run in any environment (such as macOS development machines without KVM or headless CI/CD servers).
* **Zero Tolerance for Broken Tests:** In case of any test failure, fixing the reported issue takes immediate priority before making new commits or replying to the user.

---

## 2. Code Quality and Design Standards

* **Python (`reims-gui`):**
  * Strict type annotations (`type hints` with `from __future__ import annotations`).
  * Modular code separating presentation (Qt/PySide6/qt_compat), business logic (`core`), and internationalization (`i18n`).
  * Explicit exception handling and structured logging (`logging`).
* **Internationalization (i18n):**
  * Never add hardcoded static strings directly into the graphical interface. Always use translation keys (`t("key")`) and keep locale files synchronized in `locales/` (`en_US.json`, `pt_BR.json`, `es_ES.json`).
* **Shell Scripts / Bash (Build and ISO):**
  * All shell scripts must start with `set -euo pipefail`.
  * Ensure automation scripts are ShellCheck compliant and do not rely on arbitrary hardcoded absolute paths.

---

## 3. Workflow and Version Control

1. **Pre-check:** Inspect current repository status (`git status`, existing test suites).
2. **Incremental Implementation:** Make cohesive changes in small, logical steps.
3. **Validation:** Run all test suites across projects.
4. **Clear Communication:** Document changes clearly with absolute file links and state test results. Anything published to GitHub follows Section 5 (English only).

---

## 4. Legal & Compliance Standards (Mandatory)

> [!CAUTION]
> **Strict compliance rules regarding Apple intellectual property and upstream projects:**

* **Zero Apple Binaries:** Never commit, bundle, or distribute any Apple proprietary binaries, ROMs, firmware, kernel images, DMGs, or copyrighted macOS assets in this repository or in any generated `.deb` packages or ISOs.
* **User-Side Recovery:** Any macOS recovery downloads or installation assets must only be fetched directly by the end-user on their own machine from Apple's public servers.
* **No Affiliation Disclaimers:** Always maintain clear disclaimers that Reims Desktop is an independent, unofficial community project with **no connection to or affiliation with Apple Inc. or upstream Reims (`steelbrain/reims-vgpu`)**.

---

## 5. GitHub Language (Mandatory)

> [!IMPORTANT]
> **Everything published on GitHub is written in English.**

* **English only on GitHub:** Commit messages, PR titles and bodies, review comments, issues, release notes, GitHub Actions workflow names/steps, repository docs, and code comments must be written in English.
* **Portuguese/Spanish live only in the product:** natural-language user-facing text belongs in the locale files (`locales/en_US.json`, `pt_BR.json`, `es_ES.json`) or in the project's own user documentation, never in GitHub artifacts.
* **Translations keep technical terms intact:** code, identifiers, file paths, commands, log excerpts, error strings, and CI output stay verbatim inside translation; only the prose around them is translated.
* **Legacy content is fixed on touch:** when editing an existing Portuguese PR, issue, or doc, translate the whole item instead of mixing languages. Merged PR titles and bodies should also be normalized to English.
* **Conventional Commits:** keep the `type(scope): subject` format in English, e.g. `fix(iso): keep Plymouth frames small so the initrd fits in VM RAM`.

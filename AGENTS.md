# AGENTS.md

Shared commit checks, loaded by other repositories at a pinned release. Python standard library only, Python 3.9 compatible (no `match`, no `X | Y` types at run time), because the system Python on a Mac is 3.9 and is the fallback when a machine names no other (`commit-checks.python`). Public repository. The manual is `docs/checks.md`, `docs/settings.md` and `docs/commands.md`.

## Commands

- `scripts/install-hooks.sh` once after cloning; it installs the pinned betterleaks and Vale.
- `./scripts/verify_commit.sh` is the full gate: `tests/run.py` runs every test in a process of its own, as many at once as there are cores (8 at most), then `tests/canary.py` runs. A run needs every core and about half a GB of memory: run one such job at a time.

## Rules

- Every check fails closed: any error raises `CheckError`, which exits 2. Never add a path where an error becomes a pass. The one exception is a question to GitHub about its own runs (`lastrun`, `release-tested`) or the account's repositories (`privaterepos`): no answer prints a notice or nothing, so a push never depends on GitHub being up.
- A new check needs a must-fail and a must-pass test, and a `CHECK` tag on its test class so the canary covers it. The canary replaces every scanner with one that reports nothing, runs each check's tests in order and stops at the first that fails; it requires one for every check, which shows the tests would notice a checker that quietly passes. A crash, a time-out or a check with no tests never counts as a catch.
- Fake secrets in tests are built from pieces (`tests/support.py`), never written as one literal.
- The house style rules live only in `commit_checks/styles/HouseStyle/*.yml`, each with a `message` stating its reason; the paragraph repositories copy lives only in `docs/house-style.md`. Never write a literal em dash; the fixtures in `tests/house_style/` use `@@EMDASH@@`.
- Repositories pin a tag and its commit ID. A change to `templates/loader.py` forces every repository to update its loader, so make it rarely.

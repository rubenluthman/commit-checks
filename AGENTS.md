# AGENTS.md

Shared commit checks, loaded by other repositories at a pinned release. Python standard library only, Python 3.9 compatible (no `match`, no `X | Y` types at run time), because the system Python on a Mac is 3.9 and is the fallback when a machine names no other (`commit-checks.python`). Public repository. The manual is `docs/checks.md`, `docs/settings.md` and `docs/commands.md`.

## Commands

- `scripts/install-hooks.sh` once after cloning; it installs the pinned betterleaks.
- `./scripts/verify_commit.sh` is the full gate. The suite is memory-heavy: run one such job at a time.

## Rules

- Every check fails closed: any error raises `CheckError`, which exits 2. Never add a path where an error becomes a pass.
- A new check needs a must-fail and a must-pass test, and a `CHECK` tag on its test class so the canary covers it. The canary run replaces every scanner with one that reports nothing and requires the suite then to fail for every check, which shows the tests would notice a checker that quietly passes.
- Fake secrets in tests are built from pieces (`tests/support.py`), never written as one literal.
- The house style rules live only in `commit_checks/styles/HouseStyle/*.yml`, each with a `message` stating its reason; the paragraph repositories copy lives only in `docs/house-style.md`. Never write a literal em dash; the fixtures in `tests/house_style/` use `@@EMDASH@@`.
- Repositories pin a tag and its commit ID. A change to `templates/loader.py` forces every repository to update its loader, so make it rarely.

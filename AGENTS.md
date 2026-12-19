# AGENTS.md

Shared commit checks, loaded by other repositories at a pinned release. Python standard library only, Python 3.9 compatible (no `match`, no `X | Y` types at run time), because the system Python on a Mac is 3.9 and is the fallback when a machine names no other (`commit-checks.python`).

- This repository is public. Never name a private project, a person, a school, a machine detail or a home path in files, commit messages or tags. Commit with the GitHub noreply address.
- The house style rules live only in `commit_checks/styles/HouseStyle/*.yml`, each with a `message` stating its reason; the paragraph repositories copy lives only in `docs/house-style.md`. Never write a literal em dash; the fixtures in `tests/house_style/` use `@@EMDASH@@`.
- Every check fails closed: any error raises `CheckError`, which exits 2. Never add a path where an error becomes a pass.
- Fake secrets in tests are built from pieces (`tests/support.py`), never written as one literal. A new check needs a must-fail and a must-pass test, and a `CHECK` tag on its test class so the canary covers it.
- Verify with `./scripts/verify_commit.sh` (needs the pinned betterleaks from `python3 -m commit_checks install-tools`). The suite is heavy: run one heavy job at a time.
- Tags are immutable and annotated; repositories pin the tag and its commit ID. A change to `templates/loader.py` forces every repository to update its loader, so make it rarely.
- Releases reach consumers through the shared commit-checks roll-out. A consumer's pin moves only through it, and its code stays with its own sessions. Work a consumer needs, such as a design question its app must settle, goes as an item in that app's `ROADMAP.md`: commit that file alone, after checking that no other session has uncommitted edits to it.
- The README says what the package is and how to install it; the manual is `docs/checks.md`, `docs/settings.md` and `docs/commands.md`. Keep them, `CHANGELOG.md` and `ROADMAP.md` current.
- The canary run replaces every scanner with one that reports nothing and requires that the suite then fails for every check, which shows the tests would notice a checker that quietly passes.

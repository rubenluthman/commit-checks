# Roadmap

## Active for consumers

- Read decision records from `docs/decisions/NNN-slug.md`, cited as `D-NNN`, and keep reading `docs/adr/NNNN-slug.md` and `ADR-NNNN` until a repository has moved, so a repository can rename its records in one commit after the roll-out. A command renames one repository's records and every citation in its tracked files, with a dry run first; old commit messages keep `ADR-NNNN`, which the checks never read. The records are edited in place, and the name says so: an architecture decision record, in its usual sense, never changes once accepted.

## Active in the package

- Compare the local Vale version with the one CI installs. The `vale` check accepts any Vale from 3.30.0 on, while the workflow installs exactly 3.30.0, so a newer local Vale can pass text that CI then flags. Done when a local run whose Vale differs from the version in `templates/workflows/commit-checks.yml` says so (a notice or a failure, chosen in the plan), shown with a fake Vale of another version. Prior work: the house-style package's rule tests required the two to be equal; not searched further. Lead: the CI workflow already downloads Vale by release with a sha256 per platform (`.github/workflows/ci.yml`); running that same pinned binary locally would remove the drift without brew. Vale's npm package (`@vale-cli/vale`, since 3.30.0) does the same but would add npm to Swift repositories.
- Keep the two copies of the word pattern in the `Headings` exception from drifting. The pattern lists its word kinds and the shared name list once before the slash and once after it (the `exceptions` entry in `commit_checks/styles/HouseStyle/Headings.yml`); the copies match today, but a name added to one copy alone allows the name on its own and flags it after a slash, or the reverse. Done when the rule tests fail on a name present in only one copy. Prior work: searched 2026-12-10, none found; Vale's `exceptions` array (`capitalization.go` lines 22–23, 54–56) takes plain words and builds the pattern itself, which would remove the duplicated pattern if the slash case can be expressed that way, so test that first. Rechecked 2026-12-16 with `find-existing --github` (log 366eee): none found.

## Waiting

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice. A release watch reports when 2.0.0 ships. Done when the secret tests and the canary pass with their fixtures unchanged, so the switch is shown to catch what gitleaks caught, and each fail-closed path in `commit_checks/engine.py` (scanner missing, wrong version, crash, timeout, no report, unreadable report, findings with a clean exit, a leak exit with no findings) keeps a test against a fake betterleaks. Prior work: betterleaks (MIT) `.pre-commit-hooks.yaml` lines 1–20 shows the 2.0 way to scan staged changes (`betterleaks stdin --git-diff --redact` fed by `git diff --cached`), which is the call to test against; its latest release is `v2.0.0-rc.18` (2026-12-07), still a release candidate.

## Icebox

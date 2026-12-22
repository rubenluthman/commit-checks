# Roadmap

## Active for consumers

- Refuse a push while CI will fail for want of the private-names secret. A repository whose `.commit-checks.json` sets `"visibility": "public"` fails every CI run of the `private-names` check until its `COMMIT_CHECKS_PRIVATE_NAMES` secret is set, and nothing says so before the push: one consumer failed 11 runs in a row this way before the secret was added. Have the pre-push gate check once per repository, and remember the answer, that the secret exists (`gh secret list`), and refuse with the command that sets it; with `gh` missing or offline and no remembered answer, refuse and say why, because no check here may turn an error into a pass (`AGENTS.md`). Done when a test repository set public with no secret is refused at push, one with the secret passes, and the check adds no network call after the first.
- Let roll-out move a package pinned in a pip requirements file, starting with typeface-production, which it doesn't know as a package yet (`commit_checks/pins.py`, `PIN_TYPES`). A font repository installs it as `typeface-production[checks] @ git+https://github.com/rubenluthman/typeface-production@<commit>  # v0.2.0`, so until roll-out reads that line, `pins` doesn't show it and nothing tells the font that a newer release exists. Found 2026-12-22. Done when `pins` reads the line, `roll-out --pin typeface-production=latest` rewrites the commit and the version comment together, a test covers both, and the consumer list names the font.

## Active in the package

- Check the shape of a repository's `AGENTS.md`, so a copied or stray section fails a commit instead of drifting until a review finds it. Every consuming repository now uses one shape: `# AGENTS.md`; one paragraph on what the repository is; `## Commands`, opening with the same two lines everywhere ("`scripts/install-hooks.sh` once after cloning; it installs the pinned betterleaks." and "`./scripts/verify_commit.sh` is the full gate …"); `## Rules`; then only sections for a job that repository alone has. The check fails when the title, the first two sections or the two opening lines differ, or the file passes 60 lines, and its message names the fix. Run `find-existing` for AGENTS.md linters before building; settings in `.commit-checks.json` hold any extra section names a repository allows, so each difference is written down on purpose.

## Icebox

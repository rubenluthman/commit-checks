# Roadmap

## Active for consumers

- `roll-out --push` stops a consumer's `git push` after 5 minutes (`PUSH_TIMEOUT` in `commit_checks/rollout.py`), but the pre-push hook runs the consumer's full `verify_commit.sh` again, which takes longer than that in a repository with heavy self-tests (about 20 minutes seen on 2026-12-17). The run then reports `BLOCKED … git push ran past its 5 min limit`, leaves the pin commit unpushed, and the verify roll-out already ran is repeated by hand. `COMMIT_CHECKS_ROLL_OUT_PUSH_TIMEOUT` raises the limit, but it is a test seam that no doc names.

## Active in the package

- Compare the local Vale version with the one CI installs. The `vale` check accepts any Vale from 3.30.0 on, while the workflow installs exactly 3.30.0, so a newer local Vale can pass text that CI then flags. Done when a local run whose Vale differs from the version in `templates/workflows/commit-checks.yml` says so (a notice or a failure, chosen in the plan), shown with a fake Vale of another version. Prior work: the house-style package's rule tests required the two to be equal; not searched further. Lead: the CI workflow already downloads Vale by release with a sha256 per platform (`.github/workflows/ci.yml`); running that same pinned binary locally would remove the drift without brew. Vale's npm package (`@vale-cli/vale`, since 3.30.0) does the same but would add npm to Swift repositories. The betterleaks switch adds `install-tools`, a pinned and checksummed tool table; Vale can join it.
- Keep the two copies of the word pattern in the `Headings` exception from drifting. The pattern lists its word kinds and the shared name list once before the slash and once after it (the `exceptions` entry in `commit_checks/styles/HouseStyle/Headings.yml`); the copies match today, but a name added to one copy alone allows the name on its own and flags it after a slash, or the reverse. Done when the rule tests fail on a name present in only one copy. Prior work: searched 2026-12-10, none found; Vale's `exceptions` array (`capitalization.go` lines 22–23, 54–56) takes plain words and builds the pattern itself, which would remove the duplicated pattern if the slash case can be expressed that way, so test that first. Rechecked 2026-12-16 with `find-existing --github` (log 366eee): none found.

## Icebox

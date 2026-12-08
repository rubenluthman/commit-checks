# Roadmap

## Active

- Malformed `release.build` or `release.changelog` values crash the `versions` check with a traceback (exit 1) instead of `CheckError` (exit 2): `"build": true` raises `AttributeError` in `_check_build`, and `"changelog": 3` yields a finding whose path is an integer, which `cli.report` cannot print. `settings.load` never validates the `release` block, and `open_main` indexes `build["path"]` the same way.
- `open` leaves a version file changed when writing a later file fails (such as a read-only `CHANGELOG.md`): `open_main` writes every file before its `try` block, so only a failed `git add` or commit puts the files back.
- `commit-checks --help` (`USAGE` in `cli.py`) and `release --dry-run` say `release` dates the changelog heading before it runs `scripts/verify_commit.sh`; `release_main` runs the script first.
- `version_sources` rejects a non-string `release.source.path` (such as `123`) with the message for `release.also` entries, even when there is no `release.also`.
- Move the pinned `actions/checkout` (v4.2.2) and `actions/setup-python` (v5.6.0) in `.github/workflows/ci.yml` and `templates/workflows/commit-checks.yml` to releases that run on Node.js 24; GitHub runners force Node.js 20 actions onto 24 and warn. Both are major-version jumps, and the template reaches every consumer.
- Make `roll-out`'s `Pin.write` replace every pinned file instead of writing into it, as it already does for `scripts/verify_commit.sh`, so a run of a script such as `scripts/eval.sh` that goes on during a roll-out keeps reading the old file. A replace must not turn a symlinked file into a plain one, so it needs a guard and a test.

## Icebox

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice.

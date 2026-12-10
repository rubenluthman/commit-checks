# Roadmap

## Active

- Make every house-style run use Vale 3.29.0 or later, the release that anchors the list-number pattern (vale-cli/vale#1237), so a heading that starts with a version such as `v2.0 release notes` passes `$sentence` in CI and on a contributor's machine alike. Today the workflow template and this repository's own `.github/workflows/ci.yml` install 3.26.0, and the `vale` check runs whatever `vale` it finds without reading its version, so moving CI alone would let CI pass a heading that a local commit with an older Vale blocks. Done when: the template and `ci.yml` install the same release with its checksum; the `vale` check refuses an older Vale with a message that names the release, and treats it like a missing Vale in a repository with a `CONTRIBUTING.md` (a notice locally, a failure in CI), with a must-fail and a must-pass test; and one test fails when the template, `ci.yml` and the checks name different versions, for Vale and for gitleaks 8.30.1 in `commit_checks/engine.py` alike. Must not break: every consumer's check passes under the new Vale, because the roll-out stops at a consumer whose check fails, so run each consumer's prose through it before the release and name any new alerts in the release notes. The house-style package waits on this release to drop its advice to wrap a leading version in backticks.

## Waiting

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice. A release watch reports when 2.0.0 ships. Done when the secret tests and the canary pass with their fixtures unchanged, so the switch is shown to catch what gitleaks caught, and each fail-closed path in `commit_checks/engine.py` (scanner missing, wrong version, crash, timeout, no report, unreadable report, findings with a clean exit, a leak exit with no findings) keeps a test against a fake betterleaks.

## Icebox

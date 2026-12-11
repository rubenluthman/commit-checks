# Roadmap

## Active for consumers

## Active in the package

## Waiting

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice. A release watch reports when 2.0.0 ships. Done when the secret tests and the canary pass with their fixtures unchanged, so the switch is shown to catch what gitleaks caught, and each fail-closed path in `commit_checks/engine.py` (scanner missing, wrong version, crash, timeout, no report, unreadable report, findings with a clean exit, a leak exit with no findings) keeps a test against a fake betterleaks. Prior work: betterleaks (MIT) `.pre-commit-hooks.yaml` lines 1–20 shows the 2.0 way to scan staged changes (`betterleaks stdin --git-diff --redact` fed by `git diff --cached`), which is the call to test against; its latest release is `v2.0.0-rc.18` (2026-12-07), still a release candidate.

## Icebox

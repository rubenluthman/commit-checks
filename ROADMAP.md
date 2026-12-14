# Roadmap

## Active for consumers

## Active in the package

- A receipt that proves the full verify ran on what is pushed: each passing verify run records the tree it checked (`git write-tree` of the index, plus whether the working tree was clean), and a pre-push hook refuses a push whose commits' tree has no passing receipt, naming the command to run. Today running the full verify before a push is a written rule that nothing checks, and the pre-commit hook runs only the quick checks. First measure how often a push carried code that no full verify ran on; if that is rare, drop the item, since the hook adds a step to every push. Done when a push of an unverified tree is refused and a push after a passing verify on the same tree goes through, each shown failing on a planted break (a receipt from another tree, a receipt from a dirty tree, a failed run's receipt). Prior work: AgentSmith (MIT) `agentsmith.py` lines 8243–8262 ties a verification receipt to the index tree and refuses one recorded on another tree or on uncommitted changes. Searched 2026-12-14: one find from a pointer, not a wide search; search widely before planning.

## Waiting

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice. A release watch reports when 2.0.0 ships. Done when the secret tests and the canary pass with their fixtures unchanged, so the switch is shown to catch what gitleaks caught, and each fail-closed path in `commit_checks/engine.py` (scanner missing, wrong version, crash, timeout, no report, unreadable report, findings with a clean exit, a leak exit with no findings) keeps a test against a fake betterleaks. Prior work: betterleaks (MIT) `.pre-commit-hooks.yaml` lines 1–20 shows the 2.0 way to scan staged changes (`betterleaks stdin --git-diff --redact` fed by `git diff --cached`), which is the call to test against; its latest release is `v2.0.0-rc.18` (2026-12-07), still a release candidate.

## Icebox

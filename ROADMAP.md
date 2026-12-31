# Roadmap

## Active in the package

- **Drop the old name `ai-output-evals` from package lists:** 0.13.0 still accepts it for `model-works`. Delete `RENAMED` in `commit_checks/consumerlist.py`, its tests and the sentences in `docs/commands.md`, so a list with the old name is refused like any unknown package.
- **Give the slow-commit test a limit:** `COMMITS_SLOWLY` in `tests/test_rollout_shared.py` waits for Git's hook in a shell loop with no end, so the test hangs when the hook never runs. End the loop after a few seconds with a failure that names the hook.
- **Hold a changelog to short entries:** a changelog is for the project's users, yet measured changelogs hold 3 to 10 bullets a version of 30 to 60 words each. Check the unreleased section only: at most three bullets of about 260 characters, with the limits in `.commit-checks.json`. Released sections stay as they are.
- **Name a fixed sleep in a test without a reason:** a `sleep` in a test file passes with a comment beside it that says why no event can be waited for. Count what it would name in each consumer first; build it only if most are real.
- **Start fewer processes per commit:** `pre-commit` lists the index with a new `git ls-files` in each check and runs `git check-ignore` once per sample. Keep the list on the `Context`, and pass all samples to one `check-ignore --stdin`.

## Icebox

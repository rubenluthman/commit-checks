# Roadmap

## Active in the package

- **Drop the old name `ai-output-evals` from package lists:** 0.13.0 still accepts it for `model-works`. Delete `RENAMED` in `commit_checks/consumerlist.py`, its tests and the sentences in `docs/commands.md`, so a list with the old name is refused like any unknown package.
- **Hold a changelog to short entries:** a changelog is for the project's users, yet measured changelogs hold 3 to 10 bullets a version of 30 to 60 words each. Check the unreleased section only: at most three bullets of about 260 characters, with the limits in `.commit-checks.json`. Released sections stay as they are.
- **Name a fixed sleep in a test without a reason:** a `sleep` in a test file passes with a comment beside it that says why no event can be waited for. Count what it would name in each consumer first; build it only if most are real.

## Icebox

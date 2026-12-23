# Roadmap

## Active for consumers

- **Move the pinned Vale from 3.30.0 to 3.33.1:** since 3.30.0 a rule could miss a match (its release notes; commit "Drop a matcher that missed words in a rule's list"), so the house style check can pass text it should refuse. Before the move, run both releases over every consumer's Markdown and list the new alerts. Read the notes under "Before you upgrade": `vale sync` takes no extra arguments, a rule that runs out of time is skipped with a warning, and Vale warns about a setting that names a missing rule. Then try `--no-skip` (Vale issue 1261) in place of `_refuse_warnings`, and keep `_refuse_warnings` if any planted fault passes without it.

## Active in the package

- **Drop the old name `ai-output-evals` from package lists:** 0.13.0 still accepts it for `model-works`. Delete `RENAMED` in `commit_checks/consumerlist.py`, its tests and the sentences in `docs/commands.md`, so a list with the old name is refused like any unknown package.

## Icebox

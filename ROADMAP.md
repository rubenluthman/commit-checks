# Roadmap

## Active in the package

- **Drop the old name `ai-output-evals` from package lists:** 0.13.0 still accepts it for `model-works`. Delete `RENAMED` in `commit_checks/consumerlist.py`, its tests and the sentences in `docs/commands.md`, so a list with the old name is refused like any unknown package.
- **Start fewer processes per commit:** `pre-commit` lists the index with a new `git ls-files` in each check and runs `git check-ignore` once per sample. Keep the list on the `Context`, and pass all samples to one `check-ignore --stdin`.

## Icebox

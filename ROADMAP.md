# Roadmap

## Active for consumers

- **Run Vale on the staged text:** `check_vale` reads the files on disk, so staged text that was changed again on disk passes, and unstaged text can fail a `verify` it is not part of. Run it on the exported snapshot that `verify` already scans, with the repository's `.vale.ini` and styles.
- **Say when a shallow clone hides the release tag:** `check_versions` and `_check_build` skip a tag Git does not have, so in a `--depth 1` clone code can change under a released version without a word. Print a notice that names `git fetch --tags --unshallow`; the CI template already fetches everything.
- **Read Swift regex literals:** `tokenize` in `swiftchecks.py` takes a `"` inside `/…/` for the start of a string and stops `settings-keys` with an error that `allow` cannot cover.

## Active in the package

- **Drop the old name `ai-output-evals` from package lists:** 0.13.0 still accepts it for `model-works`. Delete `RENAMED` in `commit_checks/consumerlist.py`, its tests and the sentences in `docs/commands.md`, so a list with the old name is refused like any unknown package.
- **Start fewer processes per commit:** `pre-commit` lists the index with a new `git ls-files` in each check and runs `git check-ignore` once per sample. Keep the list on the `Context`, and pass all samples to one `check-ignore --stdin`.

## Icebox

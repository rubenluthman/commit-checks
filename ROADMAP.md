# Roadmap

## Active for consumers

- **Run Vale on the staged text:** `check_vale` reads the files on disk, so staged text that was changed again on disk passes, and unstaged text can fail a `verify` it is not part of. Run it on the exported snapshot that `verify` already scans, with the repository's `.vale.ini` and styles.
- **Say when a shallow clone hides the release tag:** `check_versions` and `_check_build` skip a tag Git does not have, so in a `--depth 1` clone code can change under a released version without a word. Print a notice that names `git fetch --tags --unshallow`; the CI template already fetches everything.
- **Read Swift regex literals:** `tokenize` in `swiftchecks.py` takes a `"` inside `/…/` for the start of a string and stops `settings-keys` with an error that `allow` cannot cover.
- **Read private names in file and tag names:** the `private-names` check reads file contents, messages and addresses, so a listed name in a path, or in the name of a tag, passes. Read the paths of the staged files and of the pushed commits, and the name of each pushed tag.
- **Scan commits another machine pushed without hooks:** `pre-push` scans the commits that no remote branch holds, so a commit pushed to a work branch without the hooks is not scanned for secrets, private names and author addresses when the default branch moves to it. Scan everything the remote's default branch lacks, as the test gate does.

## Active in the package

- **Drop the old name `ai-output-evals` from package lists:** 0.13.0 still accepts it for `model-works`. Delete `RENAMED` in `commit_checks/consumerlist.py`, its tests and the sentences in `docs/commands.md`, so a list with the old name is refused like any unknown package.
- **Start fewer processes per commit:** `pre-commit` lists the index with a new `git ls-files` in each check and runs `git check-ignore` once per sample. Keep the list on the `Context`, and pass all samples to one `check-ignore --stdin`.

## Icebox

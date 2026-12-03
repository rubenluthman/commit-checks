# Roadmap

## Active

- A roll-out's verify limit (`VERIFY_TIMEOUT`, 4 h, `commit_checks/rollout.py:33`) counts the time the consumer's verification waits for the machine-wide `heavy-run` lock, so when that queue is longer than 4 h the roll-out fails with "ran past its 4 h limit" before a test runs, and the commit hook's run has the same limit. Count only the time after the lock is taken (the verify could report when its heavy step starts), or add a `--timeout` option.
- `run_gate` (`commit_checks/rollout.py`) runs a package's gate with `subprocess.run` and a 600 s timeout, which ends only the gate's own process: what the gate started (`git`, `tar`, a `node` runner) keeps running. Start the gate in its own process group and end the group on timeout, as `_watched` does for the verify, the `checks` commands and the commit.

## Icebox

- Let the Judarn editor rewrite `Package.resolved` version 1 and the workspace copies of `Package.resolved` (`X.xcworkspace/...`). Both are read today, and roll-out blocks or notes them instead of editing.

- Switch the scanner to its successor once that has a stable release.
- Run the Python 3.9 CI job on GitHub's macOS runner with the system `python3` instead of `ubuntu-22.04`. That is the interpreter the hooks use on a Mac, and it ends the dependence on an Ubuntu image GitHub will retire. First confirm the runner's system `python3` is still 3.9.
- A shared release command: check the version files and the CHANGELOG heading, run the verify script, commit, make the annotated tag, push the commit and the tag, and confirm the remote tag. One app repository has its own release script that does this and repeats checks from `commit_checks/release.py`. Build it when a second repository wants one.
- Guidance for repository verify scripts: wrap the body in a function (`main() { ...; }` then `main "$@"`) so the shell parses the whole file before running it. Editing a script during a long run otherwise breaks that run.

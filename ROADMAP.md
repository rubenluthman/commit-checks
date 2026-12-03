# Roadmap

## Active

- Run `git push`, `gh` and the gate the way every other consumer command runs: under the watcher, in their own process group, with lock waits not counted. `_push` and `_open_pull_request` (`commit_checks/rollout.py`) use `subprocess.run(timeout=300)`, which ends only the direct child and counts a pre-push hook's wait for the lock. `run_gate` has its own process group but no watcher, so a roll-out killed with SIGKILL leaves the gate running, and its 10 min limit counts lock waits because its stderr is dropped. `_stop_group`'s error names "the verification script" for every command.

## Icebox

- Let the Judarn editor rewrite `Package.resolved` version 1 and the workspace copies of `Package.resolved` (`X.xcworkspace/...`). Both are read today, and roll-out blocks or notes them instead of editing.

- Switch the scanner to its successor once that has a stable release.
- Run the Python 3.9 CI job on GitHub's macOS runner with the system `python3` instead of `ubuntu-22.04`. That is the interpreter the hooks use on a Mac, and it ends the dependence on an Ubuntu image GitHub will retire. First confirm the runner's system `python3` is still 3.9.
- A shared release command: check the version files and the CHANGELOG heading, run the verify script, commit, make the annotated tag, push the commit and the tag, and confirm the remote tag. One app repository has its own release script that does this and repeats checks from `commit_checks/release.py`. Build it when a second repository wants one.
- Guidance for repository verify scripts: wrap the body in a function (`main() { ...; }` then `main "$@"`) so the shell parses the whole file before running it. Editing a script during a long run otherwise breaks that run.

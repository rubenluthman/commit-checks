# Roadmap

## Active

- Make the `versions` check read the `release.also` sources too. Today `check_versions` (`commit_checks/release.py`) reads only `release.source`, so a lock file whose version disagrees is caught only by `open` and `release`, not on every commit.
- Run the Python 3.9 CI job on GitHub's macOS runner with the system `python3` instead of `ubuntu-22.04`. That is the interpreter the hooks use on a Mac, and it ends the dependence on the `ubuntu-22.04` image, which GitHub retires once two newer Ubuntu images are GA (reported for 2027-03-23). First confirm the runner's system `python3` is still 3.9.
- Add a check that `scripts/verify_commit.sh` wraps its body in a function (`main() { ...; }` then `main "$@"`) so the shell parses the whole file before running it; an edit to the script during a long run otherwise breaks that run. Explain it in the README.

## Icebox

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice.

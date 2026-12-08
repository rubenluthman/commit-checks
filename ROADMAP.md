# Roadmap

## Active

- Add a check that `scripts/verify_commit.sh` wraps its body in a function (`main() { ...; }` then `main "$@"`) so the shell parses the whole file before running it; an edit to the script during a long run otherwise breaks that run. Explain it in the README.

## Icebox

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice.

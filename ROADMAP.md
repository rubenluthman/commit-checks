# Roadmap

## Active

- Make `roll-out`'s `Pin.write` replace every pinned file instead of writing into it, as it already does for `scripts/verify_commit.sh`, so a run of a script such as `scripts/eval.sh` that goes on during a roll-out keeps reading the old file. A replace must not turn a symlinked file into a plain one, so it needs a guard and a test.

## Icebox

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice.

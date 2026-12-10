# Roadmap

## Active

- Move the workflow template's Vale from 3.26.0 to 3.29.0 or later, so every consumer's CI runs the release that anchors the list-number pattern (vale-cli/vale#1237): a heading that starts with a version such as `v2.0 release notes` then passes `$sentence`. The house-style package waits on this to drop its advice to wrap a leading version in backticks.

## Waiting

- Switch the scanner from gitleaks to betterleaks once betterleaks 2.0.0 is stable: 2.0 changes the flags, config and report format, so switching to 1.x first would mean doing it twice.

## Icebox

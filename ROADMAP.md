# Roadmap

## Active for consumers

- Let roll-out move a package pinned in a pip requirements file, starting with typeface-production, which it doesn't know as a package yet (`commit_checks/pins.py`, `PIN_TYPES`). A font repository installs it as `typeface-production[checks] @ git+https://github.com/rubenluthman/typeface-production@<commit>  # v0.2.0`, so until roll-out reads that line, `pins` doesn't show it and nothing tells the font that a newer release exists. Found 2026-12-22. Done when `pins` reads the line, `roll-out --pin typeface-production=latest` rewrites the commit and the version comment together, a test covers both, and the consumer list names the font.

## Active in the package

## Icebox

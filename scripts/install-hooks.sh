#!/bin/sh
# Points git at the tracked hooks. Run once after cloning.
set -eu
cd "$(git rev-parse --show-toplevel)"
git config core.hooksPath .githooks
chmod +x .githooks/*
PYTHONPATH="$PWD" python3 -B -m commit_checks install-tools
echo "hooks installed (core.hooksPath = .githooks)"

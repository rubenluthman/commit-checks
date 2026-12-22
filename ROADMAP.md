# Roadmap

## Active for consumers

- Drop Git's own variables in the pre-commit template before a repository's own checks run (`templates/githooks/pre-commit`). Git exports `GIT_INDEX_FILE` to a commit hook, and `GIT_DIR` too in a linked worktree, so a test that makes a scratch repository there works on the repository being committed to: it can set `bare = true` in the shared `.git/config`, which makes every Git command in the main checkout fail, and add the scratch files to the commit. Both reproduced 2026-12-22 with Git's `git init` and `git add`; `unset $(git rev-parse --local-env-vars)` after the commit-checks line stopped both. Decide first how a repository check that asks `commit-checks` about the staged files (docs-only) still sees them, since `git commit -- <files>` names a temporary index in `GIT_INDEX_FILE`, and how existing hooks get the line. Prior work: searched 2026-12-22, log 077218: none found. Done when a test commits from a linked worktree through the template, a check in it makes a scratch repository and stages a file, and the outer config, index and commit are unchanged.

## Active in the package

## Icebox

# Checks

What each check scans and how, the verify-script rule, and the limit of the hooks.

## How text is scanned

Text scans use [gitleaks](https://github.com/gitleaks/gitleaks) 8.30.1 (exactly that version) in two passes: its own default rules, then this package's rules for key shapes, home paths, emails and private names. Matched text is never printed; findings show the rule, file and line.

What is scanned:

- On commit: the staged changes, never the files on disk.
- On push: every pushed commit that no remote has yet, so a secret added and removed again before the push is still found. Commits already on any remote are skipped: they were checked, or accepted, when they got there. A fork that merges its upstream is checked only on its own commits.
- In `verify` and CI: an exact copy of the staged snapshot, exported to a temporary folder. A secret that was staged and then deleted on disk is found; a secret that only sits in a removed line is not.

## The verify script runs from a function

A shell reads a script while it runs it. When something writes into `scripts/verify_commit.sh` during a long run (most editors' save, a shell `>`), the shell reads on from its old place in the new text and runs half lines. The `verify-script` check therefore wants this shape in the staged script:

```sh
#!/usr/bin/env bash
main() {
# the whole body
}
main "$@"; exit
```

`exit` must be on the same line as the call (`exit $?` also passes): after a bare `main "$@"` the shell goes back to the file for the next line. The check ignores blank lines, comments and the shebang, and reads only this shape, not the shell's parse. A repository without the script passes.

`roll-out` wraps the script for a repository that moves to a release with this check. It keeps the shebang and the comments under it, and leaves every other line as it was, not indented, so here-documents do not change. A script with a top-level `return`, `local` or `declare` means something else inside a function; look at such a script by hand.

## The README keeps one shape

The `readme-shape` check reads the staged root `README.md`. A repository without one is not checked. It fails when:

- the first line is not the project name as a level-1 heading: `# Name`, or an HTML `<h1>` that holds the name as text or as a logo image with the name as its alt text (an `<h1>` with an image that has no alt text fails);
- an image is a badge (its address holds `shields.io` or `/badge`), in Markdown or as an `<img>` tag;
- a horizontal rule (`---`, `***`, `___`) stands alone on a line, outside code fences and front matter;
- the README has more than 100 lines (`readme_max_lines` in `.commit-checks.json` changes the limit);
- the repository has a `LICENSE`, `LICENSE.md` or `LICENSE.txt` file and the last `##` section is not about the license (its heading holds "license" or "licence", in any case).

A reader decides from the first screen whether a project fits, so length and noise are what the check guards; the license goes last so it is in the same place in every project. Each message names the line and the fix.

## What it does not protect against

`git commit --no-verify` skips hooks. Public repositories run the same checks in CI as a backstop.

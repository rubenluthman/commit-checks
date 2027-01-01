# Checks

What each check scans and how, the verify-script rule, and the limit of the hooks.

## How text is scanned

Text scans use [betterleaks](https://github.com/betterleaks/betterleaks) 2.0.3 in two passes: its own default rules, then this package's rules for key shapes, home paths, emails and private names. Matched text is never printed; findings show the rule, file and line.

The scanner is the exact binary that `install-tools` put in the tools folder; one found on `PATH` is never used, because a package manager follows the latest release. The scan fails, never passes, when betterleaks reports an incomplete scan or another version, a finding count that does not match its list, or any message on stderr: a blob over 64 MiB, a bad archive or an exhausted tree comparison appear only there. A blob over 64 MiB in a pushed commit therefore fails the check. Environment variables that start with `GITLEAKS` or `BETTERLEAKS` are removed before it runs, because `BETTERLEAKS_VALIDATE` would send found secrets to provider APIs. Its generic key rule reads a plist `<key>NAME</key>` as a secret; a finding whose whole match is one such element is dropped, and rules for provider keys still run on the same text.

What is scanned:

- On commit: the staged changes, never the files on disk. A moved file counts as new, so all of it is scanned.
- On push: every pushed commit that no remote has yet, so a secret added and removed again before the push is still found. Commits already on any remote are skipped: they were checked, or accepted, when they got there. A push of the default branch also scans the commits that only another branch on `origin` holds, because they may come from a machine without the hooks; their subjects are not judged again. A fork that merges its upstream is checked only on its own commits.
- On push of an annotated tag: its message, like a commit message, and in a public or going-public repository its tagger's address. An `allow` entry for them names the path `tag messages` or `tag <name>`.
- In a public or going-public repository: the names of the files in each of these scans, of the files in an archive, and of a pushed tag or branch, for private names only. The finding gives the name as its path, and `allow` matches it as one.
- Merge commits are left out of push and history scans, as their patches repeat the parents' lines; the name of a file that a merge itself adds is read.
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

## AGENTS.md keeps one shape

The `agents-shape` check reads the staged root `AGENTS.md` on commit, in `verify` and in CI. A repository without one is not checked. It fails when:

- the first line is not `# AGENTS.md`;
- there is not exactly one paragraph before the first section, saying what the repository is;
- the first two `##` sections are not `## Commands` and then `## Rules`;
- the first line under Commands does not open with ``- `scripts/install-hooks.sh` once after cloning; it installs the pinned ``, whatever follows;
- the second line under Commands does not name `scripts/verify_commit.sh` as the full gate: ``- `./scripts/verify_commit.sh` is the full gate``, or a wrapper around it such as ``- `make verify` (`scripts/verify_commit.sh`) is the full gate``;
- the file has more than 60 lines.

Any other `##` section is a finding of its own with the rule `agents-section:<name>`. A repository that has a job of its own allows that section by name, with a reason; see [Allowing a finding](settings.md#allowing-a-finding). Headings inside code fences do not count. One shape makes a copied or stray section fail a commit instead of drifting until a review finds it.

## A waiting roadmap item names its watch

The `roadmap-watch` check reads the staged root `ROADMAP.md` on commit, in `verify` and in CI. A repository without one, or without a section whose heading starts with `## Waiting`, is not checked. It fails for each top-level item in that section that does not hold `Watch: ` followed by what notices that the wait is over: a scheduled task, a test, a dated review. The words may stand anywhere in the item, its sub-items included, but not in a code fence.

A step that waits for something outside the project is forgotten unless something looks for that event. The check sees that a watch is named, not that it exists.

## Unreleased changelog entries stay short

A changelog is for the people who use the project, and long entries hide what changed for them. The `changelog-length` check reads the unreleased part of the staged changelog on commit, in `verify` and in CI. It runs only when `.commit-checks.json` sets a limit, and each limit works without the other:

```json
"changelog_max_bullets": 3,
"changelog_max_characters": 260
```

These two numbers are a good start: 260 characters hold two or three short sentences. The changelog is `CHANGELOG.md`, or the file `release.changelog` names. The check fails, with the line and what to do, when:

- the section has more bullets than the limit, counted over all its `###` headings;
- a bullet has more characters than the limit;
- it cannot tell whether the top section is released, as under `## [0.2.4] - soon` or `## 0.2.4 - Unreleased`, or the changelog is missing.

Unreleased is what [`open` and `release`](commands.md#opening-and-releasing-a-version) take it to be: `## [Unreleased]`, and the first version when its heading ends in `- Unreleased` or has no date. Dated sections are never read, so old entries may stay as they are.

Characters are counted as a reader meets them. A link's address does not count, its text and brackets do; a bullet wrapped over several lines counts as one line. A nested bullet is measured by itself and does not add to the number of bullets. Code blocks and text outside bullets are not read.

## The names of your private repositories are private

The private-names list is kept by hand, so a repository made yesterday is missing from it. In a public or going-public repository on github.com, `pre-push` therefore asks `gh repo list` for the repositories of the signed-in account, and the check refuses text that names a private one, listed or not. The question takes about a second. The answer is kept beside the list, in `private-names-github.json`, and `pre-commit`, `commit-msg`, `verify`, `history` and `scan-archive` use it without asking again.

A name counts as a whole word, in any case, with any or no mark where it has a `-`, `_` or `.`: `quiet-otter` is also `quiet_otter` and `QuietOtter`. The words "quiet otter", and a name inside a longer word, need a line on the list.

These pass:

- the repository's own name;
- `.github`, and a repository named after the account;
- a name in `private-names-allowed`, a file beside the list with one repository name per line and `#` for comments. A name that is an ordinary word, or that you show on purpose, goes there. `quiet-otter in heron plover` lets the name show only in the repositories `heron` and `plover`; any other line of several words is an error. The finding says `names a private repository`, and never which one.

No answer from GitHub never refuses a push. A `NOTICE` says why there was none, and that the push was checked against the last answer, with its age, or against the list alone. A repository of an account other than the one `gh` is signed in to is checked against the list alone, without a notice.

CI cannot ask, because its token sees one repository. It reads the list in the secret, which the answer never changes, so a new private repository does not make the secret old. A name goes on the list when CI must refuse it too, for example because some pushes come from a machine without the hooks.

## A message links to no AI session

Claude Code can end a commit message with a `Claude-Session:` line, a link to the session it was written in. A session is private unless someone shares it, so to other readers the link is dead, and it stays in the history for good. `commit-msg` refuses a message with such a line, or with a `claude.ai/code/session_…` address anywhere in it, and `pre-push` does the same for the messages of pushed commits and annotated tags. The check runs in private repositories too, because their history goes along when they become public. Commits that are already on the remote's default branch are left alone.

`Co-Authored-By:` and every other trailer pass. To keep Claude Code from writing the line, set [`attribution.sessionUrl`](https://code.claude.com/docs/en/settings-reference#attribution-sessionurl) to `false` in its settings. To allow such links, add an `allow` entry for the rule `session-links` with the path `*`.

## Published commits

`history` also reads commits that are already public. A name that became private or was listed later stays in them, because taking it out would rewrite published history. To accept such a commit, add its full ID, which the finding gives, to `private-names-published`, a file beside the list with one ID per line and `#` for comments. For a finding on a file's name, `git log --all --format=%H -- <path>` gives the IDs.

`history` then reports no private name, home path or email address in that commit's changes, file names and message. A secret there is still a finding, because it works until someone revokes it. The file stays on your machine, because a public list of these commits would point at the names. No other check reads it: a push skips commits that a remote already has.

## The CI secret is checked before a push

A public repository fails every CI run of the `private-names` check without its `COMMIT_CHECKS_PRIVATE_NAMES` secret, and an old secret misses newly listed names, or still refuses a name that has left the list. So `pre-push` checks the secret before it scans, when all of these hold:

- the repository is `public` or `going-public`;
- a tracked file in `.github/workflows/` holds `secrets.COMMIT_CHECKS_PRIVATE_NAMES`;
- `origin` is on github.com;
- the push updates the default branch or a tag.

It asks `gh secret list` and refuses the push when the secret is missing, or was last set before the local list file last changed. The refusal gives the `gh secret set` command. When `gh` is missing, signed out or offline, or its answer cannot be read, the push stops with an error.

A pass records the repository's name and the list's SHA-256 under the git directory, and the same pair needs no call. So one call follows each change to the list, and a secret deleted on GitHub after a pass is noticed only after the next change, or by CI.

A push of other branches alone skips this check and no other: every pushed commit is still scanned. So a machine that may not read the repository's secrets, such as a cloud session, can push a work branch. `origin` is asked which branch is the default, and when it does not say, the push is checked. A pull request from such a branch does start CI, so a missing or old secret shows there.

It reads repository secrets only, so a secret held by an organization or an environment reads as missing. It does not see a workflow that gets the secret through `secrets: inherit` or `secrets['…']`, or an `origin` written with an SSH host alias.

## A push says when the last CI run failed

A failed run on the default branch is easy to miss, and the next push then lands on it unseen. So when a push that passed its checks updates the default branch of a repository on github.com with a tracked file in `.github/workflows/`, `pre-push` asks `gh run list` for the last finished run of each workflow there, and prints one line for each that failed:

`NOTICE: the last finished CI run of ci on main failed: https://github.com/owner/name/actions/runs/1`

It never refuses the push, because the push may be the fix; only [a release waits](#a-release-waits-for-its-tests-on-github). It prints nothing when `gh` is missing, signed out or offline, or takes over 10 seconds, so no notice is not proof of a passing run. Cancelled and skipped runs are passed over, and so are pull request runs, because GitHub also lists those from a fork's branch of the same name. The default branch is the one the clone recorded as `origin/HEAD`, else `main` or `master`.

## A release waits for its tests on GitHub

Others build on a release at once, and its tag never moves, so a fault its tests find after the push is out for good. `pre-push` therefore refuses a version tag (`v1.2.3` or `1.2.3`) until the code in it has passed on GitHub, in a repository on github.com with workflows that a push to the default branch starts. Other pushes are never held.

Each such workflow is judged alone. The newest commit in the release that changes code the workflow runs on needs a passed run, on that commit or on a later one with the same code. The workflow's `paths` and `paths-ignore` decide which files count, and three kinds of change never do: files `docs_only` counts as docs, changelog headings, and the version and build numbers of the `release` block. So the commit that dates a release needs no run of its own, and one passed run is enough when a later commit only changed docs. A skipped or neutral run counts as passed, as on GitHub; a cancelled one does not.

| The message says | Do this |
| :--- | :--- |
| `is still running on this code` | Wait for the run, then push the tag |
| `did not pass on this code` | Fix it, or run a cancelled run again, then push the tag |
| `has never been on GitHub` | Push the branch without the tag, wait for the run, then push the tag |
| `has no run on GitHub for commit …` | Wait if it was pushed just now; otherwise start the workflow with a push |

`commit-checks release` asks the same before it runs the tests on your machine, and again at the push. The question takes about a second for each workflow.

The tag goes out with a `NOTICE` when GitHub gives no answer (no `gh`, signed out, offline, over 15 seconds), because a release must not depend on GitHub being up, and when the code is over 300 days old, because GitHub deletes old runs. A workflow that is switched off is not waited for. A workflow whose `on:` part it cannot read, or whose file changed after the last code it runs on, is judged by its newest run on the commits of the release, and passes when there is none.

### Waiting for the runs

`commit-checks release --wait [MINUTES]` looks at GitHub every 30 seconds and goes on when every workflow run on the newest commit has ended and passed, whatever started it, and the code has passed as above. It is stricter than the question at the push: when it cannot tell, it stops and releases nothing.

- **A run that has not come yet** is waited for: each workflow that a push of the newest commit starts must show a run from that push. Once all runs have ended, a second look 30 seconds later must show the same runs, so a run GitHub lists late is seen too.
- **A run that did not pass** stops it at once, also a scheduled one. Run it again on GitHub, or release without `--wait`.
- **A failed call to GitHub** is tried again. After 10 looks in a row with no answer, or with a run that never came, it stops and gives the reason. A commit that started no run (`[skip ci]`), a repository without workflows and a commit with over 100 runs end this way too.
- **The limit** is 120 minutes unless you give another. When it passes, the message names what still runs.

## Your own commands run without Git's variables

Git sets `GIT_DIR` and `GIT_INDEX_FILE` for a hook, so a command there that makes a scratch repository would work on the repository you are committing to. In `pre-commit` and `pre-push`, the lines above `# --- repository checks ---` therefore unset every variable `git rev-parse --local-env-vars` lists, after the shared checks have run. `pre-commit` first saves the index of the commit in progress, so `commit-checks verify` run from your own command still reads the files being committed, also for `git commit -- <files>`. Any other repository ignores the saved index. A `git` command of your own reads the repository's usual index: after `git commit -- <files>`, `git diff --cached` lists what is staged, not what is committed. `commit-msg` keeps Git's variables, so run no tests there.

## What it does not protect against

`git commit --no-verify` skips hooks. Public repositories run the same checks in CI as a backstop.

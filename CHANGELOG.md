# Changelog

## [0.15.8] - 2027-01-01

- **`release --wait [MINUTES]`:** waits until [every GitHub run on the commit](docs/checks.md#waiting-for-the-runs) has ended, then releases, or stops when one failed, never came or GitHub stays silent. The limit is 120 minutes unless you give one.

## [0.15.7] - 2027-01-01

- **New check, `session-links`:** a commit or tag message that [links to an AI session](docs/checks.md#a-message-links-to-no-ai-session) is refused, such as the `Claude-Session:` line Claude Code adds. `Co-Authored-By:` still passes.

## [0.15.6] - 2026-12-31

- **Package lists:** `roll-out` and `pins` refuse a list that still uses the old name `ai-output-evals`; write `model-works`.
- **New check, `changelog-length`:** it holds the changelog's unreleased section to [limits you set](docs/checks.md#unreleased-changelog-entries-stay-short) on the number of bullets and the characters in each. It is off until you set one.

## [0.15.5] - 2026-12-31

- **Speed:** the checks before a commit start about a third as many processes and take about half the time.
- **File names:** a line break in a file's name no longer stops `adr-cites` or `log-privacy` with an error; the file is checked like any other.

## [0.15.4] - 2026-12-31

- **Private names:** a push from a public or going-public repository is refused when it names [a private repository of your account](docs/checks.md#the-names-of-your-private-repositories-are-private), also one the list lacks. Names that may show, everywhere or only in repositories you name, go in `private-names-allowed`; create it before you move to this release.
- **`history`:** a finding gives its commit, and [commits you list as published](docs/checks.md#published-commits) may keep private names, home paths and addresses.

## [0.15.3] - 2026-12-30

- **Releases:** a version tag waits until its code [has passed its tests on GitHub](docs/checks.md#a-release-waits-for-its-tests-on-github); `release` asks before it starts.
- **House style:** the `vale` check reads the staged text and the staged `.vale.ini`, so an unstaged change neither fails `verify` nor hides a fault.
- **Private names:** the check reads the names of files, tags and branches too, and a push of the default branch scans [every commit it lacks](docs/checks.md#how-text-is-scanned), also one another branch already holds.
- **`settings-keys`:** a quote inside a Swift regex literal no longer stops the check with an error.
- **`versions`:** a shallow clone that may lack the release tag prints a notice.
- **`links`:** a broken link below a line that starts with inline code in three backticks is found again; such a line no longer counts as the start of a code block.
- **`roll-out`:** when a run stops before it edits a pip pin, its undo no longer installs the old release again.

## [0.15.2] - 2026-12-26

- **Checks:** an error about the private-names list gives the [number of the line](docs/settings.md#private-names) and never quotes the list, and a list that is not UTF-8 exits 2.
- **Checks:** `pre-push` reads the message and the tagger's address of each [annotated tag](docs/checks.md#how-text-is-scanned), `pre-commit` scans a moved file in full, and `docs-only` counts code that is only staged.
- **Checks:** `commit-msg` ignores the diff of `git commit -v`, `adr-format` ignores headings in code fences, and inline code in three backticks no longer opens a fence.
- **Test gate:** a push to the default branch runs the tests [for all that branch lacks](docs/commands.md#the-test-gate) on the remote, also when the commits are already on another branch there.
- **`roll-out`:** it never pushes, undoes or commits what another session does [in the same checkout](docs/commands.md#rolling-out-a-release), an edit to a pin file included, and waits while another commit holds the index.
- **`roll-out`:** a pin commit that is not on `origin` is `UNPUSHED` and exits 1, a pin commit that holds any other file is refused, and a stop signal ends the run even when the undo fails.
- **`roll-out`:** it leaves alone a Swift package whose name only starts with the moved one's, and handles an npm pin without a lockfile and an update that changes only docs.

## [0.15.1] - 2026-12-26

- The `links`, `adr-format` and `settings-keys` checks read all their files with one Git call instead of one for each file, so a commit in a repository with many documents takes seconds less.
- `roll-out` moves a package that a pip requirements file pins to a commit between two releases, when the new release holds that commit. It installs with uv where the `venv` has no pip. See [Rolling out a release](docs/commands.md#rolling-out-a-release).

## [0.15.0] - 2026-12-23

- `pre-push` says when the [last finished CI run](docs/checks.md#a-push-says-when-the-last-ci-run-failed) of the default branch failed, with its address. It never refuses the push.
- The `vale` check runs Vale 3.33.1 instead of 3.30.0, which could miss a match: run `scripts/commit-checks install-tools` once on each machine. Text that passed can now be refused.
- `roll-out --apply` needs `--only NAME`, once for each repository to edit. A dry run still covers the whole list.

## [0.14.0] - 2026-12-23

- New check: `roadmap-watch` refuses an item under `## Waiting` in the root `ROADMAP.md` that does not [name its watch](docs/checks.md#a-waiting-roadmap-item-names-its-watch), so add `Watch: …` to each before moving to this release.

## [0.13.1] - 2026-12-23

- `pre-push` checks the [private-names secret](docs/checks.md#the-ci-secret-is-checked-before-a-push) only when the push updates the default branch or a tag, so a machine that may not read the repository's secrets can push a work branch. The pushed commits are scanned as before.

## [0.13.0] - 2026-12-22

- A repository's own commands in `pre-commit` and `pre-push` run without Git's variables, so a test that makes a scratch repository there no longer changes the repository being committed to. `roll-out` updates each hook whose part above the marker is unchanged; otherwise copy it by hand. See [the variables](docs/checks.md#your-own-commands-run-without-gits-variables).
- New checks: `agents-shape` keeps the root `AGENTS.md` in [one shape](docs/checks.md#agentsmd-keeps-one-shape), so allow extra sections (`agents-section:<name>`) before moving to this release, and `pre-push` refuses a push from a public repository whose [private-names secret](docs/checks.md#the-ci-secret-is-checked-before-a-push) is missing or stale. The `vale` check runs a pinned Vale 3.30.0 and none from `PATH`: run `scripts/commit-checks install-tools` once on each machine. See [The house style](docs/house-style.md#local-runs-without-vale).
- `roll-out` and `pins` move `typeface-production`, a package pinned in a pip requirements file, and the package `ai-output-evals` is now `model-works`: set `git config --global model-works.path`. A list may use the old name for this release. See [Rolling out a release](docs/commands.md#rolling-out-a-release).

## [0.12.1] - 2026-12-22

- New setting `own_name`: a repository that is on the private-names list, such as a private project written as going public, passes on its own name, and any other listed name still fails. A public repository with it is an error. See [Private names](docs/settings.md#private-names).

## [0.12.0] - 2026-12-19

- `roll-out` keeps the house-style paragraph in a consumer's tracked Markdown current: it replaces each marked copy, and each unmarked copy of an earlier wording, with the release's paragraph, markers included, and notes a reworded copy it leaves alone. See [Rolling out a release](docs/commands.md#rolling-out-a-release).
- Removed the `house-style` pin type: `--pin house-style=…` and the `house-style` package name in a list are refused now, and the migrations for the downloaded style package are gone.

## [0.11.0] - 2026-12-18

- `roll-out` runs a consumer's `test` command before its commits and records the pass, so the push no longer runs the gate inside its 5-minute limit; a failing gate leaves no commit behind. See [roll-out](docs/commands.md).
- A machine can name the Python the checks run on: `git config --global commit-checks.python /absolute/path`. Without it nothing changes; CI now also tests Python 3.15 and the next pre-release. The loader changed, so `roll-out` replaces each consumer's `scripts/commit-checks` and runs its full verify once. See [Choosing the Python](docs/settings.md#choosing-the-python).

## [0.10.0] - 2026-12-17

- The secret scanner is betterleaks 2.0.3, replacing gitleaks, which has had no release since March 2026. Run `scripts/install-hooks.sh` or `scripts/commit-checks install-tools` once: it installs the pinned release by SHA-256, and no scanner on `PATH` is used. See [Installing the scanner](docs/commands.md#installing-the-scanner).
- A scan now fails when betterleaks reports an incomplete scan or any warning, such as a blob over 64 MiB in a pushed commit.
- A `generic-api-key` allow for plist key names is no longer needed: a plist `<key>…</key>` element is not read as a secret.

## [0.9.0] - 2026-12-16

- Decision records may live in `docs/decisions/NNN-title.md`, cited as `D-NNN`; `docs/adr/` with `ADR-NNNN` is checked as before, and having both folders fails. New command `decisions rename`, a dry run unless `--apply`, moves a repository's records and rewrites their citations. See [Renaming decision records](docs/commands.md#renaming-decision-records).

## [0.8.0] - 2026-12-16

- The house style ships with the checks: the `vale` check uses the rules of the pinned release, and `roll-out` removes the style package from `.vale.ini`, so a repository has nothing to do beyond the roll-out. See [The house style](docs/house-style.md).
- The `vale` check now runs on the tracked Markdown of every repository, with or without a `.vale.ini`, so each needs Vale 3.30.0 or later. A `.vale.ini` needs a `StylesPath`.

## [0.7.22] - 2026-12-16

- New setting `test`, the repository's full gate command: `pre-push` refuses a push whose code has not passed it, and `commit-checks passed record`, run last in the gate, records a pass. See [The test gate](docs/commands.md#the-test-gate).
- `release` pushes the release commit and its tag in one atomic push, so neither lands without the other.

## [0.7.21] - 2026-12-14

- `docs-only --since BASE [--against TIP]` judges every commit in a range as docs or code by the repository's `docs_only` list, so a session landing after main moved no longer reads `git log --stat` by eye. Plain `docs-only` is unchanged.

## [0.7.20] - 2026-12-12

- New check `readme-shape`, on by default: the root `README.md` starts with a level-1 heading (`# Name`, or an HTML `<h1>` holding the name as text or as a logo with alt text), holds no badge image and no horizontal rule (code fences and front matter excepted), has at most 100 lines (`readme_max_lines` changes the limit), and, where a `LICENSE` file exists, ends with a license section. A repository without a `README.md` is not checked.

## [0.7.19] - 2026-12-11

- The `vale` check needs Vale 3.30.0 or later (`brew upgrade vale`). An older one fails, except locally in a repository with a `CONTRIBUTING.md`, where it is a notice and a skip.
- The `vale` check fails on any Vale warning, such as a style rule skipped because it does not compile, except the notice that a grammar is not installed.
- The workflow template installs Vale 3.30.0. A changelog with a `## [X.Y.Z] - Unreleased` heading needs house-style v0.3.10 or later, because Vale 3.29.0 and later flag that heading with an older house-style.

## [0.7.18] - 2026-12-09

- `roll-out` no longer notes a changed workflow template for a repository that has no copy of that workflow.

## [0.7.17] - 2026-12-09

- The pinned actions run on Node.js 24: `actions/checkout` v7.0.1 and `actions/setup-python` v7.1.0. `roll-out` copies a changed `templates/workflows/*` file into the consumer's `.github/workflows/` in the pin commit when the consumer's copy matches the old release's template exactly, and otherwise reports it with the reason (missing, edited or a symlink). Hooks and `install-hooks.sh` stay report-only.
- The whole `release` block is validated in one place: a malformed `build`, `changelog`, `code` or `source.path` exits 2 and names the setting instead of crashing. `open` puts back every file it wrote when a later write fails, and `--help` and `release --dry-run` list the steps in the order `release` runs them: verify, date, commit, tag, push.
- `roll-out` replaces every pinned file with a new one of the same mode instead of writing into it, so a script that is running during a roll-out keeps reading the old bytes. A pinned file that is a symlink is not followed: that pin is `BLOCKED`, naming the link, and nothing is edited.

## [0.7.16] - 2026-12-08

- The `versions` check reads the `release.also` sources too, so a lock file whose version disagrees with `release.source` fails on every commit, not only in `open` and `release`; an `allow` entry now silences every one of its findings.
- New check `verify-script`, on by default: `scripts/verify_commit.sh` runs its body from `main()` and ends with `main "$@"; exit`, so an edit to the file during a run cannot break that run.
- `roll-out` wraps the script in the commit that moves the `commit-checks` pin, and runs it in full before that commit.

## [0.7.15] - 2026-12-08

- `open` refuses to run on a branch other than `main`, as `release` does.

## [0.7.14] - 2026-12-08

- `release` runs `scripts/verify_commit.sh` on the clean tree before it dates the heading, so a verify script that skips its tests for docs-only changes still runs them. When the release or `open` commit fails, the files are put back as they were.
- `open` keeps a `package.json` in any indentation, and refuses a changelog whose top heading for the current version has no date. Malformed `release` settings exit 2 with a message.
- `roll-out` names held pins on a skipped repository too.

## [0.7.13] - 2026-12-08

- New commands `open [X.Y.Z]` and `release`, driven by the `release` block that the `versions` check reads. `open` sets the version files (and the build number) and renames the changelog's Unreleased heading in one commit; `release` dates the heading, runs `scripts/verify_commit.sh`, commits, makes the annotated tag, pushes `main` and the tag, and checks the remote tag. `release.also` lists more version files; the new source type `package-lock` covers an npm lock file. Versions 1.0.0 and later need `--owner-agreed`.
- `roll-out` no longer exits 0 when a gate holds one package and the consumer's other package waits for its next version: the line is `HELD`. Every result for a consumer with held pins names them, and an error keeps the repository's notes.

## [0.7.12] - 2026-12-08

- `roll-out` keeps a repository's notes in its result line when `git push` or `gh pr create` is stopped at its limit. A consumer whose other pins fail to move (failed checks, a refused commit, a failed or stopped push) still names the pins its gate held.

## [0.7.11] - 2026-12-07

- `roll-out` runs `git push`, `gh pr create` and each gate like its other commands: nothing they start outlives it, even when it is killed, and waits for the `heavy-run` lock do not count toward their limits. A failed gate now says the last line it wrote to stderr.
- `pre-push` skips commits that are already on a remote when the pushed branch exists there too, as it already did for a new branch. A fork that merges its upstream no longer fails on the upstream's commits. When the remote branch has moved past what this clone has, the push still stops with an error until you fetch.

## [0.7.10] - 2026-12-03

- `roll-out`'s limits no longer count time a command waits for the `heavy-run` lock, and its result and timeout lines name that time. A gate that ends or times out takes everything it started with it.

## [0.7.9] - 2026-12-01

- New check `npm-installed`: fails when a package in `node_modules` differs from `package-lock.json` (wrong version, missing, or a broken copy), so local runs no longer test old code. `npm ci` fixes it.
- `roll-out` puts a repository's old `node_modules` back whenever it undoes a run after `npm ci`, instead of leaving the new install beside the restored lockfile.

## [0.7.8] - 2026-12-01

- `roll-out` runs `npm ci` from the new lockfile before the gate when an npm pin moves, so the gate checks the pinned release and not the consumer's old `node_modules`. A failed install is `CHECKS FAIL`.

## [0.7.7] - 2026-12-01

- New check `adr-cites`: in a repository with `docs/adr/`, an `ADR-NNNN` in a tracked text file (not `CHANGELOG.md`) must name a record that exists.
- **Breaking:** the decision-record format accepts only `Status: Active · Date`. `Retired` fails with "delete the record instead"; the index's Status column stays required.
- The loader's docstring and its "no local package folder" error now name `COMMIT_CHECKS_PATH`.

## [0.7.6] - 2026-11-29

- **Breaking:** `pins` and `roll-out` no longer know `apple-app-support` and `apple-test-support`, merged into `apple-dev-support`; a list that names either fails with "unknown package".

## [0.7.5] - 2026-11-27

- A first commit or push from a linked worktree no longer fails with "release is not found" before the package is cached. The loader now cleans the git environment for every package-side call; repositories get the fix when their pin moves.
- `roll-out` runs every consumer command (commits, `commit-checks verify`, `checks`) in its own watched process group, and a commit gets the verify's 4-hour limit. A commit past it is `CHECKS FAIL` and the run goes on, instead of ending with a traceback and leaving the hook running.

## [0.7.4] - 2026-11-27

- `pins` and `roll-out` read and move `apple-dev-support`, the merged Apple app and test helpers. `apple-app-support` and `apple-test-support` stay until no repository loads them.

## [0.7.3] - 2026-11-27

- `roll-out` takes `--only NAME` and `--pin NAME=latest`, and runs the consumer's `commit-checks verify` first: a request for a version bump is `WAITS` (edits undone, not a failure). The full `verify_commit.sh` runs only for library pins or a changed loader, or a list entry's `checks` command runs in its place.
- A `roll-out` run may include several gated packages; a gate holds a consumer's move of its own package only.
- `pins` and `roll-out` read and move `markdown-engine`, `apple-app-support`, `apple-test-support` (Swift, sharing Judarn's readers) and `ai-output-evals` (a shell pin in the file a list entry's `files` names). List keys `library` (a Swift range is `RANGE`, not `MANUAL`) and `scanSkip` (folders the scan never enters) are new, and every list key is validated.

## [0.7.2] - 2026-11-26

- `rule-globs` reads the `globs` key and comma lists, matches from the repository root, and lets `**` span any number of folders.
- `pins` and `roll-out` find a Judarn `url` or `path` in `project.yml` when the value is quoted or followed by a comment.
- `pre-push` checks the tag name a push creates, so `git push origin HEAD:refs/tags/v1.0.0` can no longer put an unannotated release tag on the remote. The `roll-out` help lists `judarn`.

## [0.7.1] - 2026-11-26

- `settings-keys` also finds the key given to apple-app-support's `FolderBookmark(key:)`, so a bookmark key is registered as `live` and needs a migration when it goes.

## [0.7.0] - 2026-11-26

- New checks that repositories used to copy into their own verify scripts: `rule-globs`, `swift-filenames`, `binary-media` (on with a `binary_allow` list in the settings) and `dashes-plain`.
- `hooks-installed` also fails a hook whose part above `# --- repository checks ---` differs from the pinned release's template, or that has no such line.

## [0.6.2] - 2026-11-26

- The visibility check closes GitHub's error response before it reports that it cannot reach GitHub.

## [0.6.1] - 2026-11-26

- `roll-out` stops the whole verification process tree, not only the script, when a run ends early, is killed outright or passes its 4-hour limit. A run past the limit is `CHECKS FAIL` with the limit named; `COMMIT_CHECKS_ROLL_OUT_VERIFY_TIMEOUT` sets it in seconds.
- `roll-out` prints the pin reader's problems as `PROBLEM` notes under each result, as `pins` does, and prints each repository's line as it ends instead of all at the end. With `--apply` a `START` line and the time taken mark each repository it edits, and the summary line names who needs attention.
- A stopped `roll-out` undoes the repository it was in and exits 2: SIGINT, SIGTERM and SIGHUP are caught, and a run record in the git folder lets the next run undo a run that was killed outright (`INTERRUPTED` in a dry run, `RESTORED` with `--apply`).

## [0.6.0] - 2026-11-26

- **Breaking:** the `roll-out` list needs `packages` on every entry, and `gate` is now `gates`, keyed by package. `roll-out` works only on entries that name a requested package and blocks an entry that names a package with no pin, or holds a pin it does not name. In a gate command, `{pins}` is replaced by a file holding the pin report.
- New mode `pins`: reads which release of each package every listed repository pins, as text or JSON, without editing anything or touching the network.
- Judarn pins are found in more forms: subfolders, `project.yml`, SSH and other hosts, branch and revision pins, workspace copies of `Package.resolved`. Forms `roll-out` cannot edit are reported as `MANUAL` or `LOCAL` with the file named.

## [0.5.2] - 2026-11-25

- `pre-push` rejects pushing a release tag that is not annotated, honoring `annotated_tags_from` and `allow` entries for `release-tags`.

## [0.5.1] - 2026-11-24

- `roll-out` gains the pin type `judarn` (`--pin judarn=vX.Y.Z`). Per repository it moves every form it matches: `@judarn/ui` in `package.json` (lockfile made by `npm install --package-lock-only`, never edited to a version npm lacks), `exact:` in `Package.swift`, or an exact version in an Xcode project, plus `Package.resolved`. A non-exact reference is reported as `MANUAL` and never edited; a local-path reference is noted.

## [0.5.0] - 2026-11-24

- New optional `release.build` setting: the `versions` check fails when a build number (Xcode, plist or regex, as a tuple of integers) is not higher than at the highest release tag.

## [0.4.1] - 2026-11-24

- The `versions` check no longer asks for a version bump when the only changes under a `release.code` pattern are files that the `docs_only` setting counts as docs.
- New mode `docs-only`: exits 0 when every changed file matches the new `docs_only` setting, so a repository's verify script can skip its build and tests. It exits 1 whenever it cannot prove that.

## [0.4.0] - 2026-11-24

- New mode `roll-out`: moves every listed repository to release tags of `commit-checks` and `house-style` (`--pin NAME=vX.Y.Z`, repeatable) with one commit per pin, after checking each tag on its package's remote and running the repository's `./scripts/verify_commit.sh` once. Dry run by default; `--push` is opt-in.
- It skips dirty, off-branch and unsynced repositories, never pushes someone else's work, and opens a pull request on `ci/shared-pins` for collaborative projects instead of pushing.
- A repository under `scanRoot` that loads a package but is not listed makes the run exit 1.

## [0.3.1] - 2026-11-23

- The author-address check accepts `noreply@github.com` as a commit's committer, so pull requests merged on GitHub pass. It is still rejected as author and as tagger, and a repository no longer needs `email_allow` for it.

## [0.3.0] - 2026-11-20

- New check `settings-keys` for Swift apps: with a `settings_keys` setting, a stored-setting key must be registered, and a removed or renamed key must be retired with a migration that exists in the code.
- New check `log-privacy`: a log value marked `privacy: .public` or `%{public}` needs a same-line `// public: <reason>` comment.

## [0.2.7] - 2026-11-19

- The hooks check accepts the absolute `core.hooksPath` that the Claude desktop app sets in a worktree, when it points at that worktree's or the main checkout's `.githooks`.

## [0.2.6] - 2026-11-19

- The loader finds the repository root inside git hooks and linked worktrees, and fails when it is not at `scripts/commit-checks`.

## [0.2.5] - 2026-11-19

- The decision-record check ignores Vale directive comments around a record's title.

## [0.2.4] - 2026-11-19

- New setting `annotated_tags_from`: release tags below that version may stay lightweight.

## [0.2.3] - 2026-11-19

- Two more key shapes: Cloudflare tokens (`cfut_`, `cfat_`, `cfk_`) and Resend keys (`re_`).
- The version check also fails when a commit changes the version to one that already has a release tag.

## [0.2.2] - 2026-11-19

- New setting `subject_max` limits the commit subject length.

## [0.2.1] - 2026-11-19

- The Vale check skips a `.vale.ini` that names no shared style package.

## [0.2.0] - 2026-11-19

- New checks: Markdown links on the staged snapshot, decision-record format, Vale house style, CHANGELOG and version agreement, code changes under a released tag, annotated release tags, and Conventional Commits subjects.
- New commands: `scan-archive` (tarballs and zips before publishing, plus source maps and secret file names) and `history` (every commit, message, author and tag, for a repository about to go public).
- The CI workflow template installs Vale when the repository has a `.vale.ini`.

## [0.1.1] - 2026-11-19

- The private-names rule now applies only to public and going-public repositories, as documented.
- Addresses on the reserved `.invalid`, `.test`, `.example` and `.localhost` domains are not findings.

## [0.1.0] - 2026-11-19

- First release: secret, home-path, email and private-name scans of the staged changes, pushed commits, commit messages and an exact copy of the staged snapshot. They fail when the scanner is missing, the wrong version, crashes or hangs.
- Checks for secret file names, leftover merge markers, the `.gitignore` baseline, installed hooks, commit author addresses and the repository's public or private setting.
- A loader that fetches the pinned release by tag and exact commit ID, plus hook, install-script and CI workflow templates.

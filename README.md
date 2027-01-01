# `commit-checks`

A personal set of commit checks: one tested set that all my repositories load at a pinned release, instead of each keeping its own copy.

The point of the package is that a check never quietly passes. A missing tool, the wrong tool version, a crash, a timeout, unreadable output or a git error all make the check fail, with a plain message.

## What it checks

How each check scans is in [docs/checks.md](docs/checks.md).

| Check | Catches |
|---|---|
| secrets | API keys, tokens and private-key headers (including OpenAI, Anthropic, GitHub, AWS, Stripe, Google, Slack, npm, Cloudflare and Resend shapes), in files and commit messages |
| home paths | `/Users/name/`, `/home/name/` and the equivalent of a developer folder under a home directory |
| emails | Addresses in content, except noreply, example and allowed ones |
| private names | Names from a private list kept outside the repository, and [the names of your private repositories on GitHub](docs/checks.md#the-names-of-your-private-repositories-are-private), in text and in the names of files, tags and branches (public and going-public repositories only) |
| secret files | `.env*`, `.dev.vars*`, `*.pem`, `*.key`, `*.p8`, `*.p12`, `*.mobileprovision`, `id_*` and similar |
| conflict markers | Merge markers left in files |
| `.gitignore` baseline | A `.gitignore` that does not ignore the secret file names above |
| hooks installed | Git not pointed at the tracked hooks; a hook that does not call commit-checks; a hook whose part above the `# --- repository checks ---` line differs from the pinned release's `templates/githooks/` file, or that lacks the line (what sits below it is the repository's own) |
| verify script | A `scripts/verify_commit.sh` whose body does not run from `main()`; see [docs/checks.md](docs/checks.md#the-verify-script-runs-from-a-function) |
| author addresses | Commit authors, committers and tag authors that are not the GitHub noreply address (public and going-public repositories). GitHub's own `noreply@github.com` is accepted as a commit's committer only, so pull requests merged on GitHub pass without `email_allow` |
| visibility | The settings file disagrees with what GitHub says (CI only) |
| links | Relative Markdown links that do not point at a tracked file or folder, with exact case |
| decision records | Records in `docs/decisions/` (`NNN-title.md`) or `docs/adr/` (`NNNN-title.md`), and their index, that break the format (title, `Status: Active · Date` line, four headings, no em dash); `Retired` fails, because a record that no longer applies is deleted. Both folders at once fail |
| decision record citations | In a repository with decision records, a `D-NNN` (with `docs/decisions/`) or `ADR-NNNN` (with `docs/adr/`) in any tracked text file (except `CHANGELOG.md`) with no record of that number. Cite another repository's record in words (`handbook decision record 19`), or cover the line with an `allow` entry for `adr-cites` |
| README shape | The root `README.md` with a first line that is not a level-1 heading, a badge image, a horizontal rule outside code fences, more than 100 lines (`readme_max_lines` changes the limit), or, where a `LICENSE` file exists, a last `##` section that is not the license |
| AGENTS.md shape | A root `AGENTS.md` without the title `# AGENTS.md`, one paragraph, `## Commands` (opening with the two set lines) and `## Rules` as its first sections, or longer than 60 lines; any other section not allowed by name. See [docs/checks.md](docs/checks.md#agentsmd-keeps-one-shape) |
| Waiting items | A root `ROADMAP.md` with an item under `## Waiting` that does not say what notices the end of its wait, as `Watch: …`. See [docs/checks.md](docs/checks.md#a-waiting-roadmap-item-names-its-watch) |
| changelog length | An unreleased changelog section with too many bullets, or with one that is too long. Off unless `.commit-checks.json` sets a limit; see [docs/checks.md](docs/checks.md#unreleased-changelog-entries-stay-short) |
| CI secret | At push, in a public or going-public repository whose workflow reads `COMMIT_CHECKS_PRIVATE_NAMES`: that secret missing or older than the local private-names list. See [docs/checks.md](docs/checks.md#the-ci-secret-is-checked-before-a-push) |
| last CI run (a notice, never a refusal) | At push to the default branch: a workflow whose last finished run there failed. See [docs/checks.md](docs/checks.md#a-push-says-when-the-last-ci-run-failed) |
| release tested | At push of a version tag to github.com: a workflow of the default branch that has not passed on the code in the release. See [docs/checks.md](docs/checks.md#a-release-waits-for-its-tests-on-github) |
| house style | Promotional and filler phrasing, em dashes and headings out of sentence case in Markdown, plus any other Vale alert or warning (all but a missing-grammar notice); see [docs/house-style.md](docs/house-style.md) |
| versions | A CHANGELOG whose top release differs from the version source; a `release.also` source that holds another version; a build number (`release.build`) not higher than at the highest release tag; code changed under a released tag (files `docs_only` counts as docs never count). A shallow clone that may lack the tag prints a notice |
| release tags | Lightweight release tags |
| commit messages | Subjects that are not Conventional Commits |
| session links | A commit or tag message with a `Claude-Session:` line or a link to a Claude Code session. See [docs/checks.md](docs/checks.md#a-message-links-to-no-ai-session) |
| settings keys | Swift apps with a `settings_keys` setting: a stored-setting key that is not registered, a registered key gone from the code, a retired key whose migration is missing |
| installed npm packages | In a repository with a tracked `package-lock.json`, a package in `node_modules` beside it whose version differs from the lockfile, or that is missing or has an unreadable `package.json` (`npm ci` fixes it). Optional packages npm skipped pass; a missing `node_modules` gives a notice. Reads the files only: no npm, no network |
| rule globs | A `.agents/rules/*.md` rule with `trigger: glob` whose `globs` or `glob` (comma list, braces expand) matches no tracked file. A pattern without `/` matches file names at any depth; one with `/` matches from the repository root, and `**` spans folders. Runs only when the repository tracks such rules |
| Swift file names | Tracked `.swift` files that are not PascalCase (`Type.swift`, `Type+Extension.swift`); `main.swift` and `Package.swift` are excepted. Runs only when Swift files are tracked |
| binary media | Staged images, audio, video and archives not matched by `binary_allow`. Off unless `.commit-checks.json` has that key |
| plain-text dashes | An em dash in `*.yml`, `*.yaml`, `*.sh`, `*.toml` or `*.svg` (Vale does not read them), outside `docs/private/`; use a spaced en dash |
| log privacy | A Swift log value marked `privacy: .public` or `%{public}` without a same-line `// public: <reason>` comment |

## Requirements

`git` and Python 3.9 or newer (the one that ships with macOS works; a machine can name a newer one with `git config --global commit-checks.python`, see [Settings](docs/settings.md#choosing-the-python)). The scanner, [betterleaks](https://github.com/betterleaks/betterleaks) 2.0.3, and [Vale](https://vale.sh) 3.33.1, which the house-style check runs, come from `scripts/commit-checks install-tools`, which downloads each release archive and checks its SHA-256; neither is taken from `PATH`. A public or going-public repository whose workflow reads the private-names secret also needs a signed-in `gh` to push ([why](docs/checks.md#the-ci-secret-is-checked-before-a-push)). Nothing else.

## Install

1. Add `.commit-checks.json` at the repository root:

   ```json
   {
     "version": "<the latest release tag, such as vX.Y.Z>",
     "commit": "<the full 40-character commit ID of that tag>",
     "source": "https://github.com/OWNER/commit-checks.git",
     "visibility": "public",
     "email_allow": [],
     "allow": []
   }
   ```

   `visibility` is `private`, `public` or `going-public`. The last two also check author addresses and need the private-names list.
2. Copy `templates/loader.py` to `scripts/commit-checks` (executable), the three files in `templates/githooks/` to `.githooks/`, and `templates/install-hooks.sh` to `scripts/install-hooks.sh`. Public repositories also copy `templates/workflows/commit-checks.yml` to `.github/workflows/`.
3. Run `scripts/install-hooks.sh` (it also runs `scripts/commit-checks install-tools`), and call `scripts/commit-checks verify` from `scripts/verify_commit.sh`.

## Using it yourself

The safety checks suit any project: secrets, home paths, emails, secret files, merge markers and links. The house style, README shape, `AGENTS.md` shape, decision-record format and commit subjects are my own choices.

To keep the safety checks alone, turn the others off in `.commit-checks.json`: `"vale": {"globs": []}` for the house style, `"conventional_commits": false` for commit subjects, and [`allow` entries](docs/settings.md) for `readme-shape`, `agents-shape`, `roadmap-watch` and `dashes-plain` (em dashes in scripts and config files). Decision records are only checked if you have them. To change the rules themselves, fork the repository; the license is MIT.

## Reference

- [docs/checks.md](docs/checks.md): how each check scans, the verify-script rule, and what the hooks cannot stop.
- [docs/house-style.md](docs/house-style.md): the wording rules, allowing a name, and the paragraph to copy into `CONTRIBUTING.md`.
- [docs/settings.md](docs/settings.md): how the loader finds the pinned release, allowing a finding, and every setting.
- [docs/commands.md](docs/commands.md): every command, opening and releasing a version, docs-only skips, roll-out and pins.

## License

MIT.

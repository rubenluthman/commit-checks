# Settings

How the loader finds the pinned release, and every key of `.commit-checks.json`.

## Loading the pinned release

The loader gets the exact pinned version, from a local clone named by `COMMIT_CHECKS_PATH` or `git config --global commit-checks.path`, or else from `source`, and fails if the tag does not point at the pinned commit ID. `verify` fails when the repository's loader differs from the pinned release's template.

## Choosing the Python

The loader runs the checks on the Python that started it, normally the `python3` on `PATH`. A machine can name another: `git config --global commit-checks.python /absolute/path/to/python`. The value is an absolute path to an executable that takes Python's options (a Python, or a launcher script that passes them on); `~` is expanded. The loader reads it on every run and runs `run_checks.py` directly under it, so the choice costs no extra Python start. With the setting absent, nothing changes: CI and machines that do not set it run as before.

A value that is relative, missing, not a file or not executable, or an executable the system refuses to start, prints one line and the checks run on the Python that started the loader:

```text
commit-checks: commit-checks.python names <path>, which cannot run (<reason>); using <that Python>
```

A named Python that starts and then fails, for example one that crashes or exits 1, fails the hook. The loader does not probe it first, because a probe would cost a Python start on every hook, and it never falls back after the checks have started.

## Allowing a finding

Add an entry to `allow` with a rule (a betterleaks rule ID, or a check name such as `secrets`, `emails` or `secret-files`), a path pattern and a written reason. All three are required. Inline `betterleaks:allow` and `gitleaks:allow` comments and `.betterleaksignore` and `.gitleaksignore` files are ignored on purpose.

For an extra section in `AGENTS.md`, the rule is `agents-section:` and the section's name:

```json
{"rule": "agents-section:Font work", "path": "AGENTS.md", "reason": "only this repository builds fonts"}
```

A project with a layout of its own leaves [the `AGENTS.md` check](checks.md#agentsmd-keeps-one-shape) with one entry, which also covers every section:

```json
{"rule": "agents-shape", "path": "AGENTS.md", "reason": "keeps its own layout"}
```

The tools folder is `COMMIT_CHECKS_TOOLS_DIR`, else `~/.cache/commit-checks/tools`.

## Other settings

- `visibility`: `private`, `public` or `going-public`, required. The last two turn on the author-address and private-names checks.
- `email_allow`: a list of regular expressions for commit and tag addresses that may stand beside the GitHub noreply address in a public or going-public repository.
- `self`: `true` only in the commit-checks repository itself, whose loader and hooks are the templates others are compared with.
- `release`: `{"source": {"type": "package-json|xcode|pyproject|plist|regex", "path": "...", "pattern": "..."}, "changelog": "CHANGELOG.md", "code": ["*.swift"]}` turns on the version checks. `also` (optional) lists more sources of the same shape that must hold the same version, with the extra type `package-lock`; see [Opening and releasing a version](commands.md#opening-and-releasing-a-version). `code` lists the file patterns that count as code under a released tag (default: every file). Files that `docs_only` counts as docs never count as code, even under a matching pattern; see [Skipping builds on docs changes](commands.md#skipping-builds-on-docs-changes).
- `release.build`: `{"type": "xcode-build|plist-build|regex", "path": "...", "pattern": "..."}` (optional, next to `release.source`) keeps a build counter that rises with each release. `xcode-build` reads `CURRENT_PROJECT_VERSION` in a `.pbxproj` or JSON `project.xcproj`; `plist-build` reads `CFBundleVersion`. A `regex` with one group splits the value on dots (`1.2` is `(1, 2)`); with several groups each group is one integer, so a font uses `(?s)<key>versionMajor</key>\s*<integer>(\d+)</integer>.*?<key>versionMinor</key>\s*<integer>(\d+)</integer>`. The check compares the staged number with the file at the highest `vX.Y.Z` or `X.Y.Z` tag: it fails when the number is lower, or equal while the version differs from the tag's. It passes when there is no tag or the file is new. A value that is not digits, or more than one distinct value, fails.
- `binary_allow`: a list of path globs (the whole repository-relative path; `*` also crosses `/`) for the binary-media check, for example `["static/*.png"]`. An empty list turns the check on with nothing allowed. Without the key the check is off.
- `links_exclude`: path patterns the link check skips.
- `readme_max_lines`: the most lines the root `README.md` may have (default 100); see [the README shape check](checks.md#the-readme-keeps-one-shape).
- `changelog_max_bullets` and `changelog_max_characters`: the most bullets the changelog's unreleased section may have, and the most characters each may have. Without them the check is off; see [the changelog check](checks.md#unreleased-changelog-entries-stay-short).
- `adr_exempt`: record numbers that keep an old format and skip the heading check, written as in the file names: `"015"` in `docs/decisions/`, `"0015"` in `docs/adr/`.
- `vale`: `{"globs": ["*.md"], "exclude": []}` picks the files Vale checks. A repository without a `.vale.ini` gets [the house style](house-style.md). The check runs the Vale 3.33.1 that `install-tools` installs, never one on `PATH`. A repository with a `CONTRIBUTING.md` gets a notice instead of a failure when it is missing locally; CI always fails. To leave the house style, set `"vale": {"globs": []}`, which turns the check off (Vale is then not needed), or add a `.vale.ini` whose sections name no `HouseStyle`, which replaces it with your own rules.
- `annotated_tags_from`: a version such as `0.1.10`; release tags below it may stay lightweight. `pre-push` applies the same rule to release tags being pushed, so a lightweight one is stopped before it reaches the remote.
- `test`: the repository's full gate command, as a shell command line run from the repository root (for example `./scripts/verify_commit.sh`). With it, `pre-push` refuses a push whose tree has not passed it; see [The test gate](commands.md#the-test-gate). Without it nothing changes.
- `own_name`: the repository's own name; list lines that match all of it are skipped, so a project that is not public yet passes on its own name. See [Private names](#private-names).
- `conventional_commits`: `false` turns the subject check off. `subject_max`: a number limits the subject length.

## Settings keys and log privacy

Both checks are for Swift code and read the staged files.

**log-privacy** runs in every repository with tracked `*.swift` files. A line containing `privacy: .public` or `%{public}` must carry a comment on the same line, `// public: <reason>`, with a reason. Turn it off only with an `allow` entry for the rule `log-privacy`.

**settings-keys** runs only when `.commit-checks.json` has a `settings_keys` object. Removing or renaming a stored setting without a migration silently loses users' settings, so the register must say what happened to each key:

```json
"settings_keys": {
  "paths": ["App/*.swift"],
  "live": ["showBadge", "selectedTab"],
  "retired": [{"key": "badge", "migration": "migrateBadgeKey", "reason": "renamed to showBadge"}],
  "system": ["AppleInterfaceStyle"]
}
```

- `paths`: globs of tracked Swift files to read.
- `live`: keys the app stores today.
- `retired`: keys no longer stored. `migration` is a name (a function, for example) that must appear in code under `paths`; comments do not count.
- `system`: keys the app only reads.

The check finds keys in `@AppStorage("…")`, `@SceneStorage("…")`, `UserDefaults` calls such as `set`, `object`, `string` and `removeObject` with `forKey: "…"`, and apple-dev-support's `FolderBookmark(key: "…")`. A key passed as a constant (`@AppStorage(Keys.tab)`, `forKey: Keys.tab.rawValue`) is looked up among the string constants and enum raw values in the same files. It ignores `CodingKeys` and dictionary calls such as `removeValue(forKey:)`. A key built at run time cannot be seen.

It fails when a key in code is in no list, when a `live` key is no longer in code, when a retired entry's migration is not found, and when a key is listed twice. A glob that matches no tracked file is an error.

## Private names

One regular expression per line in Go's RE2 syntax (no lookahead, no backreference), case-insensitive, `#` for comments. A line the scanner cannot read stops every scan with an error that gives the line's place in the list, comments and blank lines not counted, and never quotes it. The list lives outside every repository: `~/.config/commit-checks/private-names` on a developer machine, or the `COMMIT_CHECKS_PRIVATE_NAMES` secret in CI. A public or going-public repository fails when the list is missing or empty.

Three files beside the list add to it, and each may be missing. Their names are the list's, with an ending:

| File | Holds |
|---|---|
| `private-names-github.json` | The names of your private repositories, as GitHub last gave them; `pre-push` writes it. See [docs/checks.md](checks.md#the-names-of-your-private-repositories-are-private) |
| `private-names-allowed` | Names of private repositories that may show, one per line; `NAME in REPOSITORY …` limits where |
| `private-names-published` | Full IDs of public commits that `history` accepts, one per line. See [docs/checks.md](checks.md#published-commits) |

### A repository's own name

A private project written as going public is on the list, and would fail on its own name in nearly every file. Set `own_name` in `.commit-checks.json` to the project's name, one non-empty string:

```json
{ "visibility": "going-public", "own_name": "Example Project" }
```

Every list line that matches the whole name (the same case-insensitive match, from the first character to the last) is skipped, on every scan: staged changes, files, commit messages, pushed commits, `ci`, `history`, a worktree and `scan-archive`. A line that matches only part of the name stays, so another project's name still fails.

- A line is skipped whole, so keep one project on each list line. A line that covers two projects would let both through.
- A name that matches no line is an error, and so is a line Python cannot read as a pattern. The message never quotes a line.
- A private repository may set it; the list applies there only to `history`. A public repository with `own_name` is an error.
- When the repository opens: take the name off the list, remove `own_name`, and set `"visibility": "public"`. The full check then runs over everything before anyone can read it.

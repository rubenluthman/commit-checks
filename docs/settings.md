# Settings

How the loader finds the pinned release, and every key of `.commit-checks.json`.

## Loading the pinned release

The loader gets the exact pinned version, from a local clone named by `COMMIT_CHECKS_PATH` or `git config --global commit-checks.path`, or else from `source`, and fails if the tag does not point at the pinned commit ID. `verify` fails when the repository's loader differs from the pinned release's template.

## Allowing a finding

Add an entry to `allow` with a rule (a betterleaks rule ID, or a check name such as `secrets`, `emails` or `secret-files`), a path pattern and a written reason. All three are required. Inline `betterleaks:allow` and `gitleaks:allow` comments and `.betterleaksignore` and `.gitleaksignore` files are ignored on purpose.

The tools folder is `COMMIT_CHECKS_TOOLS_DIR`, else `~/.cache/commit-checks/tools`.

## Other settings

- `release`: `{"source": {"type": "package-json|xcode|pyproject|plist|regex", "path": "...", "pattern": "..."}, "changelog": "CHANGELOG.md", "code": ["*.swift"]}` turns on the version checks. `also` (optional) lists more sources of the same shape that must hold the same version, with the extra type `package-lock`; see [Opening and releasing a version](commands.md#opening-and-releasing-a-version). `code` lists the file patterns that count as code under a released tag (default: every file). Files that `docs_only` counts as docs never count as code, even under a matching pattern; see [Skipping builds on docs changes](commands.md#skipping-builds-on-docs-changes).
- `release.build`: `{"type": "xcode-build|plist-build|regex", "path": "...", "pattern": "..."}` (optional, next to `release.source`) keeps a build counter that rises with each release. `xcode-build` reads `CURRENT_PROJECT_VERSION` in a `.pbxproj` or JSON `project.xcproj`; `plist-build` reads `CFBundleVersion`. A `regex` with one group splits the value on dots (`1.2` is `(1, 2)`); with several groups each group is one integer, so a font uses `(?s)<key>versionMajor</key>\s*<integer>(\d+)</integer>.*?<key>versionMinor</key>\s*<integer>(\d+)</integer>`. The check compares the staged number with the file at the highest `vX.Y.Z` or `X.Y.Z` tag: it fails when the number is lower, or equal while the version differs from the tag's. It passes when there is no tag or the file is new. A value that is not digits, or more than one distinct value, fails.
- `binary_allow`: a list of path globs (the whole repository-relative path; `*` also crosses `/`) for the binary-media check, for example `["static/*.png"]`. An empty list turns the check on with nothing allowed. Without the key the check is off.
- `links_exclude`: path patterns the link check skips.
- `readme_max_lines`: the most lines the root `README.md` may have (default 100); see [the README shape check](checks.md#the-readme-keeps-one-shape).
- `adr_exempt`: record numbers that keep an old format and skip the heading check, written as in the file names: `"015"` in `docs/decisions/`, `"0015"` in `docs/adr/`.
- `vale`: `{"globs": ["*.md"], "exclude": []}` picks the files Vale checks. A repository without a `.vale.ini` gets [the house style](house-style.md). The check needs Vale 3.30.0 or later. A repository with a `CONTRIBUTING.md` gets a notice instead of a failure when Vale is missing or older locally; CI always fails.
- `annotated_tags_from`: a version such as `0.1.10`; release tags below it may stay lightweight. `pre-push` applies the same rule to release tags being pushed, so a lightweight one is stopped before it reaches the remote.
- `test`: the repository's full gate command, as a shell command line run from the repository root (for example `./scripts/verify_commit.sh`). With it, `pre-push` refuses a push whose tree has not passed it; see [The test gate](commands.md#the-test-gate). Without it nothing changes.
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

One regular expression per line, case-insensitive, `#` for comments. The list lives outside every repository: `~/.config/commit-checks/private-names` on a developer machine, or the `COMMIT_CHECKS_PRIVATE_NAMES` secret in CI. A public or going-public repository fails when the list is missing or empty.

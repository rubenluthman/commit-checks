# The house style

The `vale` check applies the [Vale](https://vale.sh) rules that ship with the pinned release, so a repository loads the wording, punctuation and heading rules with the checks and pins nothing else.

This is one author's house style, maintained for their own repositories. The rules change when those repositories need it. Anyone may use them under the MIT license. Requests to change or add rules are not taken; fork the package to change one.

## Rules

| Rule | Checks | Reason |
| :--- | :--- | :--- |
| `HouseStyle.Promotional` | Promotional and generic phrasing, such as `seamless` or `cutting-edge` | Claims of quality without evidence tell the reader nothing. Name the property or behavior instead. |
| `HouseStyle.Filler` | Vague filler and stock figures of speech, such as `delve` or `testament to` | Padding delays the fact the sentence is there to state. |
| `HouseStyle.Dashes` | The em dash (U+2014), including code spans, comments and string literals | House typography uses a spaced en dash ( – ), as in Swedish and British usage. |
| `HouseStyle.Headings` | Markdown headings that break sentence case, at `error` level | American technical style guides write headings in sentence case. One convention keeps every document consistent. |

Rules live only in `commit_checks/styles/HouseStyle/*.yml`; every rule needs a `message` stating its reason. `Promotional` and `Filler` skip code spans, fenced blocks and Swift string literals, and check Swift comments. `Dashes` uses the `raw` scope, so it also covers code and string literals; write the escape `\u{2014}` in Swift when the character itself is needed.

`Headings` fails a heading on any miscased word. It capitalizes the first word and the first word after a colon, and it skips code spans, numbered prefixes like `2.` or `1.2`, acronyms, CamelCase words and file names. It reads only Markdown headings, so body text and commit messages are not affected. The rules list only names shared across projects. A repository allows its own names (a product, a library, a font family), a multi-word one included, once, in its own `.vale.ini` under `[*.md]`: `TokenIgnores = (\bExample(?: Kit)?\b)`. When one name starts another, write them as one entry with an alternation, as here. Vale then reads each name like a code span and still checks the rest of the heading, so `Example Kit Release Notes` is flagged and `Example Kit overview` passes. For a single heading, the inline comment pair `<!-- vale HouseStyle.Headings = NO -->` before it and `<!-- vale HouseStyle.Headings = YES -->` after it also works. Do not use Vale vocabulary files for this: with any vocabulary present, Vale also flags headings that contain a comma or a capitalized word after a colon. Wrap the quoted title of a work in backticks to keep its own capitals. The same holds for a heading that is a lowercase project name, such as a README title: write `` # `my-project` ``.

## Settings in a repository

To leave the house style, set `"vale": {"globs": []}` in `.commit-checks.json`, which turns the check off, or add a `.vale.ini` whose sections name no `HouseStyle`, which replaces it with your own rules.

With no `.vale.ini`, the check applies every rule to the tracked Markdown files at `error` level. To allow names, check more file types or change `MinAlertLevel`, add a `.vale.ini`. It needs a `StylesPath` and no `Packages` line:

```ini
StylesPath = .vale/styles
MinAlertLevel = error

[*.md]
BasedOnStyles = HouseStyle
TokenIgnores = (\bExample(?: Kit)?\b)
```

The `vale` setting in `.commit-checks.json` picks the files (`*.md` by default), and the `.vale.ini` sections pick the rules for them. Both the text and the `.vale.ini` are read as they are staged; the styles in your `StylesPath` are read from disk. To check a file type with one rule alone, turn that rule on in a section with no `BasedOnStyles`:

```ini
[*.{ts,js,svelte,css,html,json,sql}]
HouseStyle.Dashes = YES
```

In `.txt` files `Promotional`, `Filler` and `Dashes` run, and `Headings` never does. In `.py` files `Dashes` reads everything, while `Promotional` and `Filler` read `#` comments and docstrings, not strings or code.

Vale reads the comments of a code file with a grammar, which the check installs into the `StylesPath` with `vale sync` when the `.vale.ini` changes; the first install needs network access. Without the grammar, Vale guesses comments from their delimiters and misses one-line docstrings and the comments after them. Add the `StylesPath` folder to `.gitignore`, or only its `config/grammars` when the repository keeps styles of its own there. Add local rules only for checks the house style does not have. A rule of the repository's own with the same style and file name as a bundled one is not read.

## Local runs without Vale

In a repository with a `CONTRIBUTING.md`, a missing Vale is a notice and a skip on a local run, and CI still runs the check. Any other repository fails. A Vale installed by a package manager is not used: run `scripts/commit-checks install-tools`, which installs the pinned release.

## House style paragraph

Copy the paragraph below verbatim into `CONTRIBUTING.md` (or `docs/` when the repository has none). Keep the two marker lines: `roll-out` replaces the block between them with the paragraph of the release it moves a repository to, so the copy stays current without an edit. It also marks an unmarked copy of an earlier wording. A copy you reworded is left alone, with a note. See [roll-out](commands.md#rolling-out-a-release).

<!-- house-style-paragraph:start -->
This project follows a shared house style for wording, punctuation, and headings. It asks for concrete properties instead of claims of quality, and for facts instead of filler. Parenthetical breaks require a spaced en dash ( – ) instead of an em dash, following Swedish and British typographic standards. Headings use sentence case, as in American technical style guides. [Vale](https://vale.sh) enforces these checks via the [commit-checks](https://github.com/rubenluthman/commit-checks) package, and each rule's message gives its reason.
<!-- house-style-paragraph:end -->

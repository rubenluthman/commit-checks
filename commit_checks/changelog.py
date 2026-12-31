"""The changelog's version headings, as `open`, `release` and the changelog-length check read them, and that check."""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from . import docs
from .errors import Finding

VERSIONED = re.compile(r"^## \[v?(\d+\.\d+\.\d+)[^\]\s]*\](.*)$", re.M)
UNRELEASED = re.compile(r"^## \[Unreleased\][ \t]*$", re.M)
OPENED = re.compile(r"^\s*-\s*Unreleased\s*$")  # what follows the version in its heading
DATED = re.compile(r"^\s*-\s*\d{4}-\d{2}-\d{2}\s*$")

CHECK = "changelog-length"
MAX_BULLETS = "changelog_max_bullets"
MAX_CHARACTERS = "changelog_max_characters"
NESTED = re.compile(r"^\s+[-*+] ")


def is_open(rest: str) -> bool:
    """Whether a version heading that ends in `rest` stands over unreleased work: `- Unreleased`, or no date."""
    return not rest.strip() or bool(OPENED.match(rest))


def _open_sections(lines: List[Tuple[int, str]]) -> Tuple[List[List[Tuple[int, str]]], Optional[int]]:
    """The lines under each unreleased heading: `[Unreleased]`, and the first version when `is_open` says so. Also the
    line number of a heading above the first dated version that is neither, so nobody can tell what is under it."""
    sections: List[List[Tuple[int, str]]] = []
    reading = past = False
    for number, text in lines:
        if not docs.SECTION_HEADING.match(text):
            if reading:
                sections[-1].append((number, text))
            continue
        version = VERSIONED.match(text)
        reading = bool(UNRELEASED.match(text)) or (not past and bool(version) and is_open(version.group(2)))
        if reading:
            sections.append([])
        elif not past and text.startswith("## ") and not (version and DATED.match(version.group(2))):
            return sections, number
        past = past or bool(version)
    return sections, None


def _entries(section: List[Tuple[int, str]]) -> List[Tuple[int, bool, str]]:
    """(line number, whether it is a top-level bullet, text on one line) of every bullet. A nested bullet is an entry of
    its own; a line that continues a bullet belongs to it, also after a blank line when it is indented."""
    out: List[Tuple[int, bool, str]] = []
    joins = False
    for number, text in section:
        nested = bool(NESTED.match(text))
        if nested or docs.TOP_ITEM.match(text):
            out.append((number, not nested, text.strip()[2:].strip()))
            joins = True
        elif not text.strip():
            joins = False
        elif out and not text.startswith("#") and (joins or text[0] in " \t"):
            out[-1] = out[-1][:2] + (out[-1][2] + " " + text.strip(),)
    return out


def check_changelog_length(ctx) -> List[Finding]:
    """The unreleased section keeps to the limits the settings give: so many bullets, each so many characters, where a
    link's address does not count. Without a limit in the settings nothing is read."""
    most, longest = ctx.settings.data.get(MAX_BULLETS), ctx.settings.data.get(MAX_CHARACTERS)
    if most is None and longest is None:
        return []
    path = (ctx.settings.data.get("release") or {}).get("changelog", "CHANGELOG.md")  # check_versions refused a bad block
    out: List[Finding] = []

    def add(line: int, message: str) -> None:
        out.append(Finding(CHECK, path, line, message, CHECK))

    if path not in ctx.index_paths():
        add(0, "the settings limit the changelog's length, but the file is missing")
        return [f for f in out if not ctx.allowed(f)]
    sections, unread = _open_sections(docs._outside_code(docs._index_lines(ctx, path)))
    if unread is not None:
        add(unread, "cannot tell whether this section is released: write \"## [X.Y.Z] - Unreleased\", \"## [Unreleased]\" or \"## [X.Y.Z] - YYYY-MM-DD\"")
    for section in sections:
        entries = _entries(section)
        top = [number for number, is_top, _text in entries if is_top]
        if most is not None and len(top) > most:
            add(top[most], "the unreleased section has %d bullets, over the limit of %d: leave out what a user would not notice and join bullets about the same thing, or raise %s in .commit-checks.json" % (len(top), most, MAX_BULLETS))
        for number, _is_top, text in entries:
            length = len(docs.INLINE.sub("]", text))
            if longest is not None and length > longest:
                add(number, "the bullet has %d characters, over the limit of %d: say what changes for the user and move the rest into docs/, or raise %s in .commit-checks.json" % (length, longest, MAX_CHARACTERS))
    return [f for f in out if not ctx.allowed(f)]

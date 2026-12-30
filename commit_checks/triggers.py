"""Which pushes a GitHub workflow runs on: the `on.push` part of its file, read with the standard library.

Only the YAML that part uses is read: maps, block and flow lists, quoted and plain words, comments, and a list named
with an anchor. Anything else raises `Unreadable`, and the caller then judges the workflow without its filters."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

FILTERS = ("branches", "branches-ignore", "tags", "tags-ignore", "paths", "paths-ignore")
KEY = re.compile(r"""("[^"]*"|'[^']*'|[\w-]+)\s*:(?:\s+(.*))?$""")
ANCHOR = re.compile(r"&([\w-]+)\s*(.*)$")


class Unreadable(Exception):
    pass


def _uncomment(line: str) -> str:
    quote = ""
    for i, c in enumerate(line):
        if quote:
            quote = "" if c == quote else quote
        elif c in "\"'" and (i == 0 or line[i - 1] in " \t[,"):
            quote = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def _word(text: str) -> str:
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'":
        inner = text[1:-1]
        if text[0] in inner or "\\" in inner:
            raise Unreadable(text)
        return inner
    if not text or text[0] in "\"'[]{}&*|>%@`!":  # a plain word cannot start with these
        raise Unreadable(text)
    return text


def _flow(text: str) -> List[str]:
    if not text.endswith("]"):
        raise Unreadable(text)
    items = re.findall(r"""\s*("[^"]*"|'[^']*'|[^,"']+)\s*(?:,|$)""", text[1:-1])
    if re.sub(r"\s", "", ",".join(items)) != re.sub(r"\s", "", text[1:-1]).rstrip(","):
        raise Unreadable(text)
    return [_word(i) for i in items if i.strip()]


class _Block:
    """The lines of the `on:` part as (indent, text)."""

    def __init__(self, lines: List[Tuple[int, str]]):
        self.lines = lines
        self.at = 0
        self.anchors: Dict[str, List[str]] = {}

    def value(self, text: str, indent: int):
        """A key's value: what follows it on the line, else the lines below it that sit deeper."""
        named = ANCHOR.match(text)
        if named:
            found = self.value(named.group(2), indent)
            self.anchors[named.group(1)] = found
            return found
        if text.startswith("*"):
            if text[1:] not in self.anchors:
                raise Unreadable(text)
            return self.anchors[text[1:]]
        if text.startswith("["):
            return _flow(text)
        if text in ("{}", "null", "~"):
            return None
        if text:
            return _word(text)
        if self.at < len(self.lines):
            deeper, first = self.lines[self.at]
            if deeper > indent or (deeper == indent and first.startswith("- ")):
                return self.items(deeper) if first.startswith("- ") else self.map(deeper)
        return None

    def items(self, indent: int) -> List[str]:
        out = []
        while self.at < len(self.lines) and self.lines[self.at][0] == indent and self.lines[self.at][1].startswith("- "):
            out.append(_word(self.lines[self.at][1][2:]))
            self.at += 1
        if self.at < len(self.lines) and self.lines[self.at][0] > indent:
            raise Unreadable(self.lines[self.at][1])
        return out

    def map(self, indent: int) -> dict:
        out = {}
        while self.at < len(self.lines) and self.lines[self.at][0] >= indent:
            here, text = self.lines[self.at]
            found = KEY.match(text)
            if here != indent or not found:
                raise Unreadable(text)
            self.at += 1
            if found.group(1) in ("schedule", "workflow_dispatch", "workflow_call", "repository_dispatch"):
                while self.at < len(self.lines) and (self.lines[self.at][0] > indent or self.lines[self.at][1].startswith("- ")):
                    self.at += 1  # their values hold other shapes, and none of them is a push
                out[found.group(1)] = None
                continue
            out[found.group(1).strip("\"'")] = self.value(found.group(2) or "", indent)
        return out


def push_filters(text: str) -> Optional[Dict[str, List[str]]]:
    """The filters of the workflow's push trigger, {} for a push trigger with none, None for no push trigger."""
    lines: List[Tuple[int, str]] = []
    inside = False
    for raw in text.splitlines():
        line = _uncomment(raw)
        if not line.strip():
            continue
        if inside and "\t" in line[:len(line) - len(line.lstrip())]:
            raise Unreadable(line)
        body = line.lstrip(" ")
        indent = len(line) - len(body)
        if indent == 0 and not (inside and body.startswith("- ")):
            if inside:
                break
            inside = re.match(r"""(on|"on"|'on')\s*:""", body) is not None
        if inside:
            lines.append((indent, body))
    if not lines:
        raise Unreadable("no on: key")
    on = _Block(lines).map(0)
    events = next(iter(on.values()))
    if isinstance(events, str):
        events = [events]
    if isinstance(events, list):
        return {} if "push" in events else None
    if not isinstance(events, dict):
        raise Unreadable("on:")
    if "push" not in events:
        return None
    push = events["push"]
    if push is None:
        return {}
    if not isinstance(push, dict) or any(k not in FILTERS for k in push):
        raise Unreadable("push:")
    return {k: [v] if isinstance(v, str) else list(v or []) for k, v in push.items()}


def _pattern(glob: str) -> "re.Pattern":
    out = ""
    i = 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] in "?+" and out:
            out, i = out + glob[i], i + 1
        elif glob[i] == "[" and "]" in glob[i:]:
            end = glob.index("]", i) + 1
            out, i = out + glob[i:end], end
        else:
            out, i = out + re.escape(glob[i]), i + 1
    try:
        return re.compile(out)
    except re.error:
        raise Unreadable(glob)


def matches(name: str, globs: List[str]) -> bool:
    """GitHub's rule: the last pattern that matches decides, and one that starts with `!` takes the name out."""
    found = False
    for glob in globs:
        if _pattern(glob.lstrip("!")).fullmatch(name):
            found = not glob.startswith("!")
    return found


def runs_on_branch(filters: Optional[Dict[str, List[str]]], branch: str) -> bool:
    if filters is None:
        return False
    if "branches" in filters:
        return matches(branch, filters["branches"])
    if "branches-ignore" in filters:
        return not matches(branch, filters["branches-ignore"])
    return not ("tags" in filters or "tags-ignore" in filters)  # with only a tag filter, no branch push starts it


def runs_on_files(filters: Dict[str, List[str]], files: List[str]) -> bool:
    if "paths" in filters:
        return any(matches(f, filters["paths"]) for f in files)
    if "paths-ignore" in filters:
        return any(not matches(f, filters["paths-ignore"]) for f in files)
    return True

"""Checks that repositories used to copy into their own verify scripts: rule globs, Swift file names,
staged binary media, em dashes in file types Vale does not read, the shape of the verify script, and hook drift.
"""
from __future__ import annotations

import fnmatch
import os
import re
from typing import List, Optional

from . import gitutil
from .errors import CheckError, Finding

RULES_DIR = ".agents/rules"
HOOK_MARKER = "# --- repository checks ---"
HOOKS = ("pre-commit", "commit-msg", "pre-push")


# ---------------------------------------------------------------- rule globs

def expand_braces(text: str) -> List[str]:
    """`a/*.{x,y}` becomes `a/*.x` and `a/*.y`; nested and repeated groups expand too."""
    results = [text]
    while True:
        expanded = []  # type: List[str]
        found = False
        for s in results:
            m = re.search(r"\{([^{}]*)\}", s)
            if m:
                found = True
                for opt in m.group(1).split(","):
                    expanded.append(s[:m.start()] + opt.strip() + s[m.end():])
            else:
                expanded.append(s)
        results = expanded
        if not found:
            return results


def split_globs(value: str) -> List[str]:
    """Split a rule's value on commas outside `{}`; strip spaces and drop empty items."""
    items = []  # type: List[str]
    depth = 0
    cur = ""
    for ch in value:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            items.append(cur)
            cur = ""
        else:
            cur += ch
    items.append(cur)
    return [i.strip() for i in items if i.strip()]


def _match_parts(pat: List[str], parts: List[str]) -> bool:
    if not pat:
        return not parts
    if pat[0] == "**":
        return any(_match_parts(pat[1:], parts[i:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], pat[0]) and _match_parts(pat[1:], parts[1:])


def glob_matches(pattern: str, path: str) -> bool:
    """A pattern without `/` matches the base name at any depth; one with `/` matches from the
    repository root. A `**` part matches zero or more folders; `*` never crosses `/`."""
    if "/" not in pattern:
        return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern)
    for prefix in ("./", "/"):
        if pattern.startswith(prefix):
            pattern = pattern[len(prefix):]
            break
    if pattern.endswith("/"):  # as in gitignore, `scripts/` is everything under that folder
        pattern = pattern.rstrip("/") + "/**"
    return _match_parts(pattern.split("/"), path.split("/"))


def _frontmatter(text: str) -> str:
    """The block between the leading `---` lines; the whole text when there is none."""
    m = re.match(r"\s*---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(\r?\n|$)", text, re.S)
    return m.group(1) if m else text


def _field(block: str, name: str) -> Optional[str]:
    m = re.search(r"^%s:[ \t]*(.*?)[ \t]*$" % re.escape(name), block, re.M)
    if not m:
        return None
    value = m.group(1).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value


def check_rule_globs(ctx) -> List[Finding]:
    """Every `trigger: glob` rule must match at least one tracked file, so a rename cannot orphan it."""
    paths = ctx.index_paths()
    rules = sorted(p for p in paths if p.startswith(RULES_DIR + "/") and p.endswith(".md") and "/" not in p[len(RULES_DIR) + 1:])
    if not rules:
        return []
    out = []  # type: List[Finding]
    for rule in rules:
        block = _frontmatter(ctx.staged_text(rule))
        if _field(block, "trigger") != "glob":
            continue
        values = [v for v in (_field(block, "globs"), _field(block, "glob")) if v]
        if not values:
            out.append(Finding("rule-globs", rule, 0, "trigger is glob but no pattern is set (use globs or glob)", "rule-globs"))
            continue
        raw = ", ".join(values)
        pats = [pat for v in values for item in split_globs(v) for pat in expand_braces(item) if pat]
        matched = any(glob_matches(pat, p) for pat in pats for p in paths)
        if not matched:
            out.append(Finding("rule-globs", rule, 0, "glob '%s' matches no tracked file" % raw, "rule-globs"))
    return [f for f in out if not ctx.allowed(f)]


# ---------------------------------------------------------------- Swift file names

SWIFT_NAME = re.compile(r"^[A-Z][A-Za-z0-9]*(\+[A-Z][A-Za-z0-9]*)*\.swift$")
SWIFT_EXCEPTIONS = {"main.swift"}
SWIFT_MANIFEST = re.compile(r"^Package(@swift-[0-9.]+)?\.swift$")


def check_swift_filenames(ctx) -> List[Finding]:
    out = []  # type: List[Finding]
    for p in ctx.index_paths():
        if not p.endswith(".swift"):
            continue
        base = p.rsplit("/", 1)[-1]
        if base in SWIFT_EXCEPTIONS or SWIFT_MANIFEST.match(base) or SWIFT_NAME.match(base):
            continue
        out.append(Finding("swift-filenames", p, 0, "Swift file name is not PascalCase (Type.swift or Type+Extension.swift)", "swift-filenames"))
    return [f for f in out if not ctx.allowed(f)]


# ---------------------------------------------------------------- binary media

BINARY_EXT = re.compile(
    r"\.(png|jpe?g|gif|webp|heic|heif|bmp|tiff?|ico|m4a|caf|wav|mp3|aac|flac|ogg|aiff?|mp4|mov|m4v|avi|mkv|webm"
    r"|zip|tar|tar\.gz|tgz|gz|bz2|xz|7z|rar)$", re.I)


def check_binary_media(ctx) -> List[Finding]:
    """Staged images, audio, video and archives fail unless `binary_allow` lists them. Off without that key."""
    allow = ctx.settings.data.get("binary_allow")
    if allow is None:
        return []
    if not any(BINARY_EXT.search(p) for p in ctx.staged_paths()):
        return []
    # Added or modified only: a rename of a file that is already tracked is not new media.
    paths = gitutil.split_z(gitutil.run(["diff", "--cached", "--name-only", "--diff-filter=AM", "-z"], ctx.root).stdout)
    out = []  # type: List[Finding]
    for p in paths:
        if BINARY_EXT.search(p) and not any(fnmatch.fnmatchcase(p, g) for g in allow):
            out.append(Finding("binary-media", p, 0, "staged binary media or archive (list it in binary_allow if it belongs here)", "binary-media"))
    return [f for f in out if not ctx.allowed(f)]


# ---------------------------------------------------------------- plain-text dashes

EM_DASH = chr(0x2014)
DASH_FILES = ["*.yml", "*.yaml", "*.sh", "*.toml", "*.svg"]


def check_dashes_plain(ctx) -> List[Finding]:
    """Vale does not read these file types, so the em dash rule is a plain search."""
    proc = gitutil.run(["grep", "--cached", "-I", "-l", "-z", "-e", EM_DASH, "--"] + DASH_FILES + [":!docs/private/*"],
                       ctx.root, ok=(0, 1))
    out = [Finding("dashes-plain", p, 0, "em dash found (use a spaced en dash)", "dashes-plain") for p in gitutil.split_z(proc.stdout)]
    return [f for f in out if not ctx.allowed(f)]


# ---------------------------------------------------------------- the verify script's shape

# A shell reads a script as it runs it. With the body in a function, and `exit` on the line that calls it, the shell
# has read everything it will ever read before the first command runs, so an edit during a long run cannot break it.
VERIFY_SCRIPT = "scripts/verify_commit.sh"
WRAP_OPEN = "main() {"
WRAP_CLOSE = "}"
WRAP_CALL = 'main "$@"; exit'
WRAP_CALLS = (WRAP_CALL, WRAP_CALL + " $?")


def _is_code(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def has_main_shape(text: str) -> bool:
    """Reads the shape of the lines, not the shell's parse: comments, blank lines and the shebang are ignored."""
    code = [line for line in text.split("\n") if _is_code(line)]
    return len(code) >= 3 and code[0] == WRAP_OPEN and code[-2] == WRAP_CLOSE and code[-1] in WRAP_CALLS


def wrap_verify_script(text: str) -> str:
    """The same script with its body in `main()`. The shebang and the comments under it stay first; every other line
    is kept as it is, not indented, so here-documents do not change. A script that has the shape, or holds no
    command, comes back unchanged."""
    lines = text.split("\n")
    start = 0
    while start < len(lines) and not _is_code(lines[start]):
        start += 1
    if has_main_shape(text) or start == len(lines):
        return text
    head = "".join(line + "\n" for line in lines[:start])
    body = "\n".join(lines[start:])
    if not body.endswith("\n"):
        body += "\n"
    return "%s%s\n%s%s\n%s\n" % (head, WRAP_OPEN, body, WRAP_CLOSE, WRAP_CALL)


def check_verify_script(ctx) -> List[Finding]:
    if VERIFY_SCRIPT not in ctx.index_paths() or has_main_shape(ctx.staged_text(VERIFY_SCRIPT)):
        return []
    f = Finding("verify-script", VERIFY_SCRIPT, 0, "the body is not run from a function: put it between a `%s` line and a `%s` "
                "line and end the script with `%s`" % (WRAP_OPEN, WRAP_CLOSE, WRAP_CALL), "verify-script")
    return [] if ctx.allowed(f) else [f]


# ---------------------------------------------------------------- hook drift

def _template_hook(hook: str) -> str:
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "githooks", hook)
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError as exc:
        raise CheckError("cannot read the hook template %s: %s" % (hook, exc))


def _is_marker(line: str) -> bool:
    return line.rstrip() == HOOK_MARKER


def marker_at(data: bytes) -> Optional[int]:
    """The byte offset of a hook's marker line, or None when it has none."""
    offset = 0
    for line in data.splitlines(keepends=True):
        if _is_marker(line.decode("utf-8", "replace")):
            return offset
        offset += len(line)
    return None


def _header(text: str) -> Optional[List[str]]:
    """The lines up to and including the marker line, or None when there is no marker."""
    lines = text.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        if _is_marker(line):
            return [l.rstrip() for l in lines[:i + 1]]
    return None


def hook_drift(ctx, hook: str, path: str) -> List[str]:
    """Problems with one hook file: its part above the marker must match the pinned release's template."""
    if ctx.settings.is_self:
        return []
    want = _header(_template_hook(hook))
    if want is None:
        raise CheckError("the hook template %s has no %r line" % (hook, HOOK_MARKER))
    with open(path, encoding="utf-8", errors="replace") as fh:
        have = _header(fh.read())
    if have is None:
        return [".githooks/%s has no '%s' line: copy templates/githooks/%s from the pinned release and put this repository's own "
                "commands below the marker" % (hook, HOOK_MARKER, hook)]
    if have != want:
        return [".githooks/%s differs from the pinned release's template above the '%s' line: copy the template's lines above "
                "it and keep this repository's own commands below" % (hook, HOOK_MARKER)]
    return []

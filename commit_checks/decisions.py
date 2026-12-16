"""`decisions rename`: move one repository's records from docs/adr/ to docs/decisions/ and rewrite every
citation and path in its tracked text files. A dry run unless --apply; it never commits."""
from __future__ import annotations

import json
import os
import posixpath
import re
import sys
from typing import Dict, List, NamedTuple, Set, Tuple

from . import gitutil
from .docs import ADR, DECISIONS
from .errors import CheckError
from .settings import SETTINGS_FILE

USAGE = "usage: commit-checks decisions rename [--apply]\n"
# Text that names something elsewhere and is left alone: a URL, and a path that goes through a named folder
# to another project's docs/adr/ (not `./`, `../`, `$ROOT/` or `**/`).
URL = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s<>()\[\]\"'`]+")
ELSEWHERE = re.compile(r"(?<![A-Za-z0-9_.$}{-])(?!\.\.?/)[A-Za-z0-9_.~-]+/docs/adr(?![A-Za-z0-9_-])[^\s<>()\[\]\"'`]*")
FOLDER = re.compile(r"(?<![A-Za-z0-9_-])docs/adr(?![A-Za-z0-9_-])")
# Paths from a neighboring folder, without `docs/`: adr/<record>, adr/README.md, or a link to the folder itself.
INDEX_LINK = re.compile(r"(?<![A-Za-z0-9_/-])((?:\.\.?/)*)adr/(?=README\.md)")
FOLDER_LINK = re.compile(r"(\]\(\s*<?|^ {0,3}\[[^\]\n]+\]:\s*<?)((?:\.\.?/)*)adr(?=/?(?:#[^)\s>]*)?(?:[)>\s]|$))", re.M)
# Forms the rewrite does not know. They are listed so that a person looks at them.
LEFTOVER = re.compile(r"ADRs?[ _-]?\d|ADR-N|(?<![A-Za-z0-9_-])adr/|\bADRs?\b|[Aa]rchitectur(?:e|al) [Dd]ecision [Rr]ecord|[Dd]ecision [Rr]ecord \d{4}")


class Edit(NamedTuple):
    path: str  # where the file is now
    new_path: str
    data: bytes
    cites: int
    paths: int


class Plan(NamedTuple):
    moves: List[Tuple[str, str]]
    edits: List[Edit]
    skipped: List[Tuple[str, int, str]]  # (file, line, text) left alone or not understood


def _moves(tracked: List[str]) -> List[Tuple[str, str]]:
    old, new = ADR.folder + "/", DECISIONS.folder + "/"
    records = [p for p in tracked if p.startswith(old)]
    if not records:
        raise CheckError("no tracked file in %s: nothing to rename" % old)
    if any(p.startswith(new) for p in tracked):
        raise CheckError("%s already has tracked files: finish that move by hand" % new)
    moves = []
    for p in sorted(records):
        name = p[len(old):]
        if p == ADR.index:
            moves.append((p, DECISIONS.index))
            continue
        m = ADR.file_name.match(name)
        if not m:
            raise CheckError("%s is neither a record (NNNN-title.md) nor the index: move it out of %s first" % (p, old))
        number = int(m.group(1))
        if number >= 10 ** DECISIONS.digits:
            raise CheckError("%s: number %d does not fit in three digits; nothing was changed" % (p, number))
        moves.append((p, "%s%03d%s" % (new, number, name[ADR.digits:])))
    return moves


def _either(names) -> str:
    """A pattern for any of the names, the longest first so that none matches as the start of another."""
    return "|".join(map(re.escape, sorted(names, key=len, reverse=True)))


class Rewriter:
    def __init__(self, moves: List[Tuple[str, str]], tracked: Set[str]):
        self.tracked = tracked
        self.names = {posixpath.basename(a): posixpath.basename(b) for a, b in moves if a != ADR.index}
        self.name = re.compile(r"(?<![A-Za-z0-9_-])(%s)(?![A-Za-z0-9_-])" % _either(self.names)) if self.names else None
        self.record_link = re.compile(r"(?<![A-Za-z0-9_/-])((?:\.\.?/)*)adr/(?=(?:%s)(?![A-Za-z0-9_-]))" % _either(self.names.values())) if self.names else None

    def _own(self, text: str, path: str, counts: Dict[str, int]) -> str:
        """Rewrite a stretch of text that names this repository's own records."""
        def cite(m):
            number = int(m.group(1))
            if number >= 10 ** DECISIONS.digits:
                return m.group(0)
            counts["cites"] += 1
            return "%s%03d" % (DECISIONS.prefix, number)

        def plain(replacement):
            def sub(m):
                counts["paths"] += 1
                return replacement(m)
            return sub

        def neighbor(m, target, replacement):
            """`adr` written relative to a folder: leave it when it names a different, existing `adr`."""
            here = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if here != ADR.folder and not here.startswith(ADR.folder + "/"):
                if here in self.tracked or any(p.startswith(here + "/") for p in self.tracked):
                    return m.group(0)
            counts["paths"] += 1
            return replacement

        text = ADR.cite.sub(cite, text)
        if self.name:
            text = self.name.sub(plain(lambda m: self.names[m.group(1)]), text)
        text = FOLDER.sub(plain(lambda m: DECISIONS.folder), text)
        if self.record_link:  # the name says whose record it is
            text = self.record_link.sub(plain(lambda m: m.group(1) + "decisions/"), text)
        text = INDEX_LINK.sub(lambda m: neighbor(m, m.group(1) + "adr/README.md", m.group(1) + "decisions/"), text)
        if path.startswith("docs/"):
            text = FOLDER_LINK.sub(lambda m: neighbor(m, m.group(2) + "adr", m.group(1) + m.group(2) + "decisions"), text)
        # A link labeled with the bare number, as in the index rows: [0015](015-title.md)
        for old, new in self.names.items():
            label = re.compile(r"\[%s\](?=\([^)\n]*%s)" % (old[:ADR.digits], re.escape(new)))
            text = label.sub("[%s]" % new[:DECISIONS.digits], text)
        return text

    def rewrite(self, text: str, path: str, counts: Dict[str, int]) -> Tuple[str, List[Tuple[int, str]]]:
        kept = sorted(m.span() for pattern in (URL, ELSEWHERE) for m in pattern.finditer(text))
        out, at, left = [], 0, []
        for start, end in kept:
            if start < at:
                continue
            out.append(self._own(text[at:start], path, counts))
            piece = text[start:end]
            if "docs/adr" in piece or ADR.cite.search(piece):
                left.append((text.count("\n", 0, start) + 1, piece))
            out.append(piece)
            at = end
        out.append(self._own(text[at:], path, counts))
        result = "".join(out)
        for number, line in enumerate(result.split("\n"), 1):
            visible = ELSEWHERE.sub("", URL.sub("", line))
            if LEFTOVER.search(visible):
                left.append((number, line.strip()[:120]))
        return result, left


def _exempt(text: str) -> str:
    """Rewrite the record numbers in `adr_exempt`, keeping the file's layout."""
    def numbers(block):
        return re.sub(r"\"(\d{4})\"", lambda m: "\"%03d\"" % int(m.group(1)) if int(m.group(1)) < 1000 else m.group(0), block.group(0))
    return re.sub(r"\"adr_exempt\"\s*:\s*\[[^\]]*\]", numbers, text)


def plan(root: str) -> Plan:
    entries = gitutil.split_z(gitutil.run(["ls-files", "-s", "-z"], root).stdout)
    files = {}
    for entry in entries:
        meta, path = entry.split("\t", 1)
        files[path] = meta.split()[0]
    moves = _moves(list(files))
    new_path = dict(moves)
    rewriter = Rewriter(moves, set(files))
    edits, skipped = [], []
    for path, mode in sorted(files.items()):
        if not mode.startswith("100"):  # a symlink or a submodule is not a text file
            continue
        full = os.path.join(root, path)
        if not os.path.isfile(full):
            raise CheckError("%s is tracked but missing on disk" % path)
        with open(full, "rb") as fh:
            data = fh.read()
        if b"\0" in data:
            continue
        text = data.decode("utf-8", "surrogateescape")
        counts = {"cites": 0, "paths": 0}
        result, left = rewriter.rewrite(text, path, counts)
        if path == SETTINGS_FILE:
            result = _exempt(result)
            try:
                json.loads(result)
            except ValueError:
                raise CheckError("cannot rewrite %s: the result is not JSON" % SETTINGS_FILE)
        skipped += [(new_path.get(path, path), line, piece) for line, piece in left]
        if result != text:
            edits.append(Edit(path, new_path.get(path, path), result.encode("utf-8", "surrogateescape"), counts["cites"], counts["paths"]))
    return Plan(moves, edits, skipped)


def apply(root: str, p: Plan) -> None:
    if gitutil.run(["status", "--porcelain", "--untracked-files=no"], root).stdout.strip():
        raise CheckError("tracked files have changes: commit them first, so that the rename is a commit of its own")
    for _, new in p.moves:
        if os.path.lexists(os.path.join(root, new)):
            raise CheckError("%s already exists; nothing was changed" % new)
    os.makedirs(os.path.join(root, DECISIONS.folder), exist_ok=True)
    for old, new in p.moves:
        gitutil.run(["mv", "--", old, new], root)
    for edit in p.edits:
        with open(os.path.join(root, edit.new_path), "wb") as fh:
            fh.write(edit.data)
    # The checks read what is staged, so the rewritten text is staged with the moves.
    if p.edits:
        gitutil.run(["--literal-pathspecs", "add", "-u", "--"] + [e.new_path for e in p.edits], root)


def describe(p: Plan, applied: bool) -> str:
    lines = ["%s %s -> %s" % ("moved" if applied else "move", old, new) for old, new in p.moves]
    lines += ["%s %s: %d citation(s), %d path rewrite(s)" % ("edited" if applied else "edit", e.path, e.cites, e.paths) for e in p.edits]
    lines += ["look at %s:%d: %s" % (path, line, text.encode("utf-8", "replace").decode("utf-8")) for path, line, text in p.skipped]
    lines.append("%d file(s) to move, %d to edit, %d citation(s), %d line(s) to look at by hand"
                 % (len(p.moves), len(p.edits), sum(e.cites for e in p.edits), len(p.skipped)))
    lines.append("staged, not committed" if applied else "dry run: nothing changed; run again with --apply")
    return "\n".join(lines) + "\n"


def main(args: List[str], cwd: str) -> int:
    if args not in (["rename"], ["rename", "--apply"]):
        sys.stderr.write(USAGE)
        return 2
    root = gitutil.toplevel(cwd)
    p = plan(root)
    applied = "--apply" in args
    if applied:
        apply(root, p)
    sys.stdout.write(describe(p, applied))
    return 0

"""Pin type for a package a pip requirements file installs from Git, one line such as
`name[extra] @ git+https://host/owner/name@<40 hex>  # vX.Y.Z`.

The file comes from the consumer's list entry (`"files": {"<package>": "requirements.txt"}`). Exactly one line may name
the package, written as above; anything else is refused, never guessed. The comment's tag must be the release at that
commit in the package clone. A line with no comment, pinned to a commit between two releases, moves too when the new
release holds that commit; `pins` names it as a problem. The edit changes the commit and the tag and leaves every other
byte alone.

A move also installs the release into the consumer's own `venv`, so its gate tests it. pip keeps an installed package
when only the commit in its URL changes, so the one package is reinstalled first and the whole file is installed after,
which adds what the new release needs.
"""
from __future__ import annotations

import os
import re
import shutil
from typing import List, Optional

from . import gitutil
from .errors import CheckError
from .pins import ListedPin, Pin, Reading, Target, _local_tag, form
from .pins_swift import _read_tracked

PIP = "venv/bin/pip"
PYTHON = "venv/bin/python"
# A comment starts at a `#` that opens the line or follows white space; `#egg=` inside a URL is not one.
COMMENT = re.compile(r"(?:^|[ \t])#.*")


class PipRequirementPin(Pin):
    def __init__(self, current: str, rel: str, spec: str, files: dict, installer: List[str]):
        super().__init__("update", current, files)
        self.reinstall = rel
        self.spec = spec
        self.installer = installer

    def install_commands(self) -> List[List[str]]:
        return commands(self.installer, self.spec, self.reinstall)


def installer_of(root: str) -> List[str]:
    """What installs into the consumer's venv: its own pip, or uv for a venv without one, which uv makes. Empty for neither."""
    if os.path.isfile(os.path.join(root, PIP)):
        return [PIP, "install"]
    if os.path.isfile(os.path.join(root, PYTHON)) and shutil.which("uv"):
        return ["uv", "pip", "install", "--python", PYTHON]
    return []


def commands(installer: List[str], spec: str, rel: str) -> List[List[str]]:
    """Replace the one package (a fetch that fails leaves the old one), then install what the file still lacks."""
    again = "--reinstall" if installer[0] == "uv" else "--force-reinstall"
    return [installer + ["--no-deps", again, spec], installer + ["-r", rel]]


class PipPin(ListedPin):
    def __init__(self, name: str):
        super().__init__(name)
        # pip reads `-`, `_` and `.` in a name as one, and ignores case.
        word = "[-_.]+".join(re.escape(part) for part in name.split("-"))
        self.loose = re.compile(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9_-])" % word, re.I)
        self.strict = re.compile(r"^(?P<spec>(?i:%s)(?:\[[^\]\r\n]*\])?[ \t]*@[ \t]*git\+[^ \t\r\n]+@(?P<sha>[0-9a-f]{40}))"
                                 r"(?:[ \t]+#[ \t]*(?P<tag>v\d+\.\d+\.\d+))?[ \t]*(?=\r?$)" % word, re.M)

    def _line(self, rel: str, text: str) -> "re.Match[str]":
        """The one line that pins the package, matched against the whole text so an edit keeps every other byte."""
        named = [line for line in text.split("\n") if self.loose.search(COMMENT.sub("", line))]
        if len(named) != 1:
            raise CheckError("%s: %s is named on %d lines; expected exactly one" % (rel, self.name, len(named)))
        found = list(self.strict.finditer(text))
        if len(found) != 1:
            raise CheckError("%s: the %s line is not written as name @ git+URL@<40-character commit>  # vX.Y.Z"
                             % (rel, self.name))
        return found[0]

    def _comment_problem(self, rel: str, tag: Optional[str], commit: str) -> Optional[str]:
        """Why the comment's tag cannot be trusted for this commit, else None. Reads the local clone only."""
        if tag is None:
            return "%s: %s is pinned to %s with no release named after it" % (rel, self.name, commit[:12])
        try:
            repo = self.clone()
        except CheckError as exc:
            return "%s: cannot check that %s is the release at the pinned commit: %s" % (rel, tag, exc)
        found = _local_tag(repo, tag)
        if found is None:
            return "%s: the comment names %s, which is not a tag in the package clone" % (rel, tag)
        if found != commit:
            return "%s: the comment names %s, which is another commit than the pinned %s" % (rel, tag, commit[:12])
        return None

    def read(self, root: str, entry: Optional[dict] = None) -> Reading:
        rel = self._file(entry)
        if rel is None:
            return Reading()
        text = _read_tracked(root, rel)
        if text is None:
            return Reading([], ["%s is not a tracked file" % rel])
        try:
            line = self._line(rel, text)
        except CheckError as exc:
            return Reading([], [str(exc)])
        tag, commit = line.group("tag"), line.group("sha")
        resolved = {"file": rel, "version": tag, "revision": commit, "branch": None}
        problem = self._comment_problem(rel, tag, commit)
        return Reading([form("pip", rel, {"type": "exact", "version": tag}, resolved, True)], [problem] if problem else [])

    def inspect(self, root: str, target: Target, entry: Optional[dict] = None) -> Pin:
        rel = self._file(entry)
        if rel is None:
            raise CheckError('the list entry has no "files" path for %s' % self.name)
        text = _read_tracked(root, rel)
        if text is None:
            raise CheckError("%s is not a tracked file" % rel)
        line = self._line(rel, text)
        old, commit = line.group("tag"), line.group("sha")
        if old is None:
            # exit 1: the release lacks the commit; 128: the clone does not know it
            if gitutil.run(["merge-base", "--is-ancestor", commit, target.commit], target.repo, ok=(0, 1, 128)).returncode != 0:
                raise CheckError("%s: %s is pinned to %s, which %s does not hold" % (rel, self.name, commit[:12], target.tag))
        else:
            problem = self._comment_problem(rel, old, commit)
            if problem:
                raise CheckError(problem)
        if (old, commit) == (target.tag, target.commit):
            return Pin("current", old)
        if old is None:
            old = commit[:12]
            new = text[:line.start("sha")] + "%s  # %s" % (target.commit, target.tag) + text[line.end():]
        else:
            new = text[:line.start("sha")] + target.commit + text[line.end("sha"):line.start("tag")] + target.tag + text[line.end("tag"):]
        after = self._line(rel, new)
        if (after.group("tag"), after.group("sha")) != (target.tag, target.commit):
            raise CheckError("%s edit did not produce the new pin" % rel)
        installer = installer_of(root)
        if not installer:
            blocked = Pin("blocked", old)
            blocked.detail = "no %s, nor uv with %s, to install the new release with; %s not edited" % (PIP, PYTHON, rel)
            return blocked
        return PipRequirementPin(old, rel, after.group("spec"), {rel: new.encode("utf-8")}, installer)

    def reinstall_commands(self, root: str, rel: str) -> List[List[str]]:
        """What puts the venv back to the release `rel` names now, after roll-out has restored the file."""
        text = _read_tracked(root, rel)
        if text is None:
            raise CheckError("%s is not a tracked file" % rel)
        installer = installer_of(root)
        if not installer:
            raise CheckError("no %s, nor uv with %s, to install with" % (PIP, PYTHON))
        return commands(installer, self._line(rel, text).group("spec"), rel)


PIP_PIN_TYPES = [PipPin("typeface-production")]

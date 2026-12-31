"""The private-names list: kept outside every repository."""
from __future__ import annotations

import os
import re
from typing import FrozenSet, List

from .errors import CheckError

ENV_CONTENT = "COMMIT_CHECKS_PRIVATE_NAMES"  # the list itself (a CI secret)
ENV_FILE = "COMMIT_CHECKS_PRIVATE_NAMES_FILE"
DEFAULT_FILE = "~/.config/commit-checks/private-names"


def parse(text: str) -> List[str]:
    names = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.append(line)
    return names


def list_path() -> str:
    """The local list file, whether or not it exists."""
    return os.path.expanduser(os.environ.get(ENV_FILE) or DEFAULT_FILE)


def published_commits() -> FrozenSet[str]:
    """The full commit IDs in the file beside the list, one a line, `#` for comments. The file may be missing."""
    path = list_path() + "-published"
    try:
        with open(path, encoding="utf-8") as fh:
            ids = [line.split("#")[0].strip() for line in parse(fh.read())]
    except FileNotFoundError:
        return frozenset()
    except (OSError, UnicodeDecodeError):
        raise CheckError("cannot read %s, the published commits" % path) from None
    if not all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", i) for i in ids):
        raise CheckError("%s holds a line that is not a full commit ID" % path)
    return frozenset(ids)


def load(required: bool) -> List[str]:
    """One case-insensitive regular expression per line. Missing or empty fails when required."""
    content = os.environ.get(ENV_CONTENT, "")
    source = "the %s secret" % ENV_CONTENT
    if not content.strip():
        path = list_path()
        source = path
        content = ""
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    content = fh.read()
            except OSError as exc:
                raise CheckError("cannot read the private-names list %s: %s" % (path, exc))
            except UnicodeDecodeError:
                raise CheckError("the private-names list %s is not UTF-8 text" % path) from None
    try:
        content.encode("utf-8")  # a secret that is not UTF-8 reaches us with escapes the scanner cannot be given
    except UnicodeEncodeError:
        raise CheckError("%s is not UTF-8 text" % source) from None
    names = parse(content)
    if required and not names:
        raise CheckError(
            "the private-names list is missing or empty (%s); public repositories need it. "
            "On a Mac create ~/.config/commit-checks/private-names; in CI set the %s secret" % (source, ENV_CONTENT)
        )
    for name in names:
        if "'''" in name or "\0" in name:
            raise CheckError("a private-names line holds characters the scanner cannot take")
    return names


def entry_numbers(lines: List[str]) -> List[int]:
    """Where these lines stand in the list, so that a message can point at a line without quoting it."""
    return [number for number, line in enumerate(load(required=False), 1) if line in lines]


def for_repository(settings) -> List[str]:
    """The list for one repository: without the lines that match its whole own name (settings `own_name`).

    A line is skipped whole, so one line must name one project. A line that Python cannot read, or an own name that
    no line matches, is an error; no message quotes a line.
    """
    names = load(required=True)
    own = settings.data.get("own_name")
    if own is None:
        return names
    rest = []
    for number, line in enumerate(names, 1):
        try:
            pattern = re.compile(line, re.IGNORECASE)
        except re.error:
            raise CheckError("private-names list entry %d is not a valid regular expression" % number)
        if not pattern.fullmatch(own):
            rest.append(line)
    if len(rest) == len(names):
        raise CheckError("settings: own_name matches no line of the private-names list")
    return rest

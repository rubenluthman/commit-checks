"""The names of the account's private repositories on GitHub, scanned like the private-names list.

The list is kept by hand, so a new private repository is missing from it until someone thinks of it. `pre-push` asks
`gh` for the account's repositories and keeps the answer beside the list; every scan on this machine adds the private
ones to the list's lines. The list file itself never changes, so the CI secret stays as current as it was.

No answer is no refusal, because a push must not depend on GitHub: the last answer is used, and a notice says so.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from typing import Dict, List, Optional

from . import cisecret, gitutil, names, rules
from .errors import CheckError, Finding

GH_TIMEOUT = 10  # seconds: a push must not wait long for an answer it can do without
MOST = 10000  # gh stops at 30 repositories unless told otherwise
ANSWER, ALLOWED = "-github.json", "-allowed"  # added to the path of the list
DETAIL = "names a private repository; if that name may show, add it to the private-names-allowed file"


class _NoAnswer(Exception):
    """Why GitHub gave no list."""


def _ask() -> Dict[str, List[str]]:
    """account -> its private repositories, for the account `gh` is signed in to, and each other owner gh names."""
    try:
        proc = subprocess.run(["gh", "repo", "list", "--limit", str(MOST), "--json", "nameWithOwner,isPrivate"], capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT, env=dict(os.environ, GH_HOST="github.com"))
    except FileNotFoundError:
        raise _NoAnswer("gh is not installed")
    except subprocess.TimeoutExpired:
        raise _NoAnswer("gh gave no answer in %d s" % GH_TIMEOUT)
    except OSError:
        raise _NoAnswer("gh could not start")
    if proc.returncode != 0:
        raise _NoAnswer("gh failed (%d); it may be signed out or offline" % proc.returncode)
    out: Dict[str, List[str]] = {}
    try:
        for entry in json.loads(proc.stdout.decode("utf-8")):
            owner, name = entry["nameWithOwner"].split("/")
            private = out.setdefault(owner.lower(), [])
            if entry["isPrivate"] is not False:
                private.append(name)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise _NoAnswer("the answer from gh cannot be read")
    return out


def _saved() -> dict:
    """account -> {"asked": time, "private": [name, ...]} of the last answers. A file that cannot be read is an error."""
    path = names.list_path() + ANSWER
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if all(isinstance(a["asked"], (int, float)) and all(isinstance(n, str) for n in a["private"]) for a in data.values()):
            return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    raise CheckError("cannot read %s, the last answer from GitHub; delete it, and the next push asks again" % path)


def _save(data: dict) -> None:
    path = names.list_path() + ANSWER
    tmp = path + ".%d.tmp" % os.getpid()
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


def _origin(root: str) -> Optional[List[str]]:
    """[owner, name] of `origin` in lower case, or None when it is not a repository on github.com."""
    try:
        found = cisecret._repository(root)
    except CheckError:
        return None
    return found.lower().split("/") if found else None


def refresh(root: str) -> List[str]:
    """pre-push: ask GitHub and keep the answer. Returns the notices to print when the names may be out of date."""
    origin = _origin(root)
    if origin is None:
        return []
    owner = origin[0]
    try:
        answer = _ask()
        why = "gh is signed in to another account"
    except _NoAnswer as exc:
        answer, why = {}, str(exc)
    if owner in answer:
        try:
            saved = _saved()
        except CheckError:
            saved = {}
        saved.update({account: {"asked": time.time(), "private": private} for account, private in answer.items()})
        try:
            _save(saved)
            return []
        except OSError as exc:
            why = "the answer from gh cannot be saved (%s)" % exc.strerror
            answer = {}
    saved = _saved()
    if owner in saved:
        days = int((time.time() - saved[owner]["asked"]) // 86400)
        return ["NOTICE: %s, so the names of private repositories come from the answer of %s; a newer repository is not known"
                % (why, "today" if days < 1 else "%d day%s ago" % (days, "" if days == 1 else "s"))]
    if answer:
        return []  # someone else's repository: the names of this account's own are not its concern
    return ["NOTICE: %s, so this push was checked against the private-names list alone, not the names of private repositories" % why]


def _allowed(repository: str) -> List[str]:
    """The names that may show in this repository, in lower case. A line is `NAME`, or `NAME in REPOSITORY ...` for a
    name that may show only there; `#` starts a comment. The file may be missing."""
    path = names.list_path() + ALLOWED
    try:
        with open(path, encoding="utf-8") as fh:
            lines = [line.split("#")[0].lower().split() for line in names.parse(fh.read())]
    except FileNotFoundError:
        return []
    except (OSError, UnicodeDecodeError):
        raise CheckError("cannot read %s, the names that may show" % path) from None
    if not all(len(words) == 1 or (len(words) > 2 and words[1] == "in") for words in lines):
        raise CheckError("%s holds a line that is neither NAME nor NAME in REPOSITORY" % path)
    return [words[0] for words in lines if len(words) == 1 or repository in words[2:]]


def _pattern(name: str) -> str:
    """The name as a whole word, in any case, with any or no mark where it has one: `a-b` is also `a_b` and `AB`."""
    parts = [part for part in re.split(r"[-_.]+", name) if part]
    return r"\b" + "[-_.]?".join(parts) + r"\b" if parts else ""


def patterns(root: str) -> List[str]:
    """One regular expression for each private repository of the account that owns `origin`, but not for this
    repository itself, a name allowed here, or a name that GitHub gives a meaning (`.github`, the account's own)."""
    if os.environ.get(names.ENV_CONTENT, "").strip():
        return []  # CI: the secret is the whole list
    origin = _origin(root)
    if origin is None:
        return []
    private = _saved().get(origin[0], {}).get("private", [])
    skip = set(_allowed(origin[1]) + origin + [".github", ".github-private"])
    return [p for p in (_pattern(n) for n in private if n.lower() not in skip) if p]


def all_names(root: str, settings) -> List[str]:
    """What the private-names rule looks for in one repository."""
    return names.for_repository(settings) + patterns(root)


def explain(found: List[Finding], root: str) -> List[Finding]:
    """The findings, where one on the name of a private repository says so, since the list may not hold it."""
    if not any(f.rule == rules.PRIVATE_NAME for f in found):
        return found
    known = [re.compile(p, re.IGNORECASE) for p in patterns(root)]
    return [f._replace(detail=DETAIL) if f.rule == rules.PRIVATE_NAME and any(k.fullmatch(f.text or "") for k in known) else f
            for f in found]

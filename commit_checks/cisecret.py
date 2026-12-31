"""Before a push: the CI secret that holds the private-names list exists and is as new as the list.

A public or going-public repository whose workflow reads the secret fails every CI run without it, and
misses newly listed names with an old one. `gh` is asked once per state of the list: a pass records the
repository and the list's SHA-256 under the git directory, and the same pair needs no call.

A push that updates only branches other than the default one is not checked, so a machine that may not read the
repository's secrets can still push work branches. Every check of the pushed commits themselves still runs.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
from datetime import datetime
from typing import List, Optional

from . import gitutil, names
from .errors import CheckError, Finding

SECRET = names.ENV_CONTENT
GH_TIMEOUT = 30
LS_REMOTE_TIMEOUT = 30
HEADS = "refs/heads/"
USUAL_DEFAULTS = (HEADS + "main", HEADS + "master")
GITHUB_HOST = re.compile(r"^(?:[a-z+]+://)?(?:[^/@]*@)?(?:ssh\.|www\.)?github\.com[:/]", re.I)
GITHUB_URL = re.compile(
    r"^(?:(?:https?|git)://(?:[^/@]*@)?(?:www\.)?github\.com/|ssh://(?:[^/@]*@)?(?:ssh\.)?github\.com(?::\d+)?/|"
    r"(?:[^/@:]+@)?github\.com:/?)([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", re.I)


def _repository(root: str) -> Optional[str]:
    """owner/name of `origin`, or None when there is no origin or it is not on GitHub."""
    proc = gitutil.run(["remote", "get-url", "origin"], root, ok=(0, 2, 128))
    if proc.returncode != 0:
        if "origin" in gitutil.run(["remote"], root).stdout.decode("utf-8", "replace").split():
            raise CheckError("git cannot read the address of origin")
        return None
    url = proc.stdout.decode("utf-8", "replace").strip()
    if not GITHUB_HOST.match(url):
        return None
    found = GITHUB_URL.match(url)
    if not found:
        raise CheckError("cannot read the repository's name from the origin address on github.com")
    return "%s/%s" % (found.group(1), found.group(2))


def _workflow_reads_secret(root: str) -> bool:
    proc = gitutil.run(["grep", "--cached", "-q", "-F", "-e", "secrets." + SECRET, "--", ".github/workflows"], root, ok=(0, 1))
    return proc.returncode == 0


def _default_branch(root: str) -> Optional[str]:
    """The full ref of origin's default branch, asked of origin itself; None when it does not say."""
    try:
        proc = gitutil.run(["ls-remote", "--symref", "origin", "HEAD"], root, timeout=LS_REMOTE_TIMEOUT)
    except CheckError:
        return None  # not a pass: without an answer the push is checked
    found = re.findall(r"^ref: (refs/heads/\S+)\tHEAD$", proc.stdout.decode("utf-8", "replace"), re.M)
    return found[0] if len(found) == 1 else None


def _only_work_branches(root: str, refs: Optional[List[str]]) -> bool:
    """Whether the push updates nothing but branches other than the default one. Any doubt answers False."""
    if not refs or any(not ref.startswith(HEADS) or ref in USUAL_DEFAULTS for ref in refs):
        return False
    default = _default_branch(root)
    return default is not None and default not in refs


def _secrets(repository: str) -> dict:
    """name -> updatedAt of the repository's secrets."""
    try:
        proc = subprocess.run(["gh", "secret", "list", "-R", "github.com/" + repository, "--json", "name,updatedAt"],
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT)
    except FileNotFoundError:
        raise CheckError("cannot check the %s secret of %s: gh is not installed" % (SECRET, repository))
    except subprocess.TimeoutExpired:
        raise CheckError("cannot check the %s secret of %s: gh timed out after %d s (offline?)" % (SECRET, repository, GH_TIMEOUT))
    if proc.returncode != 0:
        why = proc.stderr.decode("utf-8", "replace").strip()[:300]
        raise CheckError("cannot check the %s secret of %s: gh failed (%d): %s" % (SECRET, repository, proc.returncode, why))
    try:
        found = json.loads(proc.stdout.decode("utf-8"))
        return {entry["name"]: entry["updatedAt"] for entry in found}
    except (ValueError, KeyError, TypeError):
        raise CheckError("cannot check the %s secret of %s: unreadable answer from gh" % (SECRET, repository))


def _time(value) -> float:
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        when = None
    if when is None or when.tzinfo is None:
        raise CheckError("cannot read the time gh gave for the %s secret" % SECRET)
    return when.timestamp()


def check(ctx) -> List[Finding]:
    """pre-push: refuse when the secret is missing or older than the local list file."""
    root = ctx.root
    if not ctx.settings.strict or not _workflow_reads_secret(root):
        return []
    repository = _repository(root)
    if repository is None or _only_work_branches(root, ctx.pushed):
        return []
    path = names.list_path()
    try:
        # Read before stat: an edit in between then shows as a newer file, never as a pass for text not seen.
        with open(path, "rb") as fh:
            content = fh.read()
        changed = os.stat(path).st_mtime
    except OSError as exc:
        raise CheckError("cannot tell whether the %s secret is current: cannot read the private-names list %s: %s" % (SECRET, path, exc.strerror))
    state = "%s %s\n" % (repository, hashlib.sha256(content).hexdigest())
    record = gitutil.state_path(root, "ci-secret")
    try:
        with open(record, encoding="utf-8") as fh:
            if fh.read() == state:
                return []
    except FileNotFoundError:
        pass
    except (OSError, UnicodeError) as exc:
        raise CheckError("cannot read the record of the checked secret: %s" % exc)
    secrets = _secrets(repository)
    if SECRET in secrets and _time(secrets[SECRET]) >= changed:
        gitutil.write_state(record, state)
        return []
    problem = "is older than the private-names list" if SECRET in secrets else "is missing"
    command = "gh secret set %s -R %s < %s" % (SECRET, repository, shlex.quote(path))
    return [Finding("ci-secret", "", 0, "the %s secret of %s %s, so CI would fail or miss names; set it with: %s"
                    % (SECRET, repository, problem, command), "ci-secret")]

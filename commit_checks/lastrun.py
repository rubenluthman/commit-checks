"""Before a push to the default branch: say when that branch's last finished CI run failed.

A notice, not a check: it never refuses a push, because the push may be the fix, and it says nothing when GitHub gives
no answer (no `gh`, signed out, offline). Each workflow is judged by its own last finished run, so a workflow that
passed later does not hide one that failed."""
from __future__ import annotations

import json
import subprocess
from typing import List

from . import cisecret, gitutil
from .errors import CheckError

GH_TIMEOUT = 10  # seconds: a push must not wait long for a notice
RUNS = 20  # enough for the newest run of each workflow
FAILED = ("failure", "timed_out", "startup_failure")
PASSED = ("success",)  # any other result, such as a cancelled run, says nothing about the code


def _default_branches(root: str, refs: List[str]) -> List[str]:
    """The pushed refs that are the default branch, from local data only, so a push of other branches asks nothing."""
    proc = gitutil.run(["symbolic-ref", "-q", "refs/remotes/origin/HEAD"], root, ok=(0, 1))
    named = proc.stdout.decode("utf-8", "replace").strip().replace("refs/remotes/origin/", cisecret.HEADS, 1)
    known = (named,) if named else cisecret.USUAL_DEFAULTS
    return [ref for ref in dict.fromkeys(refs) if ref in known]


def _failed_runs(repository: str, branch: str) -> List[dict]:
    """The last finished run of each workflow on the branch, where it failed."""
    proc = subprocess.run(["gh", "run", "list", "-R", "github.com/" + repository, "--branch", branch, "--status", "completed",
                           "--limit", str(RUNS), "--json", "conclusion,event,url,workflowName"],
                          capture_output=True, stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT)
    if proc.returncode != 0:
        return []
    last = {}
    for run in json.loads(proc.stdout.decode("utf-8")):  # newest first
        if run["event"].startswith("pull_request"):
            continue  # GitHub also lists a pull request from a fork whose own branch has this name
        if run["conclusion"] in FAILED + PASSED:
            last.setdefault(run["workflowName"], run)
    return [run for run in last.values() if run["conclusion"] in FAILED]


def notices(root: str, refs: List[str]) -> List[str]:
    """One line for each workflow whose last finished run on the pushed default branch failed."""
    try:
        branches = _default_branches(root, refs)
        if not branches or not gitutil.run(["ls-files", "--", ".github/workflows"], root).stdout:
            return []
        repository = cisecret._repository(root)
        if repository is None:
            return []
        out = []
        for ref in branches:
            branch = ref[len(cisecret.HEADS):]
            for run in _failed_runs(repository, branch):
                out.append("NOTICE: the last finished CI run of %s on %s failed: %s" % (run["workflowName"], branch, run["url"]))
        return out
    except (CheckError, OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        return []  # no answer is no notice: every check of the pushed commits has already run

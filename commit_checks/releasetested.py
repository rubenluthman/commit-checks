"""Before a release tag is pushed: the code in it has passed its workflows on GitHub.

A release is the one push that others build on at once and that cannot be taken back, so it waits for the tests that
an ordinary push starts. Each workflow that runs on the default branch is judged alone: the newest commit in the
release that changes code the workflow runs on must have a passed run, on that commit or on a later one that leaves
that code as it was (docs, a changelog heading, a version number). GitHub giving no answer lets the tag through with a
notice, because a release must not depend on GitHub being up."""
from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.parse
from typing import Dict, List, Optional, Tuple

from . import changes, cisecret, gitutil, release, releasecmd, triggers
from .errors import CheckError, Finding

CHECK = "release-tested"
TAG = re.compile(r"^refs/tags/v?\d+\.\d+\.\d+$")
WORKFLOW = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
GH_TIMEOUT = 15
PER_PAGE = 100
GONE_AFTER = 300 * 86400  # GitHub deletes old runs, so a missing run of code this old proves nothing
PASSED = ("success", "neutral", "skipped")  # what GitHub itself counts as passed
HEADING = re.compile(r"(?m)^## \[(?:v?\d+\.\d+\.\d+|Unreleased)\].*\n?")


class NoAnswer(Exception):
    pass


class Commit:
    def __init__(self, sha: str, when: int, files: List[str]):
        self.sha, self.when, self.files = sha, when, files
        self._code: Optional[List[str]] = None


def _text(args: List[str], root: str, ok=(0,)) -> str:
    return gitutil.run(args, root, ok=ok).stdout.decode("utf-8", "surrogateescape")


def commits(root: str, span: List[str]) -> List[Commit]:
    """The first-parent commits of `span`, newest first, each with the files it changes against its first parent."""
    out = []
    for block in _text(["-c", "log.showRoot=true", "log", "--first-parent", "-m", "--no-renames", "--name-only", "-z",
                        "--format=%x01%H %ct%x02"] + span + ["--"], root).split("\x01")[1:]:
        head, _sep, names = block.partition("\x02")
        sha, when = head.split()
        out.append(Commit(sha, int(when), [n for n in names.strip("\n\0").split("\0") if n]))
    return out


def _plain(data: dict, path: str, text: str) -> str:
    """`text` without what a release or `open` writes into it: version values, the build number, changelog headings."""
    conf = data.get("release") or {}
    if path == conf.get("changelog", "CHANGELOG.md"):
        text = re.sub(r"\n{2,}", "\n\n", HEADING.sub("", text))
    for source in ([conf["source"]] if conf.get("source") else []) + list(conf.get("also", [])):
        if source["path"] == path and path != conf.get("changelog", "CHANGELOG.md"):
            text = releasecmd.set_version(source, text, "0.0.0")
    build = conf.get("build")
    if build and build["path"] == path:
        pattern = build.get("pattern") if build.get("type") == "regex" else release.BUILD_PRESETS.get(build.get("type") or "")
        text = releasecmd._replace_spans(text, releasecmd._spans(pattern, text), "0")
    return text


def _only_version(root: str, data: dict, sha: str, path: str) -> bool:
    conf = data.get("release") or {}
    known = [s.get("path") for s in [conf.get("source") or {}, conf.get("build") or {}] + list(conf.get("also", []))]
    if path not in known + [conf.get("changelog", "CHANGELOG.md")]:
        return False
    sides = [gitutil.run(["show", "%s:%s" % (rev, path)], root, ok=(0, 128)) for rev in (sha + "^", sha)]
    if any(side.returncode for side in sides):
        return False  # added or removed
    try:
        before, after = [_plain(data, path, side.stdout.decode("utf-8")) for side in sides]
    except (CheckError, UnicodeDecodeError):
        return False
    return before == after


def code_files(root: str, data: dict, commit: Commit) -> List[str]:
    """The files the commit changes that are neither docs nor a new version number."""
    if commit._code is None:
        docs = data.get("docs_only")
        commit._code = [p for p in commit.files
                        if not (docs and changes.is_doc(p, docs)) and not _only_version(root, data, commit.sha, p)]
    return commit._code


def workflows(root: str, sha: str, branch: str) -> Dict[str, Optional[dict]]:
    """Each workflow of the release that a push to `branch` starts, with its filters; None when they can't be read."""
    out: Dict[str, Optional[dict]] = {}
    for path in gitutil.split_z(gitutil.run(["ls-tree", "-r", "--name-only", "-z", sha, "--", ".github/workflows"], root).stdout):
        if not WORKFLOW.match(path):
            continue
        try:
            filters = triggers.push_filters(_text(["show", "%s:%s" % (sha, path)], root))
            if triggers.runs_on_branch(filters, branch):
                triggers.runs_on_files(filters, ["x"])  # a pattern that can't be read shows here
                out[path] = filters
        except triggers.Unreadable:
            out[path] = None
    return out


def _ask(repository: str, workflow: str, branch: str, since: int) -> List[dict]:
    """The workflow's push runs on the branch since a time, newest first."""
    query = urllib.parse.urlencode({"branch": branch, "event": "push", "per_page": PER_PAGE,
                                    "created": ">=" + time.strftime("%Y-%m-%d", time.gmtime(since))})
    path = "repos/%s/actions/workflows/%s/runs?%s" % (repository, urllib.parse.quote(workflow.rsplit("/", 1)[1]), query)
    try:
        proc = subprocess.run(["gh", "api", path], capture_output=True, stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT)
        if proc.returncode != 0:
            raise NoAnswer
        runs = json.loads(proc.stdout.decode("utf-8"))["workflow_runs"]
        return [{k: run[k] for k in ("head_sha", "status", "conclusion", "html_url")} for run in runs]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise NoAnswer


def _switched_off(repository: str, workflow: str) -> bool:
    try:
        proc = subprocess.run(["gh", "api", "repos/%s/actions/workflows/%s" % (repository, urllib.parse.quote(workflow.rsplit("/", 1)[1]))],
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT)
        return proc.returncode == 0 and json.loads(proc.stdout.decode("utf-8"))["state"].startswith("disabled")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        raise NoAnswer


def _span(root: str, data: dict, workflow: str, filters: Optional[dict], before: List[Commit], after: List[Commit]):
    """(the newest commit with code this workflow runs on, the commits whose run speaks for it).

    `before` runs from the release back, `after` from the release forward to the end of the default branch. The commit
    is None when nothing since the workflow file last changed calls for a run; then any run of the release counts."""
    def matters(commit: Commit) -> bool:
        files = code_files(root, data, commit)
        return bool(files) and triggers.runs_on_files(filters or {}, files)

    same = []
    found = None
    if filters is not None:
        for commit in before:
            same.append(commit.sha)
            if matters(commit):
                found = commit
                break
            if workflow in commit.files:
                break
    if found is None:
        return None, [c.sha for c in before]
    for commit in after:
        if matters(commit):
            break
        same.append(commit.sha)
    return found, same


def verdict(runs: List[dict], same: List[str], any_pass: bool) -> Tuple[str, str]:
    """What the runs of these commits say: passed, running, failed or none, with the run's address. With `any_pass`
    one passed run is enough, since every commit holds the same code; without it the newest run decides."""
    here = [run for run in runs if run["head_sha"] in set(same)]
    if not here:
        return "none", ""
    passed = [run for run in here if run["status"] == "completed" and run["conclusion"] in PASSED]
    if passed and (any_pass or here[0] in passed):
        return "passed", ""
    running = [run for run in here if run["status"] != "completed"]
    if running and (any_pass or here[0] in running):
        return "running", running[0]["html_url"]
    return "failed", here[0]["html_url"]


def judge(root: str, data: dict, tag: str, sha: str, ref: str, now: float, ask, switched_off) -> Tuple[List[str], List[str]]:
    """(why the tag must wait, notices). `ask(workflow, since)` returns runs or raises NoAnswer."""
    stops, notices = [], []
    remote = "refs/remotes/origin/" + ref[len(cisecret.HEADS):]
    found = workflows(root, sha, ref[len(cisecret.HEADS):])
    if not found:
        return [], []
    known = gitutil.run(["rev-parse", "-q", "--verify", remote], root, ok=(0, 1)).returncode == 0
    pushed = set(_text(["rev-list", remote], root).split()) if known else set()
    before = commits(root, [sha])
    after = commits(root, ["--reverse", "%s..%s" % (sha, remote)]) if known and sha in pushed else []
    for workflow, filters in sorted(found.items()):
        name = workflow.rsplit("/", 1)[1]
        newest, same = _span(root, data, workflow, filters, before, after)
        if newest is not None and newest.sha not in pushed:
            stops.append("%s: commit %s has never been on GitHub, so %s has not tested it; push the branch without the tag, "
                         "wait for the run to pass, then push the tag" % (tag, newest.sha[:7], name))
            continue
        try:
            runs = ask(workflow, newest.when if newest else before[0].when - 30 * 86400)
            state, url = verdict(runs, same, newest is not None)
            if state == "none" and newest is not None:
                if now - newest.when > GONE_AFTER or len(runs) >= PER_PAGE:
                    notices.append("%s: no run of %s on %s is left on GitHub to read" % (tag, name, newest.sha[:7]))
                elif not switched_off(workflow):
                    stops.append("%s: %s has no run on GitHub for commit %s; if it was pushed just now, wait for the run to "
                                 "pass, then push the tag" % (tag, name, newest.sha[:7]))
        except NoAnswer:
            notices.append("%s: GitHub gave no answer about %s, so nothing shows that this code passed it" % (tag, name))
            continue
        if state == "running":
            stops.append("%s: %s is still running on this code; push the tag when it has passed: %s" % (tag, name, url))
        elif state == "failed":
            stops.append("%s: %s did not pass on this code; fix it or run it again, then push the tag: %s" % (tag, name, url))
    return stops, notices


def _default(root: str) -> str:
    """The default branch by local data: `origin/HEAD`, else `main` or `master`, whichever origin has."""
    usual = [ref for ref in cisecret.USUAL_DEFAULTS
             if gitutil.run(["rev-parse", "-q", "--verify", ref.replace(cisecret.HEADS, "refs/remotes/origin/", 1)], root, ok=(0, 1)).returncode == 0]
    proc = gitutil.run(["symbolic-ref", "-q", "refs/remotes/origin/HEAD"], root, ok=(0, 1))
    named = proc.stdout.decode("utf-8", "replace").strip().replace("refs/remotes/origin/", cisecret.HEADS, 1)
    return named or (usual + [cisecret.USUAL_DEFAULTS[0]])[0]


def hold(root: str, data: dict, tags: List[Tuple[str, str]]) -> Tuple[List[str], List[str]]:
    """(why these (tag, sha) must wait, notices), asked of GitHub."""
    repository = cisecret._repository(root) if tags else None
    if repository is None:
        return [], []
    ref = _default(root)
    stops, notices = [], []
    for tag, sha in tags:
        commit = _text(["rev-parse", sha + "^{commit}"], root).strip()
        found = judge(root, data, tag, commit, ref, time.time(),
                      lambda workflow, since: _ask(repository, workflow, ref[len(cisecret.HEADS):], since),
                      lambda workflow: _switched_off(repository, workflow))
        stops += found[0]
        notices += ["NOTICE: " + line for line in found[1]]
    return stops, notices


def check(ctx) -> List[Finding]:
    """pre-push: refuse a version tag whose code has not passed on GitHub. `ctx.refs` holds (remote ref, local sha)."""
    tags = [(ref[len("refs/tags/"):], sha) for ref, sha in ctx.refs if TAG.match(ref)]
    stops, ctx.notices = hold(ctx.root, ctx.settings.data, tags)
    return [Finding(CHECK, "", 0, line, CHECK) for line in stops]

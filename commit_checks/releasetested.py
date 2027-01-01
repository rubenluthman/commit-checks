"""Before a release tag is pushed: the code in it has passed its workflows on GitHub.

A release is the one push that others build on at once and that cannot be taken back, so it waits for the tests that
an ordinary push starts. Each workflow that runs on the default branch is judged alone: the newest commit in the
release that changes code the workflow runs on must have a passed run, on that commit or on a later one that leaves
that code as it was (docs, a changelog heading, a version number). GitHub giving no answer lets the tag through with a
notice, because a release must not depend on GitHub being up."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from typing import Dict, Iterator, List, Optional, Tuple

from . import changes, cisecret, gitutil, release, releasecmd, triggers
from .errors import CheckError, Finding

CHECK = "release-tested"
TAG = re.compile(r"^refs/tags/v?\d+\.\d+\.\d+$")
WORKFLOW = re.compile(r"^\.github/workflows/[^/]+\.ya?ml$")
GH_TIMEOUT = 15
PER_PAGE = 100
GONE_AFTER = 300 * 86400  # GitHub deletes old runs, so a missing run of code this old proves nothing
PASSED = ("success", "neutral", "skipped")  # what GitHub itself counts as passed
WAIT_POLL = 30  # seconds between two looks of `release --wait`
WAIT_PATIENCE = 10  # looks in a row without an answer, or without a run that must come, before that wait ends
_pause, _clock = time.sleep, time.monotonic
HEADING = re.compile(r"(?m)^## \[(?:v?\d+\.\d+\.\d+|Unreleased)\].*\n?")


class NoAnswer(Exception):
    """GitHub did not say, and why."""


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


def _gh(path: str) -> dict:
    try:
        proc = subprocess.run(["gh", "api", path], capture_output=True, stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT)
        if proc.returncode != 0:
            raise NoAnswer((proc.stderr.decode("utf-8", "replace").strip().splitlines() or ["gh failed"])[-1])
        data = json.loads(proc.stdout.decode("utf-8"))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise NoAnswer(str(exc))
    if not isinstance(data, dict):
        raise NoAnswer("its answer cannot be read")
    return data


def _runs(data: dict, keys: Tuple[str, ...]) -> List[dict]:
    try:
        return [{k: run[k] for k in keys} for run in data["workflow_runs"]]
    except (KeyError, TypeError):
        raise NoAnswer("its list of runs cannot be read")


def _ask(repository: str, workflow: str, branch: str, since: int) -> List[dict]:
    """The workflow's push runs on the branch since a time, newest first."""
    query = urllib.parse.urlencode({"branch": branch, "event": "push", "per_page": PER_PAGE,
                                    "created": ">=" + time.strftime("%Y-%m-%d", time.gmtime(since))})
    path = "repos/%s/actions/workflows/%s/runs?%s" % (repository, urllib.parse.quote(workflow.rsplit("/", 1)[1]), query)
    return _runs(_gh(path), ("head_sha", "status", "conclusion", "html_url"))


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


def _judged(root: str, data: dict, tag: str, sha: str, ref: str, now: float, ask, switched_off) -> Iterator[Tuple[str, str]]:
    """(state, what to say) for each workflow: a state of `verdict`, or unpushed, gone (too old to read) or unknown.
    `ask(workflow, since)` returns runs or raises NoAnswer."""
    remote = "refs/remotes/origin/" + ref[len(cisecret.HEADS):]
    found = workflows(root, sha, ref[len(cisecret.HEADS):])
    if not found:
        return
    known = gitutil.run(["rev-parse", "-q", "--verify", remote], root, ok=(0, 1)).returncode == 0
    pushed = set(_text(["rev-list", remote], root).split()) if known else set()
    before = commits(root, [sha])
    after = commits(root, ["--reverse", "%s..%s" % (sha, remote)]) if known and sha in pushed else []
    for workflow, filters in sorted(found.items()):
        name = workflow.rsplit("/", 1)[1]
        newest, same = _span(root, data, workflow, filters, before, after)
        if newest is not None and newest.sha not in pushed:
            yield "unpushed", ("%s: commit %s has never been on GitHub, so %s has not tested it; push the branch without the tag, "
                               "wait for the run to pass, then push the tag" % (tag, newest.sha[:7], name))
            continue
        try:
            runs = ask(workflow, newest.when if newest else before[0].when - 30 * 86400)
            state, url = verdict(runs, same, newest is not None)
            if state == "none" and newest is not None:
                if now - newest.when > GONE_AFTER or len(runs) >= PER_PAGE:
                    yield "gone", "%s: no run of %s on %s is left on GitHub to read" % (tag, name, newest.sha[:7])
                elif not switched_off(workflow):
                    yield "none", ("%s: %s has no run on GitHub for commit %s; if it was pushed just now, wait for the run to "
                                   "pass, then push the tag" % (tag, name, newest.sha[:7]))
        except NoAnswer:
            yield "unknown", "%s: GitHub gave no answer about %s, so nothing shows that this code passed it" % (tag, name)
            continue
        if state == "running":
            yield state, "%s: %s is still running on this code; push the tag when it has passed: %s" % (tag, name, url)
        elif state == "failed":
            yield state, "%s: %s did not pass on this code; fix it or run it again, then push the tag: %s" % (tag, name, url)
        elif state == "passed":
            yield state, ""


def judge(*args) -> Tuple[List[str], List[str]]:
    """(why the tag must wait, notices), from what `_judged` says."""
    said = list(_judged(*args))
    return ([text for state, text in said if state not in ("passed", "gone", "unknown")],
            [text for state, text in said if state in ("gone", "unknown")])


def _default(root: str) -> str:
    """The default branch by local data: `origin/HEAD`, else `main` or `master`, whichever origin has."""
    usual = [ref for ref in cisecret.USUAL_DEFAULTS
             if gitutil.run(["rev-parse", "-q", "--verify", ref.replace(cisecret.HEADS, "refs/remotes/origin/", 1)], root, ok=(0, 1)).returncode == 0]
    proc = gitutil.run(["symbolic-ref", "-q", "refs/remotes/origin/HEAD"], root, ok=(0, 1))
    named = proc.stdout.decode("utf-8", "replace").strip().replace("refs/remotes/origin/", cisecret.HEADS, 1)
    return named or (usual + [cisecret.USUAL_DEFAULTS[0]])[0]


def _questions(repository: str, ref: str):
    return (lambda workflow, since: _ask(repository, workflow, ref[len(cisecret.HEADS):], since),
            lambda workflow: _switched_off(repository, workflow))


def hold(root: str, data: dict, tags: List[Tuple[str, str]]) -> Tuple[List[str], List[str]]:
    """(why these (tag, sha) must wait, notices), asked of GitHub."""
    repository = cisecret._repository(root) if tags else None
    if repository is None:
        return [], []
    ref = _default(root)
    stops, notices = [], []
    for tag, sha in tags:
        commit = _text(["rev-parse", sha + "^{commit}"], root).strip()
        found = judge(root, data, tag, commit, ref, time.time(), *_questions(repository, ref))
        stops += found[0]
        notices += ["NOTICE: " + line for line in found[1]]
    return stops, notices


def _look(root: str, data: dict, repository: str, tag: str, sha: str, needed: List[str]):
    """One look of `wait`: (runs still going, runs that must still appear, the ended runs of the commit).

    A run that did not pass raises CheckError. NoAnswer means GitHub did not say, or not all of it."""
    page = _gh("repos/%s/actions/runs?head_sha=%s&per_page=%d" % (repository, sha, PER_PAGE))
    runs = _runs(page, ("id", "run_attempt", "path", "event", "head_branch", "status", "conclusion", "html_url"))
    if page.get("total_count") != len(runs):
        raise NoAnswer("it shows %d of %s runs on commit %s" % (len(runs), page.get("total_count"), sha[:7]))
    going = []
    for run in runs:
        name = str(run["path"]).rsplit("/", 1)[-1]
        if run["status"] != "completed":
            going.append("%s is still running: %s" % (name, run["html_url"]))
        elif run["conclusion"] not in PASSED:
            raise CheckError("%s: %s did not pass on commit %s (%s); fix it or run it again, then release: %s"
                             % (tag, name, sha[:7], run["conclusion"], run["html_url"]))
    # A pull request or a schedule can have run the same commit, so only the push itself shows that its run has come.
    come = {str(run["path"]).split("@")[0] for run in runs if run["event"] == "push" and run["head_branch"] == releasecmd.BRANCH}
    absent = ["%s has no run on GitHub for commit %s" % (workflow.rsplit("/", 1)[1], sha[:7])
              for workflow in needed if workflow not in come and not _switched_off(repository, workflow)]
    if not going and not absent:  # the code may have been tested on an earlier commit
        ref = _default(root)
        said = list(_judged(root, data, tag, sha, ref, time.time(), *_questions(repository, ref)))
        for state, text in said:
            if state == "unknown":
                raise NoAnswer(text)
            if state in ("failed", "unpushed", "gone"):
                raise CheckError(text)
        going = [text for state, text in said if state == "running"]
        absent = [text for state, text in said if state == "none"]
        if not runs and not said:
            absent = ["GitHub shows no run that tested commit %s" % sha[:7]]
    return going, absent, sorted((run["id"], run["run_attempt"]) for run in runs)


def wait(root: str, data: dict, tag: str, sha: str, minutes: int) -> None:
    """Return once every run on the commit, the tip of `main`, has ended and passed; raise CheckError otherwise.

    Two looks in a row must show the same ended runs, because GitHub lists a run some seconds after what starts it."""
    repository = cisecret._repository(root)
    if repository is None:
        raise CheckError("--wait needs an origin on github.com")
    if not shutil.which("gh"):
        raise CheckError("--wait needs the GitHub command line tool, gh")
    files = commits(root, ["-1", sha])[0].files
    needed = [workflow for workflow, filters in sorted(workflows(root, sha, releasecmd.BRANCH).items())
              if filters is None or triggers.runs_on_files(filters, files)]
    end = _clock() + minutes * 60
    idle, before, shown = 0, None, None
    while True:
        try:
            going, absent, ended = _look(root, data, repository, tag, sha, needed)
        except NoAnswer as exc:
            going, absent, ended = [], ["GitHub gave no answer: %s" % exc], None
        left = going + absent
        if not left and ended == before:
            return
        before = None if left else ended
        idle = idle + 1 if absent and not going else 0
        if idle >= WAIT_PATIENCE:
            raise CheckError("%s: the wait ended, since %d looks in a row showed no more than this:\n%s" % (tag, idle, "\n".join(left)))
        if left and _clock() >= end:
            raise CheckError("%s: not every run has ended after %d minutes:\n%s" % (tag, minutes, "\n".join(left)))
        if left != shown:
            sys.stderr.write("waiting, %d minutes at most: %s\n" % (minutes, "; ".join(left) or "all runs have passed; looking once more"))
            shown = left
        _pause(WAIT_POLL)


def check(ctx) -> List[Finding]:
    """pre-push: refuse a version tag whose code has not passed on GitHub. `ctx.refs` holds (remote ref, local sha)."""
    tags = [(ref[len("refs/tags/"):], sha) for ref, sha in ctx.refs if TAG.match(ref)]
    stops, ctx.notices = hold(ctx.root, ctx.settings.data, tags)
    return [Finding(CHECK, "", 0, line, CHECK) for line in stops]

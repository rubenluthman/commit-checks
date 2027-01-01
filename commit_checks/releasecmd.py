"""`open` and `release`: open the next version, and tag and push a finished one.

Both read the `release` block of `.commit-checks.json` that the version guard reads. `release.also` lists more
version sources (same shape as `release.source`) that must carry the same version, such as a lock file.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

from . import gitutil, release, settings
from .changelog import DATED, OPENED, UNRELEASED, VERSIONED, is_open
from .errors import CheckError

ORIGIN = "origin"
BRANCH = "main"
VERIFY = "scripts/verify_commit.sh"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
PUSH_TIMEOUT = 600
WAIT_MINUTES = 120

OPEN_USAGE = "usage: commit-checks open [X.Y.Z] [--owner-agreed] [--dry-run]"
RELEASE_USAGE = "usage: commit-checks release [-m SUBJECT] [--wait [MINUTES]] [--owner-agreed] [--dry-run]"


def _out(args: List[str], root: str, ok=(0,), timeout: int = gitutil.GIT_TIMEOUT) -> str:
    return gitutil.run(args, root, ok=ok, timeout=timeout).stdout.decode("utf-8", "replace").strip()


def _parse(argv: List[str], usage: str, flags: Dict[str, int], takes_version: bool, takes_message: bool):
    version = None
    message = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in flags:
            flags[a] = True
            if a == "--wait":
                flags[a] = WAIT_MINUTES
                if i + 1 < len(argv) and re.match(r"[0-9]+$", argv[i + 1]):
                    i += 1
                    flags[a] = int(argv[i])
                    if not flags[a]:
                        raise CheckError(usage)
        elif a == "-m" and takes_message and i + 1 < len(argv):
            i += 1
            message = argv[i]
        elif takes_version and version is None and not a.startswith("-"):
            version = a
        else:
            raise CheckError(usage)
        i += 1
    return version, message


def _config(root: str):
    conf = settings.load(root).data.get("release")
    sources = release.version_sources(conf)
    build = conf.get("build")
    changelog = conf.get("changelog", "CHANGELOG.md")
    return conf, sources, changelog


def _tuple(version: str) -> Tuple[int, int, int]:
    m = SEMVER.match(version)
    if not m:
        raise CheckError("version must look like X.Y.Z, got %r" % version)
    return tuple(int(x) for x in m.groups())  # type: ignore


def _guard_major(version: str, agreed: bool) -> None:
    if _tuple(version)[0] >= 1 and not agreed:
        raise CheckError("version %s is 1.0.0 or later; pass --owner-agreed once the owner has agreed to it" % version)


def _read(root: str, rel: str) -> str:
    path = os.path.join(root, rel)
    if rel not in set(gitutil.index_paths(root)):
        raise CheckError("version file is not tracked: " + rel)
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise CheckError("cannot read %s: %s" % (rel, exc))


def _write(root: str, rel: str, text: str) -> None:
    with open(os.path.join(root, rel), "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def _require_clean(root: str, paths: List[str]) -> None:
    dirty = _out(["status", "--porcelain", "--"] + paths, root)
    if dirty:
        raise CheckError("these files have uncommitted changes; commit or discard them first:\n" + dirty)


def _spans(pattern: str, text: str) -> List[Tuple[int, int]]:
    """The span of the group that matched in each match of `pattern`."""
    out = []
    for m in re.finditer(pattern, text):
        for i in range(1, (m.re.groups or 0) + 1):
            if m.group(i):
                out.append(m.span(i))
                break
    return out


def _replace_spans(text: str, spans: List[Tuple[int, int]], value: str) -> str:
    for a, b in sorted(spans, reverse=True):
        text = text[:a] + value + text[b:]
    return text


def _set_top_version(text: str, new: str) -> str:
    """`text` with the least-indented `"version": "..."` line set to `new`: the top level of a pretty-printed JSON
    file, whatever its indentation. The caller reads the file back as JSON, so a wrong guess is refused, not written."""
    found = list(re.finditer(r'(?m)^([ \t]*)("version"\s*:\s*")[^"]*(")', text))
    if not found:
        return text
    m = min(found, key=lambda x: len(x.group(1).expandtabs(8)))
    return text[:m.start(2)] + m.group(2) + new + m.group(3) + text[m.end(3):]


def set_version(source: dict, text: str, new: str) -> str:
    """`text` with every version value the source reads set to `new`."""
    kind = source.get("type")
    if kind in ("package-json", "package-lock"):
        out = _set_top_version(text, new)
        if kind == "package-lock":
            out = re.sub(r'("packages"\s*:\s*\{\s*""\s*:\s*\{[^{}]*?"version"\s*:\s*")[^"]*(")',
                         lambda m: m.group(1) + new + m.group(2), out, count=1)
        return out
    pattern = source.get("pattern") if kind == "regex" else release.PRESETS.get(kind or "")
    if not pattern:
        raise CheckError("release.source.type must be package-json, package-lock, xcode, pyproject, plist or regex")
    spans = _spans(pattern, text)
    if not spans:
        raise CheckError("no version found in " + str(source.get("path")))
    return _replace_spans(text, spans, new)


def bump_build(build: dict, text: str, where: str) -> Tuple[str, tuple, tuple]:
    """`text` with the build number raised by one in its last part; also the old and new numbers."""
    kind = build.get("type")
    pattern = build.get("pattern") if kind == "regex" else release.BUILD_PRESETS.get(kind or "")
    now = next(iter(_one(release._build_numbers(build, text, where), where)))
    new = now[:-1] + (now[-1] + 1,)
    spans = _spans(pattern, text)
    first = re.search(pattern, text)
    groups = [g for g in first.groups() if g is not None and g.strip()]
    if len(groups) == 1:
        text = _replace_spans(text, spans, ".".join(str(n) for n in new))
    else:
        last = []
        for m in re.finditer(pattern, text):
            idx = [i for i in range(1, m.re.groups + 1) if m.group(i) is not None and m.group(i).strip()]
            last.append(m.span(idx[-1]))
        text = _replace_spans(text, last, str(new[-1]))
    return text, now, new


def _one(values, where: str):
    if len(values) != 1:
        raise CheckError("%s holds more than one value" % where)
    return values


def open_heading(text: str, new: str) -> str:
    """The changelog with the heading of the version being opened. Unreleased becomes `## [new] - Unreleased`."""
    heading = "## [%s] - Unreleased" % new
    first = VERSIONED.search(text)
    if first and OPENED.match(first.group(2)):
        raise CheckError("the changelog already opens version %s" % first.group(1))
    if UNRELEASED.search(text):
        return UNRELEASED.sub(heading, text, count=1)
    if not first:
        raise CheckError('the changelog has no "## [" heading to open the version above')
    return text[:first.start()] + heading + "\n\n" + text[first.start():]


def _current_version(sources: List[dict], texts: Dict[str, str]) -> str:
    found = []
    for s in sources:
        vals = release.versions_in_text(s, texts[s["path"]])
        if len(vals) != 1:
            raise CheckError("%s holds more than one version value" % s["path"])
        found.append((s["path"], next(iter(vals))))
    if len({v for _p, v in found}) != 1:
        raise CheckError("the version files disagree: " + ", ".join("%s %s" % pv for pv in found))
    return found[0][1]


def _require_main(root: str) -> None:
    # A version opened or released off main is not what the version guard on main sees, and a branch that opens
    # one can clash with the version another session opens on main.
    branch = _out(["rev-parse", "--abbrev-ref", "HEAD"], root)
    if branch != BRANCH:
        raise CheckError("the current branch is %r, not %s" % (branch, BRANCH))


def open_main(argv: List[str], cwd: str) -> int:
    flags = {"--owner-agreed": False, "--dry-run": False}
    target, _m = _parse(argv, OPEN_USAGE, flags, True, False)
    root = gitutil.toplevel(cwd)
    conf, sources, changelog = _config(root)
    build = conf.get("build")
    paths = []
    for p in [s["path"] for s in sources] + ([build["path"]] if build else []) + [changelog]:
        if p not in paths:
            paths.append(p)
    _require_main(root)
    _require_clean(root, paths)
    texts = {p: _read(root, p) for p in paths}
    current = _current_version(sources, texts)
    if target is None:
        a, b, c = _tuple(current)
        target = "%d.%d.%d" % (a, b, c + 1)
    first = VERSIONED.search(texts[changelog])
    if first and first.group(1) == current and first.group(2).strip() == "":
        raise CheckError("the changelog already opens version %s (its heading has no date)" % current)
    if _tuple(target) <= _tuple(current):
        raise CheckError("version %s is not higher than the current %s" % (target, current))
    _guard_major(target, flags["--owner-agreed"])
    new_texts = dict(texts)
    new_texts[changelog] = open_heading(texts[changelog], target)
    for s in sources:
        if s["path"] != changelog:  # a source read from the changelog heading changes with the heading
            new_texts[s["path"]] = set_version(s, new_texts[s["path"]], target)
    build_note = ""
    if build:
        new_texts[build["path"]], old_b, new_b = bump_build(build, new_texts[build["path"]], build["path"])
        build_note = ", build %s -> %s" % (".".join(map(str, old_b)), ".".join(map(str, new_b)))
    for s in sources:
        got = release.versions_in_text(s, new_texts[s["path"]])
        if got != {target}:
            raise CheckError("%s would read %s after the edit, not %s; nothing was written" % (s["path"], ", ".join(sorted(got)), target))
    changed = [p for p in paths if new_texts[p] != texts[p]]
    subject = "chore(release): open " + target
    if flags["--dry-run"]:
        sys_out("would open %s (from %s%s) in: %s\ncommit: %s" % (target, current, build_note, ", ".join(changed), subject))
        return 0
    try:
        for p in changed:
            _write(root, p, new_texts[p])
        gitutil.run(["add", "--"] + changed, root)
        gitutil.run(["commit", "-q", "-m", subject, "--"] + changed, root, timeout=PUSH_TIMEOUT)
    except (CheckError, OSError, subprocess.SubprocessError):
        _undo(root, changed)  # the files were clean before: put them back as HEAD has them
        raise
    sys_out("opened %s (from %s%s): %s" % (target, current, build_note, ", ".join(changed)))
    return 0


def sys_out(text: str) -> None:
    sys.stdout.write(text + "\n")


def _tag_name(root: str, version: str) -> str:
    names = _out(["for-each-ref", "--format=%(refname:short)", "refs/tags"], root).split()
    plain = any(re.match(r"^\d+\.\d+\.\d+$", n) for n in names)
    prefixed = any(re.match(r"^v\d+\.\d+\.\d+$", n) for n in names)
    return version if plain and not prefixed else "v" + version


def _git_stream(args: List[str], root: str, timeout: int = PUSH_TIMEOUT) -> None:
    try:
        proc = subprocess.run(["git"] + args, cwd=root, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise CheckError("git timed out: git " + args[0])
    if proc.returncode != 0:
        raise CheckError("git %s failed (%d)" % (" ".join(args[:2]), proc.returncode))


def _inherit_pass(root: str, verified_head: str) -> None:
    """The verify run above passed the tree before the heading was dated. When it recorded that tree as passed,
    the release commit (which changes only the changelog heading's date) carries the pass, so the push does not
    run the tests again."""
    from . import testgate
    s = settings.load(root)
    if not s.data.get("test"):
        return
    if testgate.is_recorded(root, testgate.code_tree(root, s.data, verified_head)):
        testgate.record(root, s, testgate.code_tree(root, s.data, "HEAD"))


def _undo(root: str, paths: List[str]) -> None:
    gitutil.run(["restore", "--staged", "--worktree", "--source=HEAD", "--"] + paths, root)


def _ready(root: str, agreed: bool) -> Tuple[str, str, str, str, str]:
    """(version, changelog path, its text, tag, HEAD) when this checkout can be released; raises CheckError when not."""
    conf, sources, changelog = _config(root)
    paths = []
    for p in [s["path"] for s in sources] + [changelog]:
        if p not in paths:
            paths.append(p)
    texts = {p: _read(root, p) for p in paths}
    version = _current_version(sources, texts)
    _guard_major(version, agreed)
    _require_main(root)
    status = _out(["status", "--porcelain"], root)
    if status:
        raise CheckError("the working tree is not clean; commit or discard first:\n" + status)
    first = VERSIONED.search(texts[changelog])
    if not first or first.group(1) != version:
        raise CheckError("the top changelog heading does not name version %s" % version)
    if DATED.match(first.group(2)):
        raise CheckError("the changelog heading for %s already has a date; nothing to release (run commit-checks open for the next version)" % version)
    if not is_open(first.group(2)):
        raise CheckError("cannot read the top changelog heading: " + first.group(0))
    tag = _tag_name(root, version)
    if gitutil.run(["rev-parse", "-q", "--verify", "refs/tags/" + tag], root, ok=(0, 1)).returncode == 0:
        raise CheckError("tag %s already exists locally" % tag)
    if not os.access(os.path.join(root, VERIFY), os.X_OK):
        raise CheckError("%s is missing or not executable" % VERIFY)
    gitutil.run(["fetch", "--quiet", ORIGIN], root, timeout=PUSH_TIMEOUT)
    if _out(["ls-remote", "--tags", ORIGIN, "refs/tags/" + tag], root, timeout=PUSH_TIMEOUT):
        raise CheckError("tag %s already exists on %s" % (tag, ORIGIN))
    head = _out(["rev-parse", "HEAD"], root)
    remote = _out(["rev-parse", "-q", "--verify", "refs/remotes/%s/%s" % (ORIGIN, BRANCH)], root, ok=(0, 1))
    if not remote:
        raise CheckError("%s/%s not found" % (ORIGIN, BRANCH))
    if head != remote:
        raise CheckError("HEAD (%s) is not %s/%s (%s); pull or push first" % (head[:7], ORIGIN, BRANCH, remote[:7]))
    return version, changelog, texts[changelog], tag, head


def release_main(argv: List[str], cwd: str) -> int:
    flags = {"--owner-agreed": False, "--dry-run": False, "--wait": False}
    _v, message = _parse(argv, RELEASE_USAGE, flags, False, True)
    root = gitutil.toplevel(cwd)
    ready = _ready(root, flags["--owner-agreed"])
    version, changelog, text, tag, head = ready
    subject = message or "chore(release): " + version
    if not release.CONVENTIONAL.match(subject):
        raise CheckError("subject must look like type(scope): summary, got: " + subject)
    from . import releasetested
    if flags["--wait"]:
        releasetested.wait(root, settings.load(root).data, tag, head, flags["--wait"])
        if _ready(root, flags["--owner-agreed"]) != ready:
            raise CheckError("the checkout or %s/%s changed during the wait; run the command again" % (ORIGIN, BRANCH))
    stops, notices = releasetested.hold(root, settings.load(root).data, [(tag, head)])
    for line in notices:
        sys.stderr.write(line + "\n")
    if stops:  # asked before the long verify run; the push asks again
        raise CheckError("\n".join(stops))
    today = datetime.date.today().isoformat()
    first = VERSIONED.search(text)
    dated = text[:first.start()] + "## [%s] - %s" % (version, today) + text[first.end():]
    if flags["--dry-run"]:
        sys_out("would release %s: verify, date the heading %s, commit %r, tag %s, push %s and the tag together (atomic)" % (version, today, subject, tag, BRANCH))
        return 0
    # Verify the clean tree, before the heading is dated: with only the changelog changed, a script that skips its
    # tests for docs-only changes would skip them here. The release commit's own hooks check the dated heading.
    try:
        verified = subprocess.run([os.path.join(root, VERIFY)], cwd=root).returncode == 0
    except OSError as exc:
        raise CheckError("cannot run %s: %s" % (VERIFY, exc))
    if not verified:
        raise CheckError("%s failed; nothing was changed or committed" % VERIFY)
    if _out(["status", "--porcelain", "--untracked-files=no"], root) or _out(["rev-parse", "HEAD"], root) != head:
        raise CheckError("%s changed tracked files or HEAD; nothing was committed" % VERIFY)
    _write(root, changelog, dated)
    try:
        gitutil.run(["add", "--", changelog], root)
        gitutil.run(["commit", "-q", "-m", subject, "--", changelog], root, timeout=PUSH_TIMEOUT)
    except (CheckError, OSError, subprocess.SubprocessError):
        _undo(root, [changelog])
        raise
    head_subject = _out(["log", "-1", "--format=%s", "HEAD"], root)
    gitutil.run(["tag", "-a", tag, "-m", head_subject, "HEAD"], root)
    _inherit_pass(root, head)
    _git_stream(["push", "--atomic", ORIGIN, BRANCH, tag], root)  # the commit and its tag land together or not at all
    head = _out(["rev-parse", "HEAD"], root)
    refs = _out(["ls-remote", ORIGIN, "refs/tags/%s^{}" % tag, "refs/tags/" + tag], root, timeout=PUSH_TIMEOUT)
    remote_sha = refs.splitlines()[-1].split()[0] if refs else ""
    if remote_sha != head:
        raise CheckError("remote tag %s is %s, HEAD is %s" % (tag, remote_sha or "missing", head))
    sys_out("release: %s is on %s at %s" % (tag, ORIGIN, head))
    return 0

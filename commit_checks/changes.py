"""docs-only: tell a repository's verify script whether a change touches only docs."""
from __future__ import annotations

import fnmatch
import os
from typing import Any, List, Tuple

from . import gitutil
from .errors import CheckError


def changed_files(root: str) -> List[str]:
    """Staged and unstaged tracked changes (both sides of a rename), plus untracked files that are not ignored."""
    tracked = gitutil.split_z(gitutil.run(["diff", "HEAD", "--name-only", "-z", "--no-renames"], root).stdout)
    # Staged on its own too: a file staged and then set back on disk has no difference to HEAD there.
    staged = gitutil.split_z(gitutil.run(["diff", "--cached", "--name-only", "-z", "--no-renames"], root).stdout)
    untracked = gitutil.split_z(gitutil.run(["ls-files", "--others", "--exclude-standard", "-z"], root).stdout)
    return sorted(set(tracked) | set(staged) | set(untracked))


def is_doc(path: str, conf: Any) -> bool:
    # The whole path only, never the bare file name: "README.md" must not cover "src/Button/README.md".
    match = lambda pats: any(fnmatch.fnmatchcase(path, p) for p in pats)
    return match(conf["paths"]) and not match(conf.get("except", []))


def classify(root: str, data: dict) -> Tuple[bool, str]:
    """(True, why) only when every changed file is provably docs. Anything unclear counts as code."""
    conf = data.get("docs_only")
    if conf is None:
        return False, "code: no docs_only setting"
    if os.environ.get("CI"):
        return False, "code: CI is set"
    if gitutil.run(["rev-parse", "--verify", "--quiet", "HEAD"], root, ok=(0, 1)).returncode != 0:
        return False, "code: no commits yet"
    files = changed_files(root)
    if not files:
        return False, "code: no changes (verify the whole repository)"
    code = [p for p in files if not is_doc(p, conf)]
    if code:
        more = " (and %d more)" % (len(code) - 1) if len(code) > 1 else ""
        return False, "code: %s%s" % (code[0], more)
    return True, "docs-only: %d changed file%s, all docs" % (len(files), "" if len(files) == 1 else "s")


def _kept_out(path: str, conf: Any) -> bool:
    """True when `paths` covers the file but `except` takes it back out."""
    match = lambda pats: any(fnmatch.fnmatchcase(path, p) for p in pats)
    return match(conf["paths"]) and match(conf.get("except", []))


def _verify_commit(root: str, ref: str) -> None:
    if not ref or gitutil.run(["rev-parse", "--verify", "--quiet", ref + "^{commit}"], root, ok=(0, 1)).returncode != 0:
        raise CheckError("not a commit: %s" % ref)


def commit_files(root: str, commit: str) -> List[str]:
    """Files a commit changes against its first parent (a root commit against the empty tree), sorted."""
    parents = gitutil.run(["log", "-1", "--format=%P", commit], root).stdout.decode("utf-8", "replace").split()
    args = ["diff-tree", "-r", "--name-only", "-z", "--no-renames", "--no-commit-id"]
    args += [parents[0], commit] if parents else ["--root", commit]
    return sorted(gitutil.split_z(gitutil.run(args, root).stdout))


def pushed_docs_only(root: str, data: dict, revspec: str) -> bool:
    """True only when the docs_only setting exists and every commit in revspec changes docs only.
    Judged on the commits themselves, never the working tree. An empty or unreadable range is not docs."""
    conf = data.get("docs_only")
    if conf is None:
        return False
    commits = gitutil.run(["rev-list"] + revspec.split(), root).stdout.decode("utf-8", "replace").split()
    if not commits:
        return False
    return all(all(is_doc(p, conf) for p in commit_files(root, c)) for c in commits)


def classify_range(root: str, data: dict, base: str, tip: str) -> Tuple[bool, str]:
    """(True, report) only when every commit in base..tip changes docs only. Anything unclear counts as code."""
    conf = data.get("docs_only")
    if conf is None:
        return False, "code: no docs_only setting"
    if os.environ.get("CI"):
        return False, "code: CI is set"
    _verify_commit(root, base)
    _verify_commit(root, tip)
    span = "%s..%s" % (base, tip)
    commits = gitutil.run(["rev-list", "--reverse", span], root).stdout.decode("utf-8", "replace").split()
    if not commits:
        return False, "code: no commits in %s (nothing to judge)" % span
    lines: List[str] = []
    code_commits = 0
    kept: set = set()
    other_code = False
    for commit in commits:
        subject = gitutil.run(["log", "-1", "--format=%s", commit], root).stdout.decode("utf-8", "replace").rstrip("\n")
        files = commit_files(root, commit)
        code = [p for p in files if not is_doc(p, conf)]
        for p in code:
            if _kept_out(p, conf):
                kept.add(p)
            else:
                other_code = True
        short = commit[:12]
        if not code:
            lines.append("%s docs  %s" % (short, subject))
            continue
        code_commits += 1
        first = code[0] + (" (docs_only.except)" if _kept_out(code[0], conf) else "")
        more = " (and %d more)" % (len(code) - 1) if len(code) > 1 else ""
        lines.append("%s code  %s  [%s%s]" % (short, subject, first, more))
    if not code_commits:
        lines.append("docs-only: %d commit%s in %s, all docs" % (len(commits), "" if len(commits) == 1 else "s", span))
        return True, "\n".join(lines)
    lines.append("code: %d of %d commits in %s change code" % (code_commits, len(commits), span))
    if kept:
        lines.append("kept out by docs_only.except: %s%s" % (", ".join(sorted(kept)), "" if other_code else " (no other code)"))
    return False, "\n".join(lines)

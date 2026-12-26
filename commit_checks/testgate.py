"""The test gate: a repository's `test` command must have passed on the tree a push carries.

`passed record` stores the hash of the tree a gate tested under the git directory. `pre-push` lets a push
through when the pushed tip's tree is recorded, or when every pushed commit is docs by the `docs_only` rule;
otherwise it runs the `test` command, and refuses the push when it fails.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from typing import List, Optional, Tuple

from . import changes, gitutil, lastrun
from .errors import CheckError, Finding

KEEP = 200  # most records kept per repository
DROP_ENV = ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_PREFIX")


def _test_command(conf) -> str:
    cmd = conf.data.get("test")
    if not cmd:
        raise CheckError("settings: no `test` command is set")
    return cmd


def _store(root: str) -> str:
    return gitutil.state_path(root, "passed")


def _read(root: str) -> List[str]:
    try:
        with open(_store(root), encoding="utf-8") as fh:
            return [ln.strip() for ln in fh if ln.strip()]
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise CheckError("cannot read the record of passed trees: %s" % exc)


def is_recorded(root: str, tree: str) -> bool:
    return tree in _read(root)


def code_tree(root: str, data: dict, commit: str = "") -> str:
    """The tree of the code: everything on disk that git does not ignore (tracked files as they are now, staged
    or not, plus untracked files), or the tree of `commit`, with every path that `docs_only` counts as docs
    removed. Without a `docs_only` setting nothing is removed. It is built in a throwaway copy of the index, so
    the real index never changes. Docs are left out so that another session's edit to a roadmap or other doc
    during a build neither spoils a pass nor demands a rerun."""
    conf = data.get("docs_only")
    index = gitutil.run(["rev-parse", "--path-format=absolute", "--git-path", "index"], root).stdout.decode().strip()
    with tempfile.TemporaryDirectory(prefix="commit-checks-tree-") as tmp:
        copy = os.path.join(tmp, "index")
        if not commit and os.path.exists(index):
            shutil.copy2(index, copy)  # keep the mtime: git reads it to spot racily clean entries
        env = gitutil.clean_env()
        env["GIT_INDEX_FILE"] = copy

        def git(args, input_bytes=None):
            proc = subprocess.run(["git"] + args, cwd=root, capture_output=True, env=env, input=input_bytes,
                                  timeout=gitutil.GIT_TIMEOUT)
            if proc.returncode != 0:
                raise CheckError("git %s failed: %s" % (args[0], proc.stderr.decode("utf-8", "replace").strip()[:300]))
            return proc.stdout

        git(["read-tree", commit] if commit else ["add", "-A"])
        if conf is not None:
            names = gitutil.split_z(git(["ls-files", "-z"]))
            docs = [n for n in names if changes.is_doc(n, conf)]
            if docs:
                git(["update-index", "--force-remove", "-z", "--stdin"], b"".join(n.encode("utf-8", "surrogateescape") + b"\0" for n in docs))
        return git(["write-tree"]).decode().strip()


def record(root: str, conf, tree: str = "") -> str:
    _test_command(conf)
    tree = tree or code_tree(root, conf.data)
    lines = [ln for ln in _read(root) if ln != tree] + [tree]
    gitutil.write_state(_store(root), "\n".join(lines[-KEEP:]) + "\n")
    return tree


def passed_main(argv: List[str], cwd: str) -> int:
    if argv != ["record"]:
        raise CheckError("usage: commit-checks passed record")
    from . import settings
    root = gitutil.toplevel(cwd)
    conf = settings.load(root)
    _test_command(conf)
    docs, why = changes.classify(root, conf.data)
    if docs:
        # A gate that skips its tests for docs must not vouch for the tree: a docs commit on top of untested code
        # would otherwise carry that code through the push.
        sys.stdout.write("commit-checks passed: not recorded (%s; tests may have been skipped)\n" % why)
        return 0
    tree = record(root, conf)
    sys.stdout.write("commit-checks passed: recorded tree %s\n" % tree[:12])
    return 0


def _run_test(root: str, cmd: str) -> int:
    argv = ["sh", "-c", cmd]  # the command wraps its own heavy steps in heavy-run; wrapping it all would hold the lock through its light steps
    env = {k: v for k, v in os.environ.items() if k not in DROP_ENV}
    try:
        return subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL, stdout=sys.stderr, env=env).returncode
    except OSError as exc:
        raise CheckError("cannot run the test command: %s" % exc)


def ranges(root: str, conf, pushed: List[Tuple[str, str, Optional[str]]], usual: List[str]) -> List[Tuple[str, Optional[str]]]:
    """(range, commit the push replaces) to judge for each pushed (remote ref, local sha, remote sha or None).
    `usual` holds the ranges the scans use, which leave out what any remote has. That is not enough for the default
    branch: a commit can reach another branch untested, from a machine without the hooks, and a fast-forward would
    then bring it in unseen. So the default branch is judged on everything it does not hold itself yet, and first; a
    tag or branch pushed with it at the same commit needs no second look."""
    if not conf.data.get("test"):
        return []
    default = lastrun.default_branches(root, [ref for ref, _sha, _held in pushed])
    out: List[Tuple[str, Optional[str]]] = []
    seen = set()
    for ref, sha, held in pushed:
        if ref in default:
            out.append(("%s --not %s" % (sha, held) if held else sha, held))
            seen.add(sha)
    for (ref, sha, _held), revspec in zip(pushed, usual):
        if ref not in default and gitutil.run(["rev-parse", sha + "^{}"], root).stdout.decode().strip() not in seen:
            out.append((revspec, None))
    return out


def check(ctx) -> List[Finding]:
    """pre-push: one pushed range (`TIP --not ...`). CI runs its own tests, so it skips this."""
    conf = ctx.settings
    cmd = conf.data.get("test")
    if not cmd or os.environ.get("CI") or not ctx.revspec:
        return []
    root = ctx.root
    tip = ctx.revspec.split()[0]
    if not gitutil.run(["rev-list", "-n1"] + ctx.revspec.split(), root).stdout.strip():
        return []  # nothing new is pushed (a tag on a known commit, say)
    tree = code_tree(root, conf.data, tip + "^{commit}")
    if is_recorded(root, tree):
        return []
    if changes.pushed_docs_only(root, conf.data, ctx.revspec):
        return []
    if ctx.replaces and code_tree(root, conf.data, ctx.replaces) == tree:
        return []  # the branch holds exactly this code already, such as after a merge of a docs branch that had merged it
    if code_tree(root, conf.data) != tree:
        return [Finding("test-gate", "", 0, "the pushed commit's code has not passed the tests and the working tree's code differs from it, "
                        "so the tests cannot run on it here: commit or stash the other changes if they are yours; if another session "
                        "works here, push from a clean worktree (git worktree add --detach FOLDER %s)" % tip[:12])]
    sys.stderr.write("commit-checks: running the test command on the pushed tree: %s\n" % cmd)
    code = _run_test(root, cmd)
    if code != 0:
        return [Finding("test-gate", "", 0, "the test command failed (exit %d); nothing was pushed" % code)]
    record(root, conf, tree)
    return []

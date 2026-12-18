#!/usr/bin/env python3
"""Loader for the shared commit-checks package.

Reads .commit-checks.json (release tag and exact commit), gets that exact version from the local
package folder (COMMIT_CHECKS_PATH, or git config --global commit-checks.path) or else from the settings' source URL,
checks the commit ID, and runs it on the Python this machine names (git config --global commit-checks.python, an
absolute path), else on the Python that started the loader. Any mismatch fails. Do not edit: `commit-checks verify` fails
when this file differs from the pinned release's template.
"""
import json
import io
import os
import subprocess
import sys
import tarfile
import tempfile


def die(message):
    sys.stderr.write("ERROR: %s\n" % message)
    sys.exit(2)


def clean_env():
    # A hook exports GIT_DIR (absolute in a linked worktree) and GIT_INDEX_FILE, which point git at the
    # consumer's repository instead of the folder it was asked to use.
    return {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}


def git(args, cwd=None, clean=False):
    env = clean_env() if clean else None
    try:
        proc = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, timeout=300, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        die("git failed: %s" % exc)
    return proc.returncode, proc.stdout.decode("utf-8", "replace").strip(), proc.stderr.decode("utf-8", "replace").strip()


def resolve(repo, tag):
    code, out, _err = git(["rev-parse", "--verify", "--quiet", tag + "^{commit}"], cwd=repo, clean=True)
    return out if code == 0 else ""


def export(repo, commit, dest):
    try:
        proc = subprocess.run(["git", "archive", "--format=tar", commit], cwd=repo, capture_output=True, timeout=300,
                              env=clean_env())
    except (OSError, subprocess.TimeoutExpired) as exc:
        die("git archive failed: %s" % exc)
    if proc.returncode != 0:
        die("git archive failed: %s" % proc.stderr.decode("utf-8", "replace").strip()[:200])
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
        for member in tar.getmembers():
            name = os.path.normpath(member.name)
            if name.startswith("..") or os.path.isabs(name) or member.issym() or member.islnk():
                die("unsafe path in the package archive")
        tar.extractall(dest)
    with open(os.path.join(dest, ".commit"), "w") as fh:
        fh.write(commit + "\n")


def named_python():
    """The Python this machine names, or None. A value that cannot run prints one notice line and counts as none."""
    code, value, err = git(["config", "--global", "--type=path", "--get", "commit-checks.python"], clean=True)
    if code == 1 and not value:
        return None  # the setting is absent
    if code != 0:
        return refuse(value, "git config failed: %s" % (err[:100] or "exit %d" % code))
    if not os.path.isabs(value):
        return refuse(value, "not an absolute path")
    if not os.path.exists(value):
        return refuse(value, "no such file")
    if not os.path.isfile(value):
        return refuse(value, "not a file")
    if not os.access(value, os.X_OK):
        return refuse(value, "not executable")
    return value


def refuse(value, reason):
    sys.stderr.write("commit-checks: commit-checks.python names %s, which cannot run (%s); using %s\n"
                     % (value, reason, sys.executable))
    return None


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    code, out, _ = git(["rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"], cwd=here, clean=True)
    lines = out.split("\n")
    if code != 0 or len(lines) != 2 or not lines[0]:
        die("not inside a git repository")
    root, common = lines
    if os.path.realpath(here) != os.path.realpath(os.path.join(root, "scripts")):
        die("this loader must live at <repository root>/scripts/commit-checks")
    try:
        with open(os.path.join(root, ".commit-checks.json"), encoding="utf-8") as fh:
            settings = json.load(fh)
        tag, commit = settings["version"], settings["commit"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        die("cannot read version and commit from .commit-checks.json: %s" % exc)
    if len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit):
        die("settings: commit must be a full 40-character commit ID")
    cache = os.path.join(common, "commit-checks", commit)
    marker = os.path.join(cache, ".commit")
    ok = False
    if os.path.isfile(marker):
        with open(marker) as fh:
            ok = fh.read().strip() == commit and os.path.isfile(os.path.join(cache, "run_checks.py"))
    if not ok:
        local = os.environ.get("COMMIT_CHECKS_PATH") or git(["config", "--global", "--get", "commit-checks.path"])[1]
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        stage = tempfile.mkdtemp(prefix="load-", dir=os.path.dirname(cache))
        tmp_clone = None
        try:
            repo = None
            if local and os.path.isdir(local):
                repo = local
            else:
                source = settings.get("source")
                if not source:
                    die("no local package folder (COMMIT_CHECKS_PATH or git config --global commit-checks.path) and no source in settings")
                tmp_clone = tempfile.mkdtemp(prefix="clone-", dir=os.path.dirname(cache))
                code, _o, err = git(["clone", "--quiet", "--no-checkout", source, tmp_clone], clean=True)
                if code != 0:
                    die("cannot fetch the package from its source: %s" % err[:200])
                repo = tmp_clone
            found = resolve(repo, tag)
            if found != commit:
                die("release %s is %s, but the settings pin %s" % (tag, found or "not found", commit))
            dest = os.path.join(stage, "pkg")
            os.mkdir(dest)
            export(repo, commit, dest)
            if os.path.isdir(cache):
                import shutil
                shutil.rmtree(cache)
            os.rename(dest, cache)
        finally:
            import shutil
            shutil.rmtree(stage, ignore_errors=True)
            if tmp_clone:
                shutil.rmtree(tmp_clone, ignore_errors=True)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONSAFEPATH")}
    script = os.path.join(cache, "run_checks.py")
    named = named_python()
    if named:
        try:
            os.execve(named, [named, "-s", "-B", script] + sys.argv[1:], env)
        except OSError as exc:
            refuse(named, str(exc))
    os.execve(sys.executable, [sys.executable, "-s", "-B", script] + sys.argv[1:], env)


main()

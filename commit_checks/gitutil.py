"""Safe git helpers. Every call fails closed: a git error raises CheckError."""
from __future__ import annotations

import os
import subprocess
from typing import Collection, Dict, List, Optional

from .errors import CheckError

GIT_TIMEOUT = 120


def clean_env() -> dict:
    # Every scanner flag has a variable; BETTERLEAKS_VALIDATE and _ANALYZE would send found secrets to provider APIs.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITLEAKS", "BETTERLEAKS"))}
    env["LC_ALL"] = "C"
    env["GOMEMLIMIT"] = "512MiB"  # holds a full-history scan near 850 MB instead of 1.3 GB
    return env


def _subcommand(args: List[str]) -> str:
    """The git subcommand without its flags, for error text."""
    return next((a for a in args if not a.startswith("-")), "")


def _spawn(args: List[str], cwd: str, env: dict, input_bytes: Optional[bytes] = None, timeout: int = GIT_TIMEOUT):
    try:
        return subprocess.run(["git"] + args, cwd=cwd, input=input_bytes, capture_output=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise CheckError("git is not installed")
    except subprocess.TimeoutExpired:
        raise CheckError("git timed out: git " + _subcommand(args))


def _saved_index(cwd: str, env: dict) -> Optional[str]:
    """The index of the commit in progress, which the hooks save before they unset Git's variables for the
    repository's own commands; None unless `cwd` is in the repository it was saved for. Git's own variable wins."""
    index = env.get("COMMIT_CHECKS_INDEX")
    if not index or "GIT_INDEX_FILE" in env:
        return None
    saved_for = env.get("COMMIT_CHECKS_INDEX_REPO")
    if not saved_for:
        raise CheckError("COMMIT_CHECKS_INDEX is set without COMMIT_CHECKS_INDEX_REPO")
    if os.path.realpath(index) == os.path.join(os.path.realpath(saved_for), "index"):
        return None  # a repository's usual index: git reads it anyway, and it need not exist yet
    proc = _spawn(["rev-parse", "--absolute-git-dir"], cwd, env)
    if proc.returncode == 128:  # not a repository, so not the saved one
        return None
    if proc.returncode != 0:
        raise CheckError("git rev-parse failed (%d)" % proc.returncode)
    git_dir = os.path.realpath(proc.stdout.decode("utf-8", "surrogateescape").rstrip("\n"))
    if git_dir != os.path.realpath(saved_for):
        return None
    if not os.path.isfile(index):  # git would read a missing index as an empty one, and every staged check would pass
        raise CheckError("the index saved in COMMIT_CHECKS_INDEX is gone: %s" % index)
    return index


def run(args: List[str], cwd: str, input_bytes: Optional[bytes] = None, ok=(0,), timeout: int = GIT_TIMEOUT):
    env = clean_env()
    index = _saved_index(cwd, env)
    if index:
        env["GIT_INDEX_FILE"] = index
    proc = _spawn(args, cwd, env, input_bytes, timeout)
    if proc.returncode not in ok:
        err = proc.stderr.decode("utf-8", "replace").strip()[:300]
        raise CheckError("git %s failed (%d): %s" % (_subcommand(args), proc.returncode, err))
    return proc


def toplevel(cwd: str) -> str:
    out = run(["rev-parse", "--show-toplevel"], cwd).stdout.decode("utf-8", "replace").strip()
    if not out:
        raise CheckError("not inside a git repository")
    return out


def git_common_dir(root: str) -> str:
    out = run(["rev-parse", "--git-common-dir"], root).stdout.decode("utf-8", "replace").strip()
    return out if os.path.isabs(out) else os.path.normpath(os.path.join(root, out))


def state_path(root: str, name: str) -> str:
    """Where commit-checks remembers something about a repository, shared by its worktrees."""
    return os.path.join(git_common_dir(root), "commit-checks", name)


def write_state(path: str, text: str) -> None:
    """Replace the file in one step, so a reader never sees half of it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def split_z(data: bytes) -> List[str]:
    return [p.decode("utf-8", "surrogateescape") for p in data.split(b"\0") if p]


def staged_added_paths(root: str) -> List[str]:
    """Paths added, copied, modified or renamed in the index. Deletions are not listed."""
    out = run(["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", "--no-renames"], root).stdout
    return split_z(out)


def range_paths(root: str, revspec: str, without: Collection[str] = ()) -> List[str]:
    """Every path the commits of a range add or change, each once; a merge counts for what it changes itself.
    `without` leaves out what these commits, given by full ID, change."""
    args, given = revspec.split(), None
    if without:
        ids = run(["rev-list"] + args, root).stdout.decode("ascii").split()
        given = "".join(i + "\n" for i in ids if i not in without).encode("ascii")
        if not given:
            return []
        args = ["--no-walk", "--stdin"]
    out = run(["log", "-c", "--name-only", "--diff-filter=ACMR", "--no-renames", "--format=", "-z"] + args, root, given).stdout
    return list(dict.fromkeys(split_z(out)))


def index_paths(root: str) -> List[str]:
    return split_z(run(["ls-files", "-z"], root).stdout)


def index_files(root: str, paths: List[str]) -> Dict[str, bytes]:
    """The staged content of every path, read by one git process. A path git can't give is an error, never left out."""
    # git takes one name a line, so a path that holds a newline gets a call of its own.
    out = {p: run(["show", ":" + p], root).stdout for p in paths if "\n" in p}
    asked = [p for p in paths if p not in out]
    if not asked:
        return out
    data = run(["cat-file", "--batch"], root, "".join(":%s\n" % p for p in asked).encode("utf-8", "surrogateescape")).stdout
    at = 0
    for path in asked:
        end = data.find(b"\n", at)
        header = data[at:end].split(b" ") if end >= 0 else []
        if len(header) != 3 or header[1] != b"blob" or not header[2].isdigit():
            raise CheckError("git cat-file gave no content for %s" % path)
        start, at = end + 1, end + 1 + int(header[2])
        if data[at:at + 1] != b"\n":
            raise CheckError("git cat-file cut %s short" % path)
        out[path] = data[start:at]
        at += 1
    if at != len(data):
        raise CheckError("git cat-file gave more than was asked for")
    return out


def export_paths(root: str, paths: List[str], dest: str) -> None:
    """Write the staged content of these paths into dest, whatever the files on disk say."""
    names = "".join(p + "\0" for p in paths).encode("utf-8", "surrogateescape")
    run(["checkout-index", "-f", "-z", "--stdin", "--prefix=" + dest.rstrip("/") + "/"], root, names, timeout=600)


def export_index(root: str, dest: str) -> None:
    """Write exactly what is staged into dest, whatever the files on disk say."""
    prefix = dest.rstrip("/") + "/"
    run(["checkout-index", "-a", "-f", "--prefix=" + prefix], root, timeout=600)

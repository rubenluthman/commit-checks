"""Safe git helpers. Every call fails closed: a git error raises CheckError."""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from typing import Collection, Dict, List, Optional, Tuple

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
    rest = args[2:] if args[:1] == ["-c"] else args
    return next((a for a in rest if not a.startswith("-")), "")


def _spawn(args: List[str], cwd: str, env: dict, input_bytes: Optional[bytes] = None, timeout: int = GIT_TIMEOUT):
    try:
        return subprocess.run(["git"] + args, cwd=cwd, input=input_bytes, capture_output=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise CheckError("git is not installed")
    except subprocess.TimeoutExpired:
        raise CheckError("git timed out: git " + _subcommand(args))


_git_dirs: Dict[Tuple[str, Optional[str]], str] = {}  # (folder, GIT_DIR) -> its git folder, which no run moves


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
    folder = (os.path.abspath(cwd), env.get("GIT_DIR"))
    if folder not in _git_dirs:
        proc = _spawn(["rev-parse", "--absolute-git-dir"], cwd, env)
        if proc.returncode == 128:  # not a repository, so not the saved one
            return None
        if proc.returncode != 0:
            raise CheckError("git rev-parse failed (%d)" % proc.returncode)
        _git_dirs[folder] = os.path.realpath(proc.stdout.decode("utf-8", "surrogateescape").rstrip("\n"))
    if _git_dirs[folder] != os.path.realpath(saved_for):
        return None
    if not os.path.isfile(index):  # git would read a missing index as an empty one, and every staged check would pass
        raise CheckError("the index saved in COMMIT_CHECKS_INDEX is gone: %s" % index)
    return index


def _git_env(cwd: str) -> dict:
    env = clean_env()
    index = _saved_index(cwd, env)
    if index:
        env["GIT_INDEX_FILE"] = index
    return env


def run(args: List[str], cwd: str, input_bytes: Optional[bytes] = None, ok=(0,), timeout: int = GIT_TIMEOUT):
    proc = _spawn(args, cwd, _git_env(cwd), input_bytes, timeout)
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


def grep_index(root: str, args: List[str]) -> List[Tuple[str, int, bytes]]:
    """(path, line number, line) of every line of the staged text files that `git grep` matches."""
    data = run(["grep", "--cached", "-I", "-n", "-z"] + args, root, ok=(0, 1)).stdout
    out, at = [], 0
    while at < len(data):
        path_end = data.find(b"\0", at)
        number_end = data.find(b"\0", path_end + 1)
        end = data.find(b"\n", number_end + 1)
        number = data[path_end + 1:number_end]
        if min(path_end, number_end, end) < 0 or not number.isdigit():
            raise CheckError("cannot read git grep output")
        out.append((data[at:path_end].decode("utf-8", "surrogateescape"), int(number), data[number_end + 1:end]))
        at = end + 1
    return out


class Objects:
    """Reads what the index and the commits hold through one `git cat-file --batch`, which starts at the first question
    and runs until `close`. A name is what git takes: `:path` for a staged file, `HEAD:path`, `refs/tags/v1.0.0`."""

    def __init__(self, root: str):
        self.root = root
        self._proc: Optional[subprocess.Popen] = None
        self._said = None  # the file that takes git's error text
        self._late = False

    def blob(self, name: str) -> Optional[bytes]:
        """A file's content, or None when git has no such file."""
        return self.blobs([name])[0]

    def blobs(self, names: List[str]) -> List[Optional[bytes]]:
        found = self._ask(names)
        return [f[2] if f is not None and f[1] == b"blob" else None for f in found]

    def commit(self, name: str) -> Optional[str]:
        """The full ID of the commit a name leads to, or None."""
        found = self._ask([name + "^{commit}"])[0]
        return found[0].decode("ascii") if found is not None else None

    def _ask(self, names: List[str]) -> List[Optional[Tuple[bytes, bytes, bytes]]]:
        if not names:
            return []
        if self._proc is None:
            self._said = tempfile.TemporaryFile()
            try:
                self._proc = subprocess.Popen(["git", "cat-file", "--batch"], cwd=self.root, stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE, stderr=self._said, env=_git_env(self.root))
            except FileNotFoundError:
                raise CheckError("git is not installed")
        timer = threading.Timer(GIT_TIMEOUT, self._stop)
        timer.start()
        try:
            return [self._one(name) for name in names]
        finally:
            timer.cancel()

    def _stop(self) -> None:
        self._late = True
        self._proc.kill()

    def _one(self, name: str) -> Optional[Tuple[bytes, bytes, bytes]]:
        """One question and its answer: (object ID, type, content), or None when git has no such object."""
        if "\n" in name or name.endswith("\r"):  # git takes one name a line, so this one gets a process of its own
            proc = run(["show", name], self.root, ok=(0, 128))
            return (b"", b"blob", proc.stdout) if proc.returncode == 0 else None
        asked = name.encode("utf-8", "surrogateescape")
        try:
            self._proc.stdin.write(asked + b"\n")
            self._proc.stdin.flush()
        except OSError:
            raise self._broken(name)
        header = self._proc.stdout.readline()
        if header == asked + b" missing\n":
            return None
        parts = header.rstrip(b"\n").split(b" ")
        if not header.endswith(b"\n") or len(parts) != 3 or not parts[2].isdigit():
            raise self._broken(name)
        size = int(parts[2])
        data = self._proc.stdout.read(size + 1)
        if len(data) != size + 1 or data[size:] != b"\n":
            raise self._broken(name)
        return parts[0], parts[1], data[:size]

    def _broken(self, name: str) -> CheckError:
        if self._late:
            return CheckError("git timed out: git cat-file")
        self._said.seek(0)
        err = self._said.read().decode("utf-8", "replace").strip()[:300]
        return CheckError("git cat-file gave no content for %s%s" % (name.lstrip(":"), ": " + err if err else ""))

    def close(self) -> None:
        proc, said, self._proc, self._said = self._proc, self._said, None, None
        if proc is not None:
            proc.kill()  # it only reads, and one that hangs must not hold up the end of the run
            proc.stdout.close()
            try:
                proc.stdin.close()
            except OSError:  # it had already stopped
                pass
            proc.wait()
        if said is not None:
            said.close()


def export_paths(root: str, paths: List[str], dest: str) -> None:
    """Write the staged content of these paths into dest, whatever the files on disk say."""
    names = "".join(p + "\0" for p in paths).encode("utf-8", "surrogateescape")
    run(["checkout-index", "-f", "-z", "--stdin", "--prefix=" + dest.rstrip("/") + "/"], root, names, timeout=600)


def export_index(root: str, dest: str) -> None:
    """Write exactly what is staged into dest, whatever the files on disk say."""
    prefix = dest.rstrip("/") + "/"
    run(["checkout-index", "-a", "-f", "--prefix=" + prefix], root, timeout=600)

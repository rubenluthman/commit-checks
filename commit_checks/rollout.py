"""roll-out: move every consumer of the shared packages to release tags.

Dry run unless --apply. Exit 0: every consumer is current, updated, waiting for its next version or a local-path reference.
Exit 1: some consumer was skipped, held, blocked, interrupted or failed its checks, or a repository that loads
a package is missing from the list. Exit 2: the command could not run, or the run was stopped by a signal.

Only consumers whose `packages` name a requested package are worked on. The list is checked both
ways: a listed package with no pin found, and a pin the list does not name, both block.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from typing import IO, Dict, List, Optional, Tuple

from . import gitutil
from .errors import CheckError
from . import pinreport
from .consumerlist import Consumers, load_list, not_found_text, not_listed_text
from .pins import LOADER_FILE, PIN_TYPES, Pin, PinType, Target

OK = {"updated", "would update", "current", "local", "range", "waits"}
VERIFY_TIMEOUT = 4 * 3600  # a consumer's verification script and each of its commits, not counting waits for the lock
VERIFY_TIMEOUT_ENV = "COMMIT_CHECKS_ROLL_OUT_VERIFY_TIMEOUT"  # seconds; a test seam
WAIT_LINE = b"heavy-run: waiting for "  # a command that prints this waits for a machine-wide lock; it repeats it
STARTED_LINE = b"heavy-run: started: "  # and has the lock once it prints this
WAIT_STALE = 900  # seconds a waiting line holds the clock; a lock tool killed while it waits stops repeating it
WAIT_STALE_ENV = "COMMIT_CHECKS_ROLL_OUT_WAIT_STALE"  # seconds; a test seam
POLL = 1.0  # seconds between looks at a running command's output
GATE_TIMEOUT = 600  # seconds for a package's gate
GATE_TIMEOUT_ENV = "COMMIT_CHECKS_ROLL_OUT_GATE_TIMEOUT"  # seconds; a test seam
INDEX_WAIT = 1200  # seconds for another git command to let go of the index: `git commit -- FILES` holds it while its hook runs
INDEX_WAIT_ENV = "COMMIT_CHECKS_ROLL_OUT_INDEX_WAIT"  # seconds; a test seam
INDEX_WAIT_STOPPED = 30  # the same after a signal: the run record lets the next run undo what is left
PUSH_TIMEOUT = 300  # seconds for `git push` and for `gh pr create`
PUSH_TIMEOUT_ENV = "COMMIT_CHECKS_ROLL_OUT_PUSH_TIMEOUT"  # seconds; a test seam
WATCHER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "verifywatch.py")
STOP_GRACE = 10  # seconds between TERM and KILL for a verification's process group
BUMP_HINT = "bump the version"
VERIFY_SCRIPT = "scripts/verify_commit.sh"
CHEAP_PINS = ("commit-checks",)  # check tools: `commit-checks verify` runs every check a move of them can affect
QUICK_TIMEOUT = 600  # seconds for `commit-checks verify` and for each command of a `checks` entry, waits not counted
COLLAB_LINE = "Collaborative: use branches and pull requests."
PR_BRANCH = "ci/shared-pins"
RECORD = "commit-checks-roll-out.json"  # in the repository's git folder while roll-out edits there
RECORD_FORMAT = 1  # the node_modules and reinstall fields are optional, so a record without them still reads
ASIDE = "commit-checks-node_modules"  # in the git folder while an install runs: the consumer's old node_modules
MODULES_WARNING = "; WARNING: node_modules is in an unknown state; run npm ci"
STOP_SIGNALS = tuple(getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, n))


class Interrupted(KeyboardInterrupt):
    """SIGTERM or SIGHUP arrived. Like Ctrl-C, it unwinds the run so the repository in hand is put back."""

    def __init__(self, signal_name: str):
        super().__init__(signal_name)
        self.signal_name = signal_name


def _signal_name(exc: BaseException) -> str:
    return getattr(exc, "signal_name", "SIGINT")


def _install_handlers() -> dict:
    def handler(signum, _frame):
        raise Interrupted(signal.Signals(signum).name)

    old = {}
    for sig in STOP_SIGNALS:
        if sig != signal.SIGINT:  # Python already turns SIGINT into KeyboardInterrupt
            old[sig] = signal.signal(sig, handler)
    return old


@contextlib.contextmanager
def _signals_ignored():
    """A second Ctrl-C must not cut a restore, or the stop of a process group, short."""
    old = {}
    try:
        for sig in STOP_SIGNALS:
            old[sig] = signal.signal(sig, signal.SIG_IGN)
        yield
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


class Result:
    def __init__(self, name: str, status: str, detail: str = "", notes: Optional[List[str]] = None):
        self.name = name
        self.status = status
        self.detail = detail
        self.notes = notes or []


def run_gate(consumers: Consumers, package: str, tag: str, report: dict, run: "Run") -> Dict[str, Dict[str, str]]:
    """Run the package's gate once. `{pins}` becomes a temporary file holding the pin report for exactly the
    consumers roll-out is about to act on. Its stdout is the answer; its stderr goes to `gate-<package>.log`, or to a
    temporary file in a dry run. Any failure raises CheckError; the caller then holds every consumer."""
    temporary: List[str] = []
    try:
        handle, pins_file = tempfile.mkstemp(prefix="commit-checks-pins-", suffix=".json")
        temporary.append(pins_file)
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        argv = [a.replace("{tag}", tag).replace("{pins}", pins_file) for a in consumers.gates[package]]
        if run.log_dir:
            log = run.log_path("gate-" + package)
            os.makedirs(run.log_dir, exist_ok=True)
            open(log, "wb").close()  # a log folder reused from an earlier run starts empty
        else:
            handle, log = tempfile.mkstemp(prefix="commit-checks-gate-", suffix=".log")
            os.close(handle)
            temporary.append(log)
        with tempfile.TemporaryFile() as answer:
            code, errors, late, waited = _watched(argv, consumers.base, log, run.gate_timeout, run.wait_stale, None, stdout=answer)
            answer.seek(0)
            stdout = answer.read()
    except (OSError, subprocess.SubprocessError) as exc:
        raise CheckError("gate failed to run: %s" % exc)
    finally:
        for path in temporary:
            try:
                os.unlink(path)
            except OSError:
                pass
    if late:
        raise CheckError("gate %s and was stopped" % _past_limit_text(run.gate_timeout, waited))
    if code != 0:
        said = [line.strip() for line in errors.splitlines() if line.strip()]
        raise CheckError("gate exited with %d%s" % (code, ": " + said[-1] if said else ""))
    try:
        data = json.loads(stdout.decode("utf-8"))
    except ValueError:
        raise CheckError("gate printed output that is not JSON")
    if not isinstance(data, dict):
        raise CheckError("gate output is not an object")
    return data


def _git(root: str, *args: str, ok=(0,)):
    return gitutil.run(list(args), root, ok=ok)


def default_branch(root: str) -> Optional[str]:
    proc = _git(root, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD", ok=(0, 1))
    if proc.returncode == 0:
        name = proc.stdout.decode().strip()
        return name.split("/", 1)[1] if "/" in name else None
    for branch in ("main", "master"):
        if _git(root, "show-ref", "--verify", "-q", "refs/heads/" + branch, ok=(0, 1)).returncode == 0:
            return branch
    return None


def current_branch(root: str) -> str:
    return _git(root, "symbolic-ref", "-q", "--short", "HEAD", ok=(0, 1)).stdout.decode().strip()


def _tail(text: str, lines: int = 15) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def _is_collaborative(root: str) -> bool:
    agents = os.path.join(root, "AGENTS.md")
    if not os.path.isfile(agents):
        return False
    with open(agents, encoding="utf-8", errors="replace") as fh:
        return COLLAB_LINE in fh.read()


def _sync_problem(root: str, branch: str) -> Optional[str]:
    """After a fetch: why the default branch must not be pushed from (ahead, behind or diverged), else None."""
    _git(root, "fetch", "-q", "origin")
    remote = "refs/remotes/origin/" + branch
    if _git(root, "show-ref", "--verify", "-q", remote, ok=(0, 1)).returncode != 0:
        return "origin has no %s branch" % branch
    counts = _git(root, "rev-list", "--left-right", "--count", "%s...%s" % (branch, remote)).stdout.decode().split()
    ahead, behind = int(counts[0]), int(counts[1])
    if ahead and behind:
        return "%s has diverged from origin" % branch
    if ahead:
        return "%s is ahead of origin: it has unpushed commits that are not ours" % branch
    if behind:
        return "%s is behind origin; pull first" % branch
    return None


Planned = Tuple[PinType, Target, Pin]


class Run:
    """Settings shared by every repository in one run."""

    def __init__(self, apply: bool, push: bool, log_dir: str):
        self.apply = apply
        self.push = push
        self.log_dir = log_dir
        self.verify_timeout = _seconds(VERIFY_TIMEOUT_ENV, VERIFY_TIMEOUT)
        self.wait_stale = _seconds(WAIT_STALE_ENV, WAIT_STALE)
        self.gate_timeout = _seconds(GATE_TIMEOUT_ENV, GATE_TIMEOUT)
        self.push_timeout = _seconds(PUSH_TIMEOUT_ENV, PUSH_TIMEOUT)
        self.index_wait = _seconds(INDEX_WAIT_ENV, INDEX_WAIT)
        self.out = sys.stdout
        self.started: Dict[str, float] = {}  # repository name -> monotonic start, for repositories roll-out edited
        self.waited: Dict[str, float] = {}  # repository name -> seconds its commands waited for the lock

    def log_path(self, name: str) -> str:
        return os.path.join(self.log_dir, _log_name(name))

    def add_waited(self, name: str, seconds: float) -> None:
        self.waited[name] = self.waited.get(name, 0.0) + seconds

    def begin(self, name: str, has_script: bool) -> None:
        """Print the START line: roll-out is about to edit this repository, the slow part."""
        if not self.apply:
            return
        self.started[name] = time.monotonic()
        text = "at " + time.strftime("%H:%M")
        if has_script:
            text += "; log: " + _log_name(name)
        _emit(self.out, "%-14s %s: %s\n" % ("START", name, text))


def _emit(out, text: str) -> None:
    out.write(text)
    out.flush()  # a pipe buffers in blocks, and a run that takes hours must be followable


def _log_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name) + ".log"


def _minutes_text(seconds: float) -> str:
    whole = int(seconds / 60.0 + 0.5)
    return "(%d min)" % whole if whole else "(<1 min)"


def _span_text(seconds: float) -> str:
    whole = int(seconds / 60.0 + 0.5)
    hours, minutes = divmod(whole, 60)
    if not whole:
        return "<1 min"
    if not hours:
        return "%d min" % minutes
    return "%d h %d min" % (hours, minutes) if minutes else "%d h" % hours


def _took_text(seconds: float, waited: float) -> str:
    if not waited > 0:
        return _minutes_text(seconds)
    return "(%s, %s of it waiting for the lock)" % (_span_text(seconds), _span_text(waited))


def _seconds(env: str, default: float) -> float:
    raw = os.environ.get(env)
    if raw is None:
        return float(default)
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    if not value > 0:
        raise CheckError("%s must be a number of seconds above zero" % env)
    return value


def _limit_text(seconds: float) -> str:
    whole = int(seconds)
    if whole == seconds and whole % 3600 == 0:
        return "%d h" % (whole // 3600)
    if whole == seconds and whole % 60 == 0:
        return "%d min" % (whole // 60)
    return "%g s" % seconds


def _past_limit_text(limit: float, waited: float) -> str:
    text = "ran past its %s limit" % _limit_text(limit)
    if waited > 0:
        text += " (not counting %s waiting for the lock)" % _span_text(waited)
    return text


def _index_locked(root: str) -> bool:
    path = _git(root, "rev-parse", "--git-path", "index.lock").stdout.decode().strip()
    return os.path.lexists(os.path.join(root, path))


def _index_free(name: str, root: str, run: Run, limit: Optional[float] = None) -> bool:
    """Wait until no other git command holds the repository's index. False when one still does after the limit."""
    if not _index_locked(root):
        return True
    limit = run.index_wait if limit is None else min(limit, run.index_wait)
    _emit(run.out, "%-14s %s: another git command holds the index; waiting up to %s\n" % ("WAITING", name, _limit_text(limit)))
    began = time.monotonic()
    try:
        while time.monotonic() - began < limit:
            time.sleep(min(POLL, limit / 10))
            if not _index_locked(root):
                return True
        return False
    finally:
        run.add_waited(name, time.monotonic() - began)


def _index_text(run: Run) -> str:
    return "another git command has held the index for %s" % _limit_text(run.index_wait)


def undeclared(root: str, others: List[PinType]) -> List[str]:
    """Packages the repository pins that its list entry does not name."""
    return [not_listed_text(p.name) for p in others if p.detect(root)]


def _with_held(result: Result, held_pins: List[Planned], held: Dict[str, str]) -> Result:
    """A consumer with held pins needs attention for them whatever happened to its other pins: a result that counts as
    fine (moved, would move, waits) becomes `held`; any other keeps its status. Both name the held pins."""
    if not held_pins:
        return result
    why = ", ".join("%s (%s)" % (t.name, held[t.name]) for t, _g, _p in held_pins)
    status = "held" if result.status in OK else result.status
    return Result(result.name, status, "%s; held: %s" % (result.detail, why), result.notes)


def process(entry: dict, pins: List[Tuple[PinType, Target]], run: Run, held: Optional[Dict[str, str]],
            others: Optional[List[PinType]] = None) -> Result:
    """`held` maps a package name to the reason this consumer's move of it is held; its other pins still move."""
    held = held or {}
    name, root = entry["name"], entry["path"]
    notes: List[str] = []
    held_pins: List[Planned] = []
    if not os.path.isdir(root):
        return Result(name, "blocked", "folder not found")
    try:
        if os.path.realpath(gitutil.toplevel(root)) != os.path.realpath(root):
            return Result(name, "blocked", "not the root of a git repository")
        start = _git(root, "rev-parse", "-q", "--verify", "HEAD", ok=(0, 1)).stdout.decode().strip()  # what the pins are read at
        problems = [not_found_text(p.name) for p, _t in pins if not p.detect(root, entry)] + undeclared(root, others or [])
        if problems:
            return Result(name, "blocked", "; ".join(problems))
        planned: List[Planned] = [(ptype, target, ptype.inspect(root, target, entry)) for ptype, target in pins]
        notes.extend(n for _t, _g, pin in planned for n in pin.notes)
        for ptype, _t in pins:  # the reader's problems, under every status; a note that already says one is not repeated
            for text in ptype.read(root, entry).problems:
                if not any(n.startswith(text) for n in notes):
                    notes.append(pinreport.problem_note(text))
        for _t, _g, pin in planned:
            if pin.status not in ("blocked", "current", "local", "manual", "range", "update"):
                raise CheckError("pin type returned an unknown status")
        for _t, _g, pin in planned:
            if pin.status == "update" and pin.linked(root):  # a replace would turn the link into a plain file
                pin.status = "blocked"
                pin.detail = "%s is a symlink; not edited" % ", ".join(pin.linked(root))
        updates = [x for x in planned if x[2].status in ("update", "blocked")]
        if not updates:
            if any(x[2].status == "manual" for x in planned):
                return Result(name, "manual", "not an exact pin, not edited", notes)
            if any(x[2].status == "local" for x in planned):
                return Result(name, "local", "local-path reference, not edited", notes)
            if any(x[2].status == "range" for x in planned):
                return Result(name, "range", "version range in a library, nothing to move", notes)
            current = ", ".join("%s %s" % (t.name, pin.current) for t, _g, pin in planned)
            behind = _unpushed(root, planned, run)
            if behind:
                return Result(name, "unpushed", "%s; the commit of %s is not on origin: look at the unpushed commits and push them" % (current, behind), notes)
            return Result(name, "current", current, notes)
        held_pins = [x for x in updates if x[0].name in held]
        updates = [x for x in updates if x[0].name not in held]
        if not updates:
            return Result(name, "held", "; ".join(sorted({held[t.name] for t, _g, _p in held_pins})), notes)
        if run.apply and _index_locked(root):  # a commit in progress: its files count as changes until it lands
            if not _index_free(name, root, run):
                return _with_held(Result(name, "skipped", _index_text(run) + "; nothing changed", notes), held_pins, held)
            return process(entry, pins, run, held, others)  # the pins may read otherwise now
        if _git(root, "status", "--porcelain").stdout.strip():
            return _with_held(Result(name, "skipped", "has uncommitted changes", notes), held_pins, held)
        branch, default = current_branch(root), default_branch(root)
        if default is None:
            return _with_held(Result(name, "skipped", "cannot tell the default branch", notes), held_pins, held)
        if branch != default:
            return _with_held(Result(name, "skipped", "on %s, not the default branch %s" % (branch or "a detached HEAD", default), notes),
                              held_pins, held)
        collab = _is_collaborative(root)
        if collab and _git(root, "show-ref", "--verify", "-q", "refs/heads/" + PR_BRANCH, ok=(0, 1)).returncode == 0:
            return _with_held(Result(name, "skipped", "branch %s already exists" % PR_BRANCH, notes), held_pins, held)
        stuck = [pin.detail for _t, _g, pin in updates if pin.status == "blocked"]
        if stuck:
            return _with_held(Result(name, "blocked", "; ".join(stuck), notes), held_pins, held)
        if run.push:
            problem = _sync_problem(root, default)
            if problem:
                return _with_held(Result(name, "skipped", problem, notes), held_pins, held)
        paths: List[str] = []
        for _t, _g, pin in updates:
            for rel in sorted(pin.files):
                if rel in paths:
                    raise CheckError("two pins edit %s" % rel)
                paths.append(rel)
        for rel in paths:
            if _git(root, "ls-files", "--error-unmatch", "--", rel, ok=(0, 1)).returncode != 0:
                raise CheckError("%s is not tracked" % rel)
        verb = "; ".join("%s %s -> %s" % (t.name, pin.current, g.tag) for t, g, pin in updates)
        if not run.apply:
            where = ", opens a pull request" if collab else ""
            return _with_held(Result(name, "would update", "%s (%s%s)" % (verb, ", ".join(paths), where), notes), held_pins, held)
        return _with_held(_apply(entry, root, updates, run, default, collab, verb, notes, start), held_pins, held)
    except (CheckError, OSError, subprocess.SubprocessError) as exc:
        return _with_held(Result(name, "blocked", str(exc), notes), held_pins, held)


def _unpushed(root: str, planned: List[Planned], run: Run) -> str:
    """The packages whose pin commit sits on the local default branch and not on origin's, as after a refused push."""
    default = default_branch(root)
    if default is None or not _branch_exists(root, default):
        return ""

    def found() -> str:
        if _git(root, "show-ref", "--verify", "-q", "refs/remotes/origin/" + default, ok=(0, 1)).returncode != 0:
            return ""
        log = _git(root, "log", "--format=%s", "refs/remotes/origin/%s..refs/heads/%s" % (default, default)).stdout.decode("utf-8", "replace")
        subjects = set(log.splitlines())
        return ", ".join(t.name for t, g, _p in planned if t.subject(g.tag) in subjects)

    names = found()
    if names and run.push:  # it may have been pushed from elsewhere
        _git(root, "fetch", "-q", "origin")
        names = found()
    return names


def _restore_modules(root: str, aside: Optional[str], had: bool) -> Optional[str]:
    """Put the consumer's old node_modules back after an install. None when it is back (or was never touched), else why
    not. `aside` is where the old folder was moved; without it nothing was installed. Call with signals ignored."""
    if not aside:
        return None
    modules = os.path.join(root, "node_modules")
    try:
        if os.path.lexists(aside):
            if os.path.lexists(modules):
                shutil.rmtree(modules) if os.path.isdir(modules) and not os.path.islink(modules) else os.unlink(modules)
            os.rename(aside, modules)
        elif not had and os.path.lexists(modules):  # there was none before, so whatever is there came from the install
            shutil.rmtree(modules) if os.path.isdir(modules) and not os.path.islink(modules) else os.unlink(modules)
    except OSError as exc:
        return "cannot put node_modules back (%s)" % (exc.strerror or exc)
    return None


def _reinstall(name: str, root: str, package: str, rel: str, run: "Run") -> Optional[str]:
    """Install again what the restored `rel` names. None when it worked, else why not and what to run."""
    todo: List[List[str]] = []
    try:
        todo = PIN_TYPES[package].reinstall_commands(root, rel)
        for argv in todo:
            code, _output = _logged(name, root, argv, run)
            if code != 0:
                raise CheckError("`%s` failed (exit %d); log: %s" % (" ".join(argv), code, run.log_path(name)))
    except (CheckError, OSError, subprocess.SubprocessError) as exc:
        how = "; then ".join(shlex.join(argv) for argv in todo)
        return ("cannot install the old %s again (%s); WARNING: the venv may hold the new release; %s"
                % (package, exc, "run " + how if how else "reinstall the release %s names" % rel))
    return None


def _ours(root: str, data: dict, tip: str) -> bool:
    """Whether every commit from the run's start to `tip` is the run's own and on no remote."""
    start, subjects = data["start"], set(data["subjects"])
    ignored = "refs/remotes/origin/" + PR_BRANCH if data["collab"] else None  # a pushed pull-request branch is only noted
    if _git(root, "merge-base", "--is-ancestor", start, tip, ok=(0, 1)).returncode != 0:
        return False
    for line in _git(root, "rev-list", "--parents", "%s..%s" % (start, tip)).stdout.decode().splitlines():
        fields = line.split()
        if len(fields) != 2:
            return False  # a merge, or a root commit
        if _git(root, "log", "-1", "--format=%s", fields[0]).stdout.decode().strip() not in subjects:
            return False
        remote = _git(root, "for-each-ref", "--contains", fields[0], "--format=%(refname)", "refs/remotes").stdout.decode().split()
        if [r for r in remote if r != ignored]:
            return False
    return True


def _outside(root: str, old: str, new: str, files: List[str]) -> List[str]:
    """What changed from one commit to the other, except `files`."""
    changed = gitutil.split_z(_git(root, "diff", "--name-only", "--no-renames", "-z", old, new).stdout)
    return [rel for rel in changed if rel not in files]


def _branch_exists(root: str, branch: str) -> bool:
    return _git(root, "show-ref", "--verify", "-q", "refs/heads/" + branch, ok=(0, 1)).returncode == 0


def _states(root: str, files: List[str], revision: Optional[str] = None) -> Dict[str, str]:
    """Mode and blob of each file, as it is on disk now or in `revision`; "" for one that is not there."""
    out = {}
    for rel in files:
        path = os.path.join(root, rel)
        if revision is not None:
            fields = _git(root, "ls-tree", revision, "--", rel).stdout.decode("utf-8", "replace").split()
            out[rel] = "%s %s" % (fields[0], fields[2]) if fields else ""
        elif os.path.islink(path) or not os.path.isfile(path):
            out[rel] = "link" if os.path.islink(path) else ""
        else:
            blob = _git(root, "hash-object", "--", rel).stdout.decode().strip()
            out[rel] = "%s %s" % ("100755" if os.stat(path).st_mode & 0o100 else "100644", blob)
    return out


def _changed(root: str, wrote: Dict[str, str]) -> List[str]:
    """The files that are not on disk as the run wrote them."""
    now = _states(root, sorted(wrote))
    return [rel for rel in sorted(wrote) if now[rel] != wrote[rel]]


def _edited(root: str, wrote: Dict[str, str]) -> List[str]:
    """The files that hold someone else's edit: neither as the run wrote them nor as HEAD has them."""
    changed = _changed(root, wrote)
    now, head = _states(root, changed), _states(root, changed, "HEAD")
    return [rel for rel in changed if now[rel] != head[rel]]


def _undo(name: str, root: str, data: dict, run: Run, aside: Optional[str], had: bool, reinstall: Optional[List[List[str]]],
          record: Optional["RunRecord"] = None, stop: Optional[BaseException] = None) -> Tuple[bool, Optional[str]]:
    """Undo the run's work once no other git command holds the index. Returns (whether it was undone, what is left to
    look at or None), and removes the record when nothing is. It never raises an error of its own, so the signal in
    `stop`, or the failure the caller holds, is what the run reports. A signal that arrives during the wait shortens
    the wait and is raised after the undo."""
    try:
        free = _index_free(name, root, run, INDEX_WAIT_STOPPED if stop else None)
    except KeyboardInterrupt as exc:
        if stop is None:
            done, left = _undo(name, root, data, run, aside, had, reinstall, record, exc)
            _stopped(exc, _undone_text(done, left, "edits undone"))
            raise
        free = False
    except (CheckError, OSError, subprocess.SubprocessError) as exc:
        return False, "%s; the next --apply undoes them" % exc
    if not free:
        return False, "another git command holds the index; the next --apply undoes them"
    try:
        left = _rollback(name, root, data, run, aside, had, reinstall)
    except (CheckError, OSError, subprocess.SubprocessError) as exc:
        return False, "%s; the next --apply undoes them" % exc
    if record is not None and not left:
        record.remove()
    return True, left


def _undone_text(done: bool, left: Optional[str], undone: str) -> str:
    if not done:
        return "the run's edits are still there: %s" % left
    return undone + (", but " + left if left else "")


def _rollback(name: str, root: str, data: dict, run: "Run", aside: Optional[str] = None, had: bool = True,
              reinstall: Optional[List[List[str]]] = None) -> Optional[str]:
    """Undo everything the run did here, and nothing else. The repository was clean when the run began, but another
    session may have committed, staged or edited since: a branch moves back only over the run's own commits, and only
    the files the run edits are restored, except one that also holds someone else's edit. `data` is the run record;
    `data["kept"]` names the files left alone. Returns what could not be undone, with what to do about it, or None.
    `reinstall` holds [package, file] pairs."""
    start, default, collab = data["start"], data["default"], data["collab"]
    files = data.get("touched", data["files"])
    with _signals_ignored():
        problems = []
        ours = current_branch(root) in ((default, PR_BRANCH) if collab else (default,)) and _ours(root, data, "HEAD")
        if ours and _git(root, "rev-parse", "HEAD").stdout.decode().strip() != start:
            swept = _outside(root, start, "HEAD", files)  # files a commit hook added: they stay on disk, uncommitted
            _git(root, "reset", "-q", "--soft", start)
            if swept:
                _git(root, "reset", "-q", "HEAD", "--", *swept)
        kept = _edited(root, {f: s for f, s in data.get("wrote", {}).items() if f in files})
        if kept:
            _git(root, "reset", "-q", "HEAD", "--", *kept)
        mine = [f for f in files if f not in kept]
        if mine:
            _git(root, "checkout", "-q", "HEAD", "--", *mine)
        data["kept"] = kept
        if not ours and _git(root, "diff", "--quiet", start, "HEAD", "--", *data["files"], ok=(0, 1)).returncode != 0:
            problems.append("another session's commits are kept and the new pin is among them; check %s by hand" % ", ".join(data["files"]))
        if collab and ours:
            if current_branch(root) != default:
                _git(root, "checkout", "-q", default)
            if _branch_exists(root, PR_BRANCH) and _ours(root, data, PR_BRANCH):
                _git(root, "branch", "-q", "-D", PR_BRANCH)
        if collab and _branch_exists(root, PR_BRANCH):
            problems.append("%s holds commits this run did not make; check it by hand" % PR_BRANCH)
        stuck = _restore_modules(root, aside, had)
        if stuck:
            problems.append(stuck + MODULES_WARNING)
        for package, rel in reinstall or []:  # after the restore: the file names the old release again
            if rel not in files:
                continue  # the run stopped before it edited this pin, so nothing of the new release was installed
            why = _reinstall(name, root, package, rel, run)
            if why:
                problems.append(why)
        return "; ".join(problems) or None


def _aside_path(root: str) -> str:
    return os.path.join(os.path.dirname(_record_path(root)), ASIDE)


def _record_path(root: str) -> str:
    git_dir = _git(root, "rev-parse", "--git-dir").stdout.decode().strip()
    return os.path.join(os.path.normpath(os.path.join(root, git_dir)), RECORD)


def _shown_path(path: str, root: str) -> str:
    rel = os.path.relpath(path, root)
    return path if rel.startswith("..") else rel


class RunRecord:
    """What a later run needs to undo this run's edits if it dies: written before the first edit, in the git folder,
    and held under an exclusive lock for as long as this process lives. The lock goes with the process, also on
    SIGKILL, so a later run can tell a live run from a dead one without trusting a pid that may be reused."""

    def __init__(self, path: str, fd: int):
        self.path, self.fd = path, fd

    @classmethod
    def create(cls, root: str, data: dict) -> "RunRecord":
        path = _record_path(root)
        if os.path.exists(path):
            raise CheckError("a run record is already at %s" % _shown_path(path, root))
        tmp = "%s.%d.tmp" % (path, os.getpid())
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.write(fd, (json.dumps(data, indent=2) + "\n").encode("utf-8"))
            os.fsync(fd)
            os.replace(tmp, path)  # complete, and already locked, the moment it has its name
        except BaseException:
            os.close(fd)
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return cls(path, fd)

    def update(self, data: dict) -> None:
        """Write new content into the same file, because a new file would not carry the lock. One cut short by a crash
        cannot be read, and the next run then asks for a look."""
        text = (json.dumps(data, indent=2) + "\n").encode("utf-8")
        os.lseek(self.fd, 0, os.SEEK_SET)
        os.ftruncate(self.fd, 0)
        os.write(self.fd, text)
        os.fsync(self.fd)

    def remove(self) -> None:
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1


def _restorable(root: str, data: dict) -> bool:
    """True only when the repository is in a shape roll-out alone could have left."""
    start, default, collab = data["start"], data["default"], data["collab"]
    files = set(data["files"])
    if not (isinstance(start, str) and isinstance(default, str) and isinstance(collab, bool)):
        return False
    if _git(root, "cat-file", "-e", start + "^{commit}", ok=(0, 1, 128)).returncode != 0:
        return False
    if current_branch(root) not in ((default, PR_BRANCH) if collab else (default,)):
        return False
    if not _ours(root, data, "HEAD"):
        # Another session's commit on top is fine while no commit since the start holds the pins: the undo keeps it.
        if collab or _git(root, "merge-base", "--is-ancestor", start, "HEAD", ok=(0, 1)).returncode != 0:
            return False
        if _git(root, "diff", "--quiet", start, "HEAD", "--", *files, ok=(0, 1)).returncode != 0:
            return False
    if not set(data.get("touched", [])) <= files or _edited(root, data.get("wrote", {})):
        return False
    if collab and _branch_exists(root, PR_BRANCH) and not _ours(root, data, PR_BRANCH):
        return False
    status = _git(root, "status", "--porcelain=v1", "-z").stdout
    for entry in gitutil.split_z(status):
        # roll-out only modifies files it names, and a change on top of what it staged is someone else's
        if set(entry[:2]) - set("M ") or entry[:2] == "MM" or entry[3:] not in files:
            return False
    return True


def settle_record(entry: Dict[str, str], run: Run) -> Optional[Result]:
    """A run record left in this repository comes before anything else. Returns the repository's result when it ends
    here (another run is working, a dry run found a dead run's edits, or the record cannot be trusted), and None when
    there is none or `--apply` has just undone the dead run, so the repository goes on as usual."""
    name, root = entry["name"], entry["path"]
    if not os.path.isdir(root):
        return None
    try:
        if os.path.realpath(gitutil.toplevel(root)) != os.path.realpath(root):
            return None
        path = _record_path(root)
    except (CheckError, OSError, subprocess.SubprocessError):
        return None  # not a repository: the usual checks say so
    if not os.path.exists(path):
        return None
    hand = "check it by hand, then delete %s" % _shown_path(path, root)
    changed = Result(name, "blocked", "an earlier run stopped here and the repository changed since; " + hand)
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as exc:
        return Result(name, "blocked", "cannot read the run record (%s); %s" % (exc.strerror, hand))
    try:
        locked = False
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if run.apply else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except OSError:
            locked = True
        try:
            with os.fdopen(os.dup(fd), encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or data.get("format") != RECORD_FORMAT:
                raise ValueError("format")
            pid, began = data["pid"], data["started"]
            if not (isinstance(pid, int) and isinstance(began, (int, float))):
                raise ValueError("fields")
            data["files"], data["subjects"], data["start"], data["default"], data["collab"]
        except (ValueError, KeyError, OSError):
            if locked:
                return Result(name, "blocked", "another roll-out is working here")
            return Result(name, "blocked", "the run record left here cannot be read; " + hand)
        if locked:
            return Result(name, "blocked", "another roll-out (pid %d) is working here" % pid)
        try:
            fine = _restorable(root, data)
        except (CheckError, OSError, subprocess.SubprocessError, TypeError, AttributeError):
            fine = False
        if not fine:
            return changed
        short = (data["start"] if _ours(root, data, "HEAD") else _git(root, "rev-parse", "HEAD").stdout.decode().strip())[:7]
        if not run.apply:
            return Result(name, "interrupted", "an earlier run (pid %d, started %s) stopped here and left its edits; "
                          "--apply undoes them first (back to %s)" % (pid, time.strftime("%H:%M", time.localtime(began)), short))
        aside, had = data.get("aside"), data.get("had_modules", True)
        reinstall = data.get("reinstall", [])
        if (not (aside is None or isinstance(aside, str)) or not isinstance(had, bool) or not isinstance(reinstall, list)
                or not all(isinstance(r, list) and len(r) == 2 and r[0] in PIN_TYPES and isinstance(r[1], str) for r in reinstall)):
            return Result(name, "blocked", "the run record left here cannot be read; " + hand)
        done, left = _undo(name, root, data, run, aside, had, reinstall)
        if not done or left:
            return Result(name, "blocked", _undone_text(done, left, "undid an earlier run's edits"))
        notes = []
        if data["collab"] and _git(root, "show-ref", "--verify", "-q", "refs/remotes/origin/" + PR_BRANCH, ok=(0, 1)).returncode == 0:
            notes.append("origin/%s exists; roll-out never deletes a remote branch" % PR_BRANCH)
        if _git(root, "status", "--porcelain").stdout.strip():
            return Result(name, "blocked", "undid an earlier run's edits, but the repository is still not clean; " + hand)
        os.unlink(path)
        _emit(run.out, "%-14s %s: undid an earlier run's edits; back at %s\n" % ("RESTORED", name, short)
              + "".join("    %s\n" % n for n in notes))
        return None
    finally:
        os.close(fd)


class VerifyTimeout(Exception):
    """The verification ran past its limit and its whole process group was stopped."""

    def __init__(self, limit: float, waited: float, output: str, log: str, step: Optional[str] = None):
        super().__init__("verification timed out")
        self.limit, self.waited, self.output, self.log, self.step = limit, waited, output, log, step


def _timeout_line(late: VerifyTimeout, what: Optional[str]) -> str:
    """The CHECKS FAIL text for a verification past its limit: it names the step that ran past it."""
    return "%s %s and was stopped; files restored; log: %s" % (
        late.step or what or VERIFY_SCRIPT, _past_limit_text(late.limit, late.waited), late.log)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True  # exists, but not ours to signal: treat as alive
    return True


def _stop_group(proc: "subprocess.Popen", command: str) -> None:
    """Stop the command and everything it started: TERM the group, wait up to STOP_GRACE seconds, then KILL it.
    `subprocess.run` would kill only the direct child, and a test run it started would go on holding the machine-wide lock."""
    with _signals_ignored():
        _stop_group_now(proc, command)


def _stop_group_now(proc: "subprocess.Popen", command: str) -> None:
    pgid = proc.pid  # start_new_session made it the leader of its own group
    if _group_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.monotonic() + STOP_GRACE
        while time.monotonic() < deadline:
            proc.poll()  # reaps the leader, so a group of zombies is seen as gone
            if not _group_alive(pgid):
                break
            time.sleep(0.05)
        else:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except OSError:
                pass
    try:
        proc.wait(timeout=STOP_GRACE)
    except subprocess.TimeoutExpired:
        raise CheckError("could not stop %s" % command)


def _await(proc: "subprocess.Popen", log: str, offset: int, limit: float, stale: float) -> Tuple[Optional[int], float]:
    """Wait for `proc`, whose output goes to `log` from `offset` on. Returns (exit code, or None once the counted time
    passes `limit`; seconds not counted). Time is not counted while the last WAIT_LINE is under `stale` seconds old and
    no STARTED_LINE has followed it. Anything else, silence included, counts."""
    counted = waited = 0.0
    waiting_at: Optional[float] = None
    partial = b""
    last = time.monotonic()
    with open(log, "rb") as rd:
        rd.seek(offset)
        while True:
            try:
                return proc.wait(timeout=max(min(POLL, limit - counted), 0.05)), waited
            except subprocess.TimeoutExpired:
                pass
            now = time.monotonic()
            lines = (partial + rd.read()).split(b"\n")
            partial = lines.pop()[:max(len(WAIT_LINE), len(STARTED_LINE))]  # only how a line starts matters
            for line in lines:
                if line.startswith(WAIT_LINE):
                    waiting_at = now
                elif line.startswith(STARTED_LINE):
                    waiting_at = None
            if waiting_at is not None and now - waiting_at < stale:
                waited += now - last
            else:
                counted += now - last
            last = now
            if counted >= limit:
                return None, waited


def _watched(argv: List[str], root: str, log: str, limit: float, stale: float,
             env: Optional[dict], stdout: Optional[IO[bytes]] = None) -> Tuple[int, str, bool, float]:
    """Run one command in `root` under the watcher, in its own process group, with its output appended to `log`. With
    `stdout`, the command's stdout goes there instead and only its stderr goes to the log. Returns (exit code, the output
    this command wrote to the log, timed out, seconds it waited for the lock). A run past `limit`,
    waits not counted (see _await), is stopped as a whole and counts as -1. The group is always stopped on the way out,
    so a child the command left behind, or an exception, never leaves a test run waiting for the machine-wide lock."""
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "ab") as fh:  # appended: the commands that ran first are in this log already
        fh.write(("$ %s\n" % " ".join(argv)).encode("utf-8"))
        fh.flush()
        start = fh.tell()
        # The watcher leads the new group and stops it if this process dies: a SIGKILL cannot be caught here.
        # close_fds (the default) keeps the pipe's write end in this process alone.
        proc = subprocess.Popen([sys.executable, "-I", WATCHER, str(STOP_GRACE)] + argv, cwd=root, env=env,
                                stdin=subprocess.PIPE, stdout=fh if stdout is None else stdout, stderr=fh,
                                start_new_session=True)
        try:
            ended, waited = _await(proc, log, start, limit, stale)
        finally:
            try:
                # On a timeout, on any exception, and for children a finished command left behind. The error names the
                # command by its first line only: a pull request's body is one of the arguments.
                _stop_group(proc, " ".join(argv).splitlines()[0])
            finally:
                proc.stdin.close()
    timed_out = ended is None
    code = -1 if ended is None else ended
    with open(log, "rb") as rd:
        rd.seek(start)
        output = rd.read().decode("utf-8", "replace")
    if output and not output.endswith("\n"):
        with open(log, "ab") as fh:
            fh.write(b"\n")
    return code, output, timed_out, waited


def _verify(name: str, root: str, run: Run) -> Tuple[int, str, str]:
    """Run the consumer's verify_commit.sh once, in its own process group. Returns (exit code, output, log path).
    A run past its limit raises VerifyTimeout."""
    log = run.log_path(name)
    code, output, timed_out, waited = _watched(["./" + VERIFY_SCRIPT], root, log, run.verify_timeout, run.wait_stale, None)
    run.add_waited(name, waited)
    if timed_out:
        raise VerifyTimeout(run.verify_timeout, waited, output, log)
    return code, output, log


def _test_setting(root: str) -> Optional[str]:
    """The consumer's `test` setting, or None. Pins never change it, so the file as it is on disk is the staged one.
    An unreadable file counts as no setting: `commit-checks verify` fails closed on it."""
    try:
        with open(os.path.join(root, ".commit-checks.json"), encoding="utf-8") as fh:
            value = json.load(fh).get("test")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and value.strip() else None


def _run_test_gate(name: str, root: str, test: str, run: Run) -> Tuple[int, str, str]:
    """Run the consumer's `test` command as `sh -c`, then record the pass with its loader, so the push finds the tree
    recorded and runs nothing. Returns (exit code, output, what ran last); a missing record is exit 1. A run past the
    verify limit raises VerifyTimeout."""
    log = run.log_path(name)
    for what, argv in (("the test command", ["sh", "-c", test]), ("passed record", ["./" + LOADER_FILE, "passed", "record"])):
        code, output, timed_out, waited = _watched(argv, root, log, run.verify_timeout, run.wait_stale, None)
        run.add_waited(name, waited)
        if timed_out:
            raise VerifyTimeout(run.verify_timeout, waited, output, log, what)
        # A docs-only update needs no record: the push lets it through by the same `docs_only` rule.
        if code == 0 and what == "passed record" and "not recorded" in output and "not recorded (docs-only: " not in output:
            return 1, output, what + " (the pass was not recorded)"
        if code != 0:
            return code, output, what
    return 0, output, what


def _logged(name: str, root: str, argv: List[str], run: Run) -> Tuple[int, str]:
    """Run one short command in the consumer, append its output to the log. A command that cannot run or runs past
    QUICK_TIMEOUT, waits not counted, is a failure, never a pass."""
    log = run.log_path(name)
    code, output, timed_out, waited = _watched(argv, root, log, QUICK_TIMEOUT, run.wait_stale, gitutil.clean_env())
    run.add_waited(name, waited)
    if timed_out:
        text = "%s and was stopped\n" % _past_limit_text(QUICK_TIMEOUT, waited)
        with open(log, "ab") as fh:
            fh.write(text.encode("utf-8"))
        output += text
    return code, output


def _install(name: str, root: str, run: Run, updates: List[Planned], notes: List[str], aside: Optional[str] = None) -> Optional[Result]:
    """Before any check, install what the edited pins say (an npm pin: `npm ci` from the new lockfile; a pip pin: the new
    release into the venv), so the gate runs against the pinned release and not whatever the consumer had installed. The
    consumer's node_modules is set aside before npm runs (`aside`), so a failed run can put it back. None when it all
    succeeds."""
    seen: List[List[str]] = []
    for argv in [c for _t, _g, pin in updates for c in pin.install_commands()]:
        if argv in seen:
            continue
        if argv[0] == "npm" and aside and os.path.lexists(os.path.join(root, "node_modules")):
            try:
                os.rename(os.path.join(root, "node_modules"), aside)
            except OSError as exc:
                return Result(name, "checks fail", "could not set node_modules aside (%s); nothing installed; files restored"
                              % (exc.strerror or exc), notes)
        seen.append(argv)
        code, output = _logged(name, root, argv, run)
        if code != 0:
            return Result(name, "checks fail", "`%s` failed (exit %d), so the new pins were not checked; files restored; log: %s"
                          % (" ".join(argv), code, run.log_path(name)), [_tail(output)] + notes)
    return None


def _quick_checks(name: str, root: str, run: Run, commands: List[Tuple[str, List[str]]], notes: List[str],
                  have_loader: bool) -> Optional[Result]:
    """`commit-checks verify` first, then each `checks` command. None when all pass. `waits` means the version
    guard wants a bump, so the consumer takes this release with its next version."""
    log = run.log_path(name)
    if have_loader:
        code, output = _logged(name, root, ["./" + LOADER_FILE, "verify"], run)
        if code != 0:
            if BUMP_HINT in output:
                return Result(name, "waits", "waits for its next version", notes)
            return Result(name, "checks fail", "%s verify failed (exit %d); files restored; log: %s" % (LOADER_FILE, code, log),
                          [_tail(output)] + notes)
    for package, argv in commands:
        code, output = _logged(name, root, argv, run)
        if code != 0:
            return Result(name, "checks fail", "the %s check failed (exit %d); files restored; log: %s" % (package, code, log),
                          [_tail(output)] + notes)
    return None


def _apply(entry: dict, root: str, updates: List[Planned], run: Run, default: str, collab: bool, verb: str,
           notes: List[str], start: str) -> Result:
    name = entry["name"]
    paths = sorted(rel for _t, _g, pin in updates for rel in pin.files)
    data = {"format": RECORD_FORMAT, "start": start, "default": default, "collab": collab, "files": paths,
            "subjects": [t.subject(g.tag) for t, g, _p in updates], "pid": os.getpid(), "started": time.time()}
    aside = None
    reinstall = [[t.name, pin.reinstall] for t, _g, pin in updates if pin.reinstall]
    if reinstall:
        data["reinstall"] = reinstall
    if any(c[0] == "npm" for _t, _g, pin in updates for c in pin.install_commands()):
        aside = _aside_path(root)
        if os.path.lexists(aside):
            return Result(name, "checks fail", "%s is left from an earlier run; check node_modules by hand and delete it; nothing changed"
                          % _shown_path(aside, root), notes)
        data["aside"] = aside
        data["had_modules"] = os.path.lexists(os.path.join(root, "node_modules"))
    # Once more, right before the first edit: another session may have worked here while the pins were read and fetched.
    if not _index_free(name, root, run):
        return Result(name, "skipped", _index_text(run) + "; nothing changed", notes)
    if _tip(root, default) != start or (run.push and _git(root, "rev-parse", "refs/remotes/origin/" + default).stdout.decode().strip() != start):
        return Result(name, "skipped", _moved_text(default), notes)
    if _git(root, "status", "--porcelain").stdout.strip():
        return Result(name, "skipped", "has uncommitted changes", notes)
    record = RunRecord.create(root, data)
    try:
        return _apply_recorded(entry, root, updates, run, default, collab, verb, notes, data, record, aside,
                               bool(data.get("had_modules", True)), reinstall)
    finally:
        record.close()


def _stopped(exc: BaseException, detail: str) -> None:
    if isinstance(exc, KeyboardInterrupt):
        exc.detail = detail  # type: ignore[attr-defined]


def _verification_plan(entry: dict, updates: List[Planned], paths: List[str],
                       test: Optional[str] = None) -> Tuple[bool, List[Tuple[str, List[str]]]]:
    """(run the full script, `checks` commands to run instead). A move of only check tools needs `commit-checks verify`
    alone. Any other pin needs the full script, unless every such pin has a `checks` entry; a changed loader or verify
    script always needs the full script. A consumer with a `test` setting always needs the full run: its push would
    otherwise run the gate inside the push limit."""
    if test:
        return True, []
    checks = entry.get("checks", {})
    others = [t.name for t, _g, _p in updates if t.name not in CHEAP_PINS]
    if LOADER_FILE in paths or VERIFY_SCRIPT in paths or any(n not in checks for n in others):
        return True, []
    return False, [(n, checks[n]) for n in others]


def _tip(root: str, branch: str) -> Optional[str]:
    """The commit checked out, or None when another branch than `branch` is."""
    return _git(root, "rev-parse", "HEAD").stdout.decode().strip() if current_branch(root) == branch else None


def _kept_text(data: dict) -> str:
    kept = data.get("kept")
    return "; %s was edited during the run and is left as it is, with that edit and the new pin in it" % ", ".join(kept) if kept else ""


def _moved_text(branch: str) -> str:
    return "%s moved during the run (another session works here); nothing was pushed and its work is kept; run it again" % branch


def _apply_recorded(entry: dict, root: str, updates: List[Planned], run: Run, default: str, collab: bool, verb: str,
                    notes: List[str], data: dict, record: RunRecord, aside: Optional[str] = None,
                    had: bool = True, reinstall: Optional[List[List[str]]] = None) -> Result:
    name, paths = entry["name"], data["files"]
    failure: Optional[Result] = None
    phase = "edit"
    have_loader = os.path.isfile(os.path.join(root, LOADER_FILE))
    have_script = os.path.isfile(os.path.join(root, VERIFY_SCRIPT))
    test = _test_setting(root)
    full, commands = _verification_plan(entry, updates, paths, test)
    run.begin(name, have_loader or (full and (have_script or bool(test))))
    try:
        if collab:
            _git(root, "checkout", "-q", "-b", PR_BRANCH)
        data["touched"], data["wrote"] = [], {}  # what an undo may restore, and how the run left it
        for _t, _g, pin in updates:
            mine = sorted(pin.files)
            if _states(root, mine) != _states(root, mine, "HEAD"):  # an earlier pin's npm takes seconds
                raise CheckError("%s changed during the run (another session works here)" % ", ".join(mine))
            data["touched"] += mine
            pin.write(root)
            data["wrote"].update(_states(root, mine))
        record.update(data)
        _git(root, "add", "--", *paths)  # the consumer's verification scans what is staged
        phase = "verify"
        os.makedirs(run.log_dir, exist_ok=True)
        open(run.log_path(name), "wb").close()  # a log folder reused from an earlier run starts empty
        if not have_loader:
            notes = notes + ["no %s; only the commit hooks checked this" % LOADER_FILE]
        failure = _install(name, root, run, updates, notes, aside)
        if failure is None:
            failure = _quick_checks(name, root, run, commands, notes, have_loader)
        code = 0
        if failure is None and test and not have_loader:
            failure = Result(name, "checks fail", "test set but no %s, so the pass cannot be recorded; files restored" % LOADER_FILE, notes)
        elif failure is None and full and (have_script or test):
            what = test and "the test command"
            try:
                if test:
                    code, output, what = _run_test_gate(name, root, test, run)
                    log = run.log_path(name)
                else:
                    what = VERIFY_SCRIPT
                    code, output, log = _verify(name, root, run)
            except VerifyTimeout as late:
                failure = Result(name, "checks fail", _timeout_line(late, what), [_tail(late.output)] + notes)
                code = 0
            phase = "commit"
            if failure is None and code != 0:
                status = "needs a version bump" if BUMP_HINT in output else "checks fail"
                failure = Result(name, status, "%s failed (exit %d); files restored; log: %s" % (what, code, log),
                                 [_tail(output)] + notes)
        elif failure is None and full:
            notes = notes + ["no %s; only the commit hooks checked this" % VERIFY_SCRIPT]
        phase = "commit"
        if failure is None and not _index_free(name, root, run):
            failure = Result(name, "blocked", _index_text(run) + "; nothing was committed; files restored", notes)
        if failure is None:
            branch, tip = PR_BRANCH if collab else default, data["start"]
            _git(root, "reset", "-q", "HEAD", "--", *paths)
            # A pin that wraps the verify script commits first: the hooks already run the new release, which refuses the
            # old shape in any commit made before the wrapped script is in.
            for ptype, target, pin in sorted(updates, key=lambda u: VERIFY_SCRIPT not in u[2].files):
                message = ["-m", ptype.subject(target.tag)] + (["-m", pin.body] if pin.body else [])
                if _tip(root, branch) != tip:
                    failure = Result(name, "blocked", _moved_text(branch), notes)
                    break
                edited = _changed(root, {rel: data["wrote"][rel] for rel in pin.files})
                if edited:
                    failure = Result(name, "blocked", "%s changed during the run (another session works here); nothing was pushed; files restored"
                                     % ", ".join(edited), notes)
                    break
                # By name: whatever another session staged during the run stays out of the commit.
                code, output, late, waited = _watched(["git", "commit", "-q"] + message + ["--"] + sorted(pin.files), root, run.log_path(name),
                                                      run.verify_timeout, run.wait_stale, gitutil.clean_env())
                run.add_waited(name, waited)
                if late:
                    failure = Result(name, "checks fail", "the commit hook %s and was stopped; files restored; log: %s"
                                     % (_past_limit_text(run.verify_timeout, waited), run.log_path(name)), [_tail(output)] + notes)
                    break
                if code != 0:
                    status = "needs a version bump" if BUMP_HINT in output else "blocked"
                    detail = "the commit hook refused the pin" if status != "blocked" else "the commit failed"
                    failure = Result(name, status, detail + "; files restored", [_tail(output)] + notes)
                    break
                if not pin.committed(root, "HEAD"):
                    failure = Result(name, "blocked", "the new commit does not contain the new pin; files restored", notes)
                    break
                own = {rel: data["wrote"][rel] for rel in sorted(pin.files)}
                if _states(root, sorted(own), "HEAD") != own:  # `committed` reads only the version in a lockfile
                    failure = Result(name, "blocked", "the new commit holds another change to %s; nothing was pushed; files restored"
                                     % ", ".join(sorted(own)), notes)
                    break
                extra = _outside(root, tip, "HEAD", list(own))
                if extra and _tip(root, branch) and _ours(root, data, "HEAD"):
                    failure = Result(name, "blocked", "the new commit also holds %s, which a commit hook or another session added; nothing was pushed; files restored"
                                     % ", ".join(extra), notes)
                    break
                made = _tip(root, branch)
                if not made or _git(root, "log", "-1", "--format=%P", made).stdout.decode().strip() != tip:
                    failure = Result(name, "blocked", _moved_text(branch), notes)
                    break
                tip = made
        if failure is None:
            if aside and os.path.lexists(aside):  # the new install passed everything; the old one is no longer needed
                try:
                    shutil.rmtree(aside)
                except OSError as exc:
                    notes = notes + ["could not delete %s (%s); delete it by hand" % (_shown_path(aside, root), exc.strerror or exc)]
            if collab:
                _git(root, "checkout", "-q", default)
            if _git(root, "status", "--porcelain").stdout.strip():
                notes = notes + ["the repository is not clean after the run; check it by hand"]
    except BaseException as exc:
        done, left = _undo(name, root, data, run, aside, had, reinstall, record, exc if isinstance(exc, KeyboardInterrupt) else None)
        undone = "edits undone" + _kept_text(data)
        _stopped(exc, _undone_text(done, left, "verification stopped, " + undone if phase == "verify" and not left else undone))
        if isinstance(exc, CheckError) and (not done or left or data.get("kept")):
            raise CheckError("%s; %s" % (exc, _undone_text(done, left, undone))) from exc
        raise
    if failure is not None:
        done, left = _undo(name, root, data, run, aside, had, reinstall, record)
        if not done:
            failure.detail = failure.detail.replace("files restored", "files not restored")
        elif data["kept"]:
            failure.detail = failure.detail.replace("files restored", "other files restored") + _kept_text(data)
        if left:
            failure.detail += "; " + (left if done else _undone_text(done, left, ""))
        if (left or data.get("kept")) and failure.status in OK:  # it needs a look, whatever stopped the move
            failure.status = "blocked"
        if done and _git(root, "status", "--porcelain").stdout.strip():
            failure.detail += "; WARNING: the repository is not clean: it holds changes roll-out did not make"
        return failure
    if not run.push:
        record.remove()
        return Result(name, "updated", verb + (", committed on %s, not pushed" % PR_BRANCH if collab else ", not pushed"), notes)
    try:  # a stop from here on leaves the commits and the record: the next run sees whether the push landed
        result = (_open_pull_request(name, root, tip, updates, default, verb, notes, run) if collab
                  else _push(name, root, tip, default, verb, notes, run))
    except SendStopped as exc:  # the record stays: the next run checks the commits against origin
        return Result(name, "blocked", str(exc), notes)
    except BaseException as exc:
        _stopped(exc, "the commits stay and the push is not confirmed; the next run checks them against origin")
        raise
    record.remove()
    return result


class SendStopped(CheckError):
    """`git push` or `gh pr create` ran past its limit and was stopped. It may have landed, so the run record stays."""


def _send(name: str, root: str, argv: List[str], env: Optional[dict], run: Run, done: str, what: str) -> Tuple[int, str]:
    """Run `git push` or `gh pr create`, with its output appended to the consumer's log. One past its limit raises
    SendStopped. `done` is what had succeeded before it, `what` its short name."""
    log = run.log_path(name)
    code, output, late, waited = _watched(argv, root, log, run.push_timeout, run.wait_stale, env)
    run.add_waited(name, waited)
    if late:
        raise SendStopped("%s, but %s %s and was stopped; the next run checks the commits against origin; log: %s"
                         % (done, what, _past_limit_text(run.push_timeout, waited), log))
    return code, output


def _push(name: str, root: str, tip: str, default: str, verb: str, notes: List[str], run: Run) -> Result:
    # The run's own last commit, not HEAD: another session may have committed on top of it by now.
    code, output = _send(name, root, ["git", "push", "-q", "origin", "%s:refs/heads/%s" % (tip, default)], gitutil.clean_env(),
                         run, "committed", "git push")
    if code != 0:
        return Result(name, "blocked", "committed, but the push failed", [_tail(output)] + notes)
    return Result(name, "updated", verb + ", pushed", notes)


def _open_pull_request(name: str, root: str, tip: str, updates: List[Planned], default: str, verb: str,
                       notes: List[str], run: Run) -> Result:
    code, output = _send(name, root, ["git", "push", "-q", "origin", "%s:refs/heads/%s" % (tip, PR_BRANCH)],
                         gitutil.clean_env(), run, "committed", "git push")
    if code != 0:
        return Result(name, "blocked", "committed on %s, but the push failed" % PR_BRANCH, [_tail(output)] + notes)
    subjects = [t.subject(g.tag) for t, g, _p in updates]
    title = subjects[0] if len(subjects) == 1 else "ci: update the shared pins"
    body = "Moves the shared pins, one commit each:\n\n" + "\n".join("- " + s for s in subjects) + \
           "\n\n`./scripts/verify_commit.sh` passed on the new pins before the commits were made.\n"
    try:
        code, output = _send(name, root, ["gh", "pr", "create", "--base", default, "--head", PR_BRANCH, "--title", title,
                                          "--body", body], None, run, "branch pushed", "gh pr create")
    except (OSError, subprocess.SubprocessError) as exc:
        return Result(name, "blocked", "branch pushed, but gh failed to run: %s" % exc, notes)
    if code != 0:
        return Result(name, "blocked", "branch pushed, but the pull request failed", [_tail(output)] + notes)
    return Result(name, "updated", "%s, pull request opened: %s" % (verb, _tail(output, 1)), notes)


def parse(argv: List[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="commit-checks roll-out", description="Move every consumer of the shared packages to release tags (dry run unless --apply).")
    p.add_argument("--list", required=True, help="private JSON file naming the consumers")
    p.add_argument("--pin", action="append", required=True, metavar="NAME=vX.Y.Z|latest",
                   help="package and release tag to move to, or `latest` for the newest vX.Y.Z tag in its clone; "
                        "repeat for several (%s)" % ", ".join(sorted(PIN_TYPES)))
    p.add_argument("--only", action="append", default=[], metavar="NAME", help="act only on this listed consumer; repeat for several (needed with --apply)")
    p.add_argument("--apply", action="store_true", help="edit, verify and commit (default: report only)")
    p.add_argument("--push", action="store_true", help="push each new commit to the default branch, or open a pull request for a collaborative project (needs --apply)")
    p.add_argument("--log-dir", metavar="DIR", help="where each consumer's verification output goes (default: a new temporary folder)")
    p.add_argument("--approve", action="append", nargs="+", default=[], metavar="NAME", help="move held consumers after a look")
    ns = p.parse_args(argv)  # a usage error exits 2
    ns.approve = [n for group in ns.approve for n in group]
    pins: Dict[str, str] = {}
    for item in ns.pin:
        name, sep, tag = item.partition("=")
        if not sep or name not in PIN_TYPES or not tag:
            p.error("--pin needs NAME=vX.Y.Z or NAME=latest with NAME one of: %s" % ", ".join(sorted(PIN_TYPES)))
        if name in pins:
            p.error("--pin names %s twice" % name)
        pins[name] = tag
    ns.pins = pins
    return ns


def _is_own_clone(entry: Dict[str, str], target: Target) -> bool:
    """A package's own clone is never a consumer of itself."""
    return os.path.realpath(entry["path"]) == os.path.realpath(target.repo)


def main(argv: List[str]) -> int:
    ns = parse(argv)
    old = _install_handlers()
    try:
        return _main(ns)
    except KeyboardInterrupt as exc:  # before the first repository: nothing was edited
        sys.stdout.flush()
        _say_stopped(exc, [])
        return 2
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def _say_stopped(exc: BaseException, not_reached: List[str]) -> None:
    try:
        sys.stdout.write("roll-out stopped by %s; not reached: %s.\n" % (_signal_name(exc), ", ".join(not_reached) or "none"))
        sys.stdout.flush()
    except OSError:
        pass  # a closed terminal: the exit code still says it


def _main(ns: argparse.Namespace) -> int:
    if ns.push and not ns.apply:
        raise CheckError("--push needs --apply")
    consumers = load_list(ns.list)
    names = {e["name"] for e in consumers.entries}
    if ns.apply and not ns.only:
        raise CheckError("--apply needs --only NAME, once for each repository to edit; the list has: " + ", ".join(sorted(names)))
    for n in ns.only:
        if n not in names:
            raise CheckError("--only names a consumer that is not listed: " + n)
    for n in ns.approve:
        if n not in names:
            raise CheckError("--approve names a consumer that is not listed: " + n)
    # Every release is confirmed on its remote before anything is touched.
    pins = [(PIN_TYPES[n], PIN_TYPES[n].resolve_latest() if tag == "latest" else PIN_TYPES[n].resolve_target(tag))
            for n, tag in sorted(ns.pins.items())]
    unlisted = pinreport.find_unlisted(consumers, [p[0] for p in pins])

    plan = []  # (entry, pins to work on, packages the entry does not name)
    unselected = 0
    for entry in consumers.entries:
        if ns.only and entry["name"] not in ns.only:
            unselected += 1
            continue
        mine = [(p, t) for p, t in pins if not _is_own_clone(entry, t)]
        plan.append((entry, [(p, t) for p, t in mine if p.name in entry["packages"]],
                     [p for p, _t in mine if p.name not in entry["packages"]]))

    log_dir = ""
    if ns.apply:
        log_dir = os.path.abspath(ns.log_dir) if ns.log_dir else tempfile.mkdtemp(prefix="commit-checks-roll-out-")
    run = Run(ns.apply, ns.push, log_dir)
    out = run.out
    _emit(out, "roll-out %s (%s)\n" % (", ".join("%s %s" % (t.package, t.tag) for _p, t in pins),
                                       "apply" if ns.apply else "dry run, nothing edited"))
    if log_dir:
        _emit(out, "verification logs: %s\n" % log_dir)

    decisions: Dict[str, Dict[str, Dict[str, str]]] = {}  # package -> consumer -> decision
    gate_errors: Dict[str, str] = {}
    for ptype, target in pins:  # each gated package runs its own gate once, for the consumers that move it
        if ptype.name not in consumers.gates:
            continue
        try:
            moving = [entry for entry, active, _o in plan if any(p.name == ptype.name for p, _t in active)]
            decisions[ptype.name] = run_gate(consumers, ptype.name, target.tag, pinreport.build(consumers, [ptype], moving, unlisted),
                                              run)
        except CheckError as exc:
            gate_errors[ptype.name] = str(exc)

    results: List[Result] = []
    idle = 0

    def finish(r: Result) -> None:
        began = run.started.get(r.name)
        if began is not None:
            r.detail += " " + _took_text(time.monotonic() - began, run.waited.get(r.name, 0.0))
        results.append(r)
        text = "%-14s %s%s\n" % (r.status.upper(), r.name, (": " + r.detail) if r.detail else "")
        for note in r.notes:
            for line in note.splitlines():
                text += "    " + line + "\n"
        _emit(out, text)

    stopped: Optional[BaseException] = None
    not_reached: List[str] = []
    for index, (entry, active, others) in enumerate(plan):
        try:
            ended = settle_record(entry, run)  # a record from an earlier run comes before everything else
            if ended is not None:
                finish(ended)
                continue
            if not active:
                problems = undeclared(entry["path"], others) if os.path.isdir(entry["path"]) else []
                if problems:
                    finish(Result(entry["name"], "blocked", "; ".join(problems)))
                else:
                    idle += 1
                continue
            held: Dict[str, str] = {}
            for ptype, _t in active:
                if ptype.name not in consumers.gates or entry["name"] in ns.approve:
                    continue
                if ptype.name in gate_errors:
                    held[ptype.name] = gate_errors[ptype.name]
                    continue
                d = decisions[ptype.name].get(entry["name"])
                if not isinstance(d, dict) or d.get("decision") not in ("go", "hold"):
                    held[ptype.name] = "the gate did not give a go or hold for it"
                elif d["decision"] == "hold":
                    held[ptype.name] = "gate: " + str(d.get("reason", "no reason given"))
            finish(process(entry, active, run, held, others))
        except (CheckError, OSError, subprocess.SubprocessError) as exc:  # the other repositories still get their turn
            finish(Result(entry["name"], "blocked", str(exc)))
        except KeyboardInterrupt as exc:  # the repository in hand is already put back, or was never touched
            stopped = exc
            finish(Result(entry["name"], "interrupted", "%s; %s" % (_signal_name(exc), getattr(exc, "detail", "nothing was edited"))))
            not_reached = [e["name"] for e, a, _o in plan[index + 1:] if a]
            break

    if stopped is not None:
        _say_stopped(stopped, not_reached)
        names = [r.name for r in results if r.status not in OK]
        _emit(out, "%d consumer(s); %d need attention%s.\n" % (len(results) + len(not_reached), len(names), (": " + ", ".join(names)) if names else ""))
        return 2
    for path, loads in unlisted:
        _emit(out, "UNLISTED       %s loads %s but is not in the list\n" % (os.path.relpath(path, consumers.scan_root), ", ".join(loads)))
    bad = [r for r in results if r.status not in OK]
    if idle:
        _emit(out, "%d listed %s not name %s; not touched.\n" % (idle, "repository does" if idle == 1 else "repositories do", " or ".join(sorted(ns.pins))))
    if unselected:
        _emit(out, "%d listed %s not selected by --only; not touched.\n" % (unselected, "repository was" if unselected == 1 else "repositories were"))
    attention = [r.name for r in bad] + [os.path.relpath(path, consumers.scan_root) for path, _l in unlisted]
    _emit(out, "%d consumer(s); %d need attention%s.\n" % (len(results), len(attention), (": " + ", ".join(attention)) if attention else ""))
    return 1 if bad or unlisted else 0

"""Run every test in a process of its own, several at once.

Usage: python3 tests/run.py

The tests are listed with unittest's own discovery, then each runs as `python3 -m unittest <id>`, as
many at once as there are cores (8 at most). A process of its own keeps the tests from disturbing each
other. A run needs every core and about half a GB of memory.

It passes only when the number of tests the children report as run equals the number listed. It fails
on a failed test, an import error, a test file with no tests, a child that ran no test or was killed,
an empty list and a test over its time limit. Do not trust an exit code alone: on Python 3.9 a run
that finds no tests exits 0.
"""
import argparse
import concurrent.futures
import os
import re
import signal
import subprocess
import sys
import threading
import time
import unittest
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIMIT = 15 * 60  # seconds per test; the longest takes about 90
MAX_JOBS = 8

Result = namedtuple("Result", "test_id status ran stdout stderr skips extra seconds")

# What unittest prints around a test; anything else on stderr is output the test left.
_REPORT = re.compile(r"^(-{70}|Ran \d+ tests? in .*|OK( \(.*\))?|test\w* \(.*\)|.* \.\.\. (ok|skipped .*))$")
_SKIP = re.compile(r"\.\.\. skipped (.*)$")
_RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)


def default_jobs():
    return max(1, min(MAX_JOBS, os.cpu_count() or 1))


def _walk(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _walk(item)
        else:
            yield item


def list_tests(test_dir):
    """Return ([(id, CHECK tag)], problems). A problem is an import error or a test file with no tests."""
    loader = unittest.TestLoader()
    suite = loader.discover(test_dir, pattern="test_*.py")
    tests, problems, modules = [], list(loader.errors), set()
    for test in _walk(suite):
        if isinstance(test, unittest.loader._FailedTest):
            modules.add(test._testMethodName)
            problems.append("could not import " + test._testMethodName)
        else:
            modules.add(type(test).__module__)
            tests.append((test.id(), getattr(test, "CHECK", "")))
    for name in sorted(os.listdir(test_dir)):
        if name.startswith("test_") and name.endswith(".py") and name[:-3] not in modules:
            problems.append("%s has no tests" % name)
    return tests, problems


_lock = threading.RLock()
_running = set()  # the pids of the children that run now; each leads a process group of its own
_stopping = False


def _kill_group(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass


def _stop(signum, _frame):
    """Start no further child, kill every running one with its group, and leave with 128 plus the signal number."""
    global _stopping
    with _lock:  # a child being started holds the lock until it is recorded, so none escapes
        _stopping = True
        for pid in list(_running):
            _kill_group(pid)
    sys.stdout.flush()
    sys.stderr.write("stopped by signal %d; every running test was killed\n" % signum)
    sys.stderr.flush()
    os._exit(128 + signum)  # not an exception: the pool's threads would wait for the tests still queued


def stop_on_signals():
    """Make SIGTERM, SIGHUP and SIGINT stop the run and its children. Call it from the main thread of a script."""
    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(signum, _stop)


def run_child(argv, cwd, limit, env=None):
    """Run argv in its own process group. Return (returncode, stdout, stderr, timed_out)."""
    full = dict(os.environ)
    full["PYTHONPATH"] = ROOT + (os.pathsep + full["PYTHONPATH"] if full.get("PYTHONPATH") else "")
    full.update(env or {})
    with _lock:
        if _stopping:
            raise RuntimeError("the run is stopping")
        proc = subprocess.Popen(argv, cwd=cwd, env=full, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, errors="replace", start_new_session=True)
        _running.add(proc.pid)
    timed_out = False
    try:
        out, err = proc.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(proc.pid)
        out, err = proc.communicate()
    finally:
        with _lock:
            _running.discard(proc.pid)
    return proc.returncode, out, err, timed_out


def run_test(test_id, test_dir, limit):
    started = time.time()
    code, out, err, timed_out = run_child([sys.executable, "-B", "-m", "unittest", "-v", test_id], test_dir, limit)
    match = _RAN.search(err)
    ran = int(match.group(1)) if match else 0
    lines = err.splitlines()
    skips = [m.group(1) for m in map(_SKIP.search, lines) if m]
    extra = "\n".join(line for line in lines if line.strip() and not _REPORT.match(line))
    if timed_out:
        status = "over the time limit"
    elif code < 0:
        status = "killed by signal %d" % -code
    elif code != 0:
        status = "failed"
    elif ran != 1:
        status = "ran %d tests, not 1" % ran
    else:
        status = "ok"
    keep = status != "ok"  # a passing test's output is already in skips and extra; do not hold 800 copies
    return Result(test_id, status, ran if status in ("ok", "failed") else 0, out if keep else "", err if keep else "",
                  skips, extra, time.time() - started)


def run_children(ids, test_dir, limit, jobs):
    """Yield one Result per id as each finishes."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        pending = [pool.submit(run_test, i, test_dir, limit) for i in ids]
        for future in concurrent.futures.as_completed(pending):
            yield future.result()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dir", default=HERE, help="folder of test_*.py files (the tests of this script change it)")
    parser.add_argument("--limit", type=float, default=LIMIT, help="seconds a test may run")
    parser.add_argument("--jobs", type=int, default=default_jobs())
    args = parser.parse_args(argv)
    started = time.time()
    tests, problems = list_tests(args.dir)
    ids = [i for i, _ in tests]
    if len(set(ids)) != len(ids):
        problems.append("the list holds a test twice")
    if not ids:
        problems.append("no tests found")
    print("running %d tests, %d at once" % (len(ids), args.jobs), flush=True)
    results = {}
    failed = []
    for result in run_children(ids, args.dir, args.limit, args.jobs):
        results[result.test_id] = result
        if result.status != "ok":
            failed.append(result)
            print("\nFAILED %s: %s\n%s%s" % (result.test_id, result.status, result.stdout, result.stderr), flush=True)
    ran = sum(r.ran for r in results.values())
    for result in sorted(results.values(), key=lambda r: r.test_id):
        if result.status == "ok" and result.extra:
            print("\noutput from %s:\n%s" % (result.test_id, result.extra))
        for reason in result.skips:
            print("skipped %s: %s" % (result.test_id, reason))
    if set(results) != set(ids) or ran != len(ids):
        problems.append("%d tests listed, %d reported as run" % (len(ids), ran))
    for problem in problems:
        print("PROBLEM: " + problem)
    skipped = sum(len(r.skips) for r in results.values())
    ok = not failed and not problems
    print("\n%s: %d tests listed, %d reported as run, %d failed, %d skipped, %.0f s"
          % ("run ok" if ok else "RUN FAILED", len(ids), ran, len(failed), skipped, time.time() - started))
    return 0 if ok else 1


if __name__ == "__main__":
    stop_on_signals()
    sys.exit(main())

"""Canary run: replace every scanner and check with one that reports nothing, then run the tests of each
check in order, stopping at the first that fails. Every check must have one that fails. This proves the
suite would notice a checker that quietly passes. Several checks run at once, each test in a process of its own.

A check with no tests, a test file that cannot be imported, a child that crashes and a child killed at the
time limit never count as caught, and each fails the run.

Usage: python3 tests/canary.py
"""
import argparse
import concurrent.futures
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import run  # noqa: E402

CAUGHT, PASSED = 3, 0  # exit codes of a child; a crash exits with anything else, a traceback with 1
MARK = "canary-result: "
JOBS = 4


def child(test_dir, test_id):
    """Run one test with every scanner replaced. Exit CAUGHT if it fails, PASSED if it passes."""
    os.environ["COMMIT_CHECKS_CANARY"] = "1"
    sys.path[:0] = [test_dir, ROOT]
    import support
    original = support.env_for
    support.env_for = lambda *a, **kw: original(*a, **dict(kw, canary=True))
    suite = unittest.defaultTestLoader.loadTestsFromName(test_id)
    with open(os.devnull, "w") as devnull:
        result = unittest.TextTestRunner(stream=devnull).run(suite)
    bad = [t for t, _ in result.failures + result.errors]
    if result.testsRun != 1 or any(isinstance(t, unittest.loader._FailedTest) for t in bad):
        print(MARK + "ran %d tests, not 1" % result.testsRun)
        return 2
    print(MARK + ("caught" if bad else "passed"))
    return CAUGHT if bad else PASSED


def try_test(test_id, test_dir, limit):
    """Return "caught", "passed" or a description of what went wrong."""
    code, out, err, timed_out = run.run_child(
        [sys.executable, "-B", os.path.join(HERE, "canary.py"), "--one", test_id, "--dir", test_dir], test_dir, limit)
    if timed_out:
        return "over the time limit"
    if code == CAUGHT and MARK + "caught" in out:
        return "caught"
    if code == PASSED and MARK + "passed" in out:
        return "passed"
    return "crashed (exit %d): %s" % (code, (out + err).strip()[-300:])


def catch(check, test_ids, test_dir, limit):
    """Run a check's tests in order. Return (id of the first test that caught it or None, tried, problems)."""
    problems = []
    for tried, test_id in enumerate(test_ids, 1):
        outcome = try_test(test_id, test_dir, limit)
        if outcome == "caught":
            return test_id, tried, problems
        if outcome != "passed":
            problems.append("%s: %s %s" % (check, test_id, outcome))
    return None, len(test_ids), problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dir", default=HERE, help="folder of test_*.py files (the tests of this script change it)")
    parser.add_argument("--limit", type=float, default=run.LIMIT)
    parser.add_argument("--checks", help="comma-separated check names to require instead of the package's own")
    parser.add_argument("--one", help="run one test as a child")
    args = parser.parse_args(argv)
    test_dir = os.path.abspath(args.dir)
    if args.one:
        return child(test_dir, args.one)
    if args.checks is not None:
        expected = sorted(set(c for c in args.checks.split(",") if c))
    else:
        sys.path.insert(0, ROOT)
        from commit_checks import checks
        expected = sorted(set(checks.CHECKS) | {"engine"})  # the loader is not a scanner; its tests do not use the shim
    started = time.time()
    tests, problems = run.list_tests(test_dir)
    by_check = {}
    for test_id, check in tests:
        by_check.setdefault(check, []).append(test_id)
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(JOBS, run.default_jobs())) as pool:
        futures = [(c, pool.submit(catch, c, by_check.get(c, []), test_dir, args.limit)) for c in expected]
        outcomes = [(c, f.result()) for c, f in futures]
    missing = []
    for check, (caught_by, tried, found) in outcomes:
        problems.extend(found)
        if caught_by:
            print("%s: caught by %s (test %d of %d)" % (check, caught_by, tried, len(by_check[check])), flush=True)
        else:
            missing.append(check)
            print("%s: NOT caught (%d tests tried)" % (check, tried), flush=True)
    for problem in problems:
        print("PROBLEM: " + problem)
    if missing or problems:
        print("CANARY FAILED: no test noticed a silent scanner for: %s" % (", ".join(missing) or "none, but see the problems"))
        return 1
    print("canary ok: the suite fails for every check when the scanners report nothing (%d checks, %.0f s)"
          % (len(expected), time.time() - started))
    return 0


if __name__ == "__main__":
    if "--one" not in sys.argv:
        run.stop_on_signals()  # a child test has no children of its own to stop
    sys.exit(main())

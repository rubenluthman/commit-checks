"""tests/run.py and tests/canary.py: a run must never pass without testing, and the canary must not count a crash as caught.

Each test builds a small folder of test files and runs the script on it.
"""
import contextlib
import io
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import canary  # noqa: E402
import run  # noqa: E402

PASSING = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n"
TWO = PASSING + "\n    def test_b(self):\n        pass\n"
KILL = "import os\nimport signal\nimport unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        os.kill(os.getpid(), signal.SIGKILL)\n"
SUPPORT = "def env_for(*args, **kwargs):\n    return {}\n"
# Fails only when the canary has set its variable, as a test of a check does when its scanner reports nothing.
CATCHES = ("import os\nimport unittest\n\n\nclass T(unittest.TestCase):\n    CHECK = 'one'\n\n    def test_a(self):\n"
           "        self.assertNotEqual(os.environ.get('COMMIT_CHECKS_CANARY'), '1')\n")


class RunnerCase(unittest.TestCase):
    CHECK = ""  # guards the suite; it is not a commit check

    def folder(self, files):
        path = tempfile.mkdtemp(prefix="cc-run-")
        self.addCleanup(shutil.rmtree, path, True)
        for name, text in files.items():
            with open(os.path.join(path, name), "w") as fh:
                fh.write(text)
        return path

    def script(self, name, path, *extra):
        proc = subprocess.run([sys.executable, "-B", os.path.join(HERE, name), "--dir", path] + list(extra),
                              capture_output=True, universal_newlines=True, timeout=180)
        return proc, proc.stdout + proc.stderr

    def run_dir(self, files, *extra):
        return self.script("run.py", self.folder(files), *extra)

    def canary(self, files, checks, *extra):
        files = dict(files, **{"support.py": SUPPORT})
        return self.script("canary.py", self.folder(files), "--checks", checks, *extra)


class RunTests(RunnerCase):
    def test_passing_tests_pass_and_are_counted(self):
        proc, text = self.run_dir({"test_x.py": TWO})
        self.assertEqual(proc.returncode, 0, text)
        self.assertIn("2 tests listed, 2 reported as run", text)

    def test_a_failing_test_fails_the_run_and_prints_why(self):
        proc, text = self.run_dir({"test_x.py": PASSING.replace("pass", "self.fail('boom shown')")})
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("FAILED test_x.T.test_a", text)
        self.assertIn("boom shown", text)

    def test_an_import_error_fails_the_run(self):
        proc, text = self.run_dir({"test_x.py": PASSING, "test_bad.py": "import no_such_module_here\n"})
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("could not import test_bad", text)

    def test_a_file_with_no_tests_fails_the_run(self):
        proc, text = self.run_dir({"test_x.py": PASSING, "test_empty.py": "X = 1\n"})
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("test_empty.py has no tests", text)

    def test_an_empty_list_fails_the_run(self):
        proc, text = self.run_dir({"readme.txt": "nothing here\n"})
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("no tests found", text)

    def test_a_child_killed_before_it_reports_fails_the_run(self):
        proc, text = self.run_dir({"test_x.py": KILL})
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("killed by signal 9", text)

    def test_a_child_that_ran_no_test_fails_the_run(self):
        # Listed under the id of a class with no tests; `python3 -m unittest` on it runs nothing and exits 0 on Python 3.9.
        ghost = PASSING + "\n\nclass Empty(unittest.TestCase):\n    pass\n"
        ghost = ghost.replace("class T(unittest.TestCase):\n", "class T(unittest.TestCase):\n    def id(self):\n        return 'test_x.Empty'\n\n")
        proc, text = self.run_dir({"test_x.py": ghost})
        self.assertEqual(proc.returncode, 1, text)
        self.assertNotIn("run ok", text)

    def test_a_child_that_exits_0_without_a_report_is_not_ok(self):
        # What Python 3.9 does for a name that matches nothing: no "Ran" line, exit code 0.
        with mock.patch.object(run, "run_child", return_value=(0, "", "", False)):
            result = run.run_test("test_x.T.test_a", HERE, 1)
        self.assertNotEqual(result.status, "ok")
        self.assertEqual(result.ran, 0)

    def test_a_test_over_the_time_limit_fails_the_run(self):
        slow = PASSING.replace("pass", "import time\n        time.sleep(60)")
        proc, text = self.run_dir({"test_x.py": slow}, "--limit", "1")
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("over the time limit", text)

    def test_a_dropped_test_fails_the_run(self):
        # The list holds two tests and the loop runs one: the totals must disagree.
        path = self.folder({"test_dropped_probe.py": TWO})
        self.addCleanup(sys.modules.pop, "test_dropped_probe", None)
        self.addCleanup(lambda: path in sys.path and sys.path.remove(path))
        real = run.run_children
        out = io.StringIO()
        with mock.patch.object(run, "run_children", lambda ids, *a: real(ids[:-1], *a)), contextlib.redirect_stdout(out):
            code = run.main(["--dir", path])
        self.assertEqual(code, 1, out.getvalue())
        self.assertIn("2 tests listed, 1 reported as run", out.getvalue())

    def test_a_skip_is_printed_with_its_reason(self):
        skipped = "import unittest\n\n\nclass T(unittest.TestCase):\n    @unittest.skip('needs a thing')\n    def test_a(self):\n        pass\n"
        proc, text = self.run_dir({"test_x.py": skipped})
        self.assertEqual(proc.returncode, 0, text)
        self.assertIn("skipped test_x.T.test_a: 'needs a thing'", text)
        self.assertIn("1 skipped", text)

    def test_output_a_passing_test_leaves_on_stderr_is_printed(self):
        noisy = PASSING.replace("pass", "import sys\n        sys.stderr.write('leak warning here\\n')")
        proc, text = self.run_dir({"test_x.py": noisy})
        self.assertEqual(proc.returncode, 0, text)
        self.assertIn("leak warning here", text)

    def test_a_child_gets_the_package_root_on_its_path(self):
        probe = PASSING.replace("pass", "import commit_checks")
        proc, text = self.run_dir({"test_x.py": probe})
        self.assertEqual(proc.returncode, 0, text)


class CanaryTests(RunnerCase):
    def test_a_check_with_a_test_that_fails_under_the_canary_is_caught_and_named(self):
        proc, text = self.canary({"test_x.py": CATCHES}, "one")
        self.assertEqual(proc.returncode, 0, text)
        self.assertIn("one: caught by test_x.T.test_a", text)

    def test_a_check_whose_tests_all_pass_is_named_as_missing(self):
        proc, text = self.canary({"test_x.py": CATCHES.replace("CHECK = 'one'", "CHECK = 'two'")}, "one,two")
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("one: NOT caught", text)

    def test_a_check_that_loses_its_tag_is_refused(self):
        proc, text = self.canary({"test_x.py": CATCHES.replace("CHECK = 'one'", "CHECK = ''")}, "one")
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("one: NOT caught (0 tests tried)", text)

    def test_a_crashed_child_is_not_caught(self):
        proc, text = self.canary({"test_x.py": KILL.replace("class T(unittest.TestCase):\n", "class T(unittest.TestCase):\n    CHECK = 'one'\n\n")}, "one")
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("one: NOT caught", text)
        self.assertIn("crashed", text)

    def test_a_child_over_the_time_limit_is_not_caught(self):
        slow = CATCHES.replace("self.assertNotEqual", "import time\n        time.sleep(60)\n        self.assertNotEqual")
        proc, text = self.canary({"test_x.py": slow}, "one", "--limit", "1")
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("over the time limit", text)

    def test_a_test_file_that_cannot_be_imported_fails_the_canary(self):
        proc, text = self.canary({"test_x.py": CATCHES, "test_bad.py": "import no_such_module_here\n"}, "one")
        self.assertEqual(proc.returncode, 1, text)
        self.assertIn("could not import test_bad", text)

    def test_a_check_stops_at_its_first_failing_test(self):
        marker = os.path.join(tempfile.gettempdir(), "cc-run-marker-%d" % os.getpid())
        self.addCleanup(lambda: os.path.exists(marker) and os.remove(marker))
        text = ("import os\nimport unittest\n\n\nclass T(unittest.TestCase):\n    CHECK = 'one'\n\n"
                "    def test_a(self):\n        pass\n\n"
                "    def test_b(self):\n        self.assertNotEqual(os.environ.get('COMMIT_CHECKS_CANARY'), '1')\n\n"
                "    def test_c(self):\n        open(%r, 'w').close()\n        self.assertNotEqual(os.environ.get('COMMIT_CHECKS_CANARY'), '1')\n" % marker)
        proc, out = self.canary({"test_x.py": text}, "one")
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("caught by test_x.T.test_b (test 2 of 3)", out)
        self.assertFalse(os.path.exists(marker), "test_c ran after test_b had caught the check")

# A test that records its own pid and that of a process it starts, then waits. The files are the marker: the tests
# look for exactly these pids, never for a process by name.
SLEEPER = ("import os\nimport subprocess\nimport time\nimport unittest\n\n\nclass T(unittest.TestCase):\n    CHECK = %r\n\n"
           "    def test_a(self):\n        sleeper = subprocess.Popen(['sleep', '60'])\n"
           "        for name, pid in (('test-%d', os.getpid()), ('sleep-%d', sleeper.pid)):\n"
           "            path = os.path.join(%r, name)\n"
           "            with open(path + '.tmp', 'w') as fh:\n                fh.write(str(pid))\n"
           "            os.rename(path + '.tmp', path)\n        time.sleep(60)\n")


class StopTests(RunnerCase):
    """A signal to the script must stop the tests it started and start no more."""

    def start(self, script, count, extra, checks=False):
        pids = tempfile.mkdtemp(prefix="cc-run-pids-")
        self.addCleanup(shutil.rmtree, pids, True)
        files = {"support.py": SUPPORT}
        for n in range(count):
            files["test_p%d.py" % n] = SLEEPER % ("c%d" % n if checks else "", n, n, pids)
        path = self.folder(files)
        proc = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, script), "--dir", path] + extra,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        self.addCleanup(proc.kill)
        return proc, pids

    def pids(self, folder, prefix):
        found = []
        for name in os.listdir(folder):
            if name.startswith(prefix) and not name.endswith(".tmp"):
                with open(os.path.join(folder, name)) as fh:
                    found.append(int(fh.read()))
        return found

    def wait_for(self, folder, count):
        end = time.time() + 60
        while time.time() < end:
            if len(self.pids(folder, "sleep-")) >= count and len(self.pids(folder, "test-")) >= count:
                return
            time.sleep(0.1)
        self.fail("the tests did not start")

    def alive(self, pid):
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def check_stop(self, script, extra, signum, count, checks=False):
        proc, folder = self.start(script, count + 8 if not checks else count, extra, checks)
        self.wait_for(folder, count)
        started = self.pids(folder, "test-") + self.pids(folder, "sleep-")
        began = time.time()
        os.kill(proc.pid, signum)
        out = proc.communicate(timeout=20)[0]
        self.assertLess(time.time() - began, 10, "the script took too long to stop")
        self.assertEqual(proc.returncode, 128 + signum, out)
        self.assertNotIn("run ok", out)
        self.assertNotIn("canary ok", out)
        time.sleep(0.5)
        left = [p for p in started if self.alive(p)]
        self.assertEqual(left, [], "tests left running")
        self.assertEqual(len(self.pids(folder, "test-")), count, "a test started after the signal")

    def test_run_stops_its_tests_on_sigterm(self):
        self.check_stop("run.py", ["--jobs", "4"], signal.SIGTERM, 4)

    def test_run_stops_its_tests_on_sighup(self):
        self.check_stop("run.py", ["--jobs", "4"], signal.SIGHUP, 4)

    def test_run_stops_its_tests_on_sigint(self):
        self.check_stop("run.py", ["--jobs", "4"], signal.SIGINT, 4)

    def check_canary_stop(self, signum):
        count = min(canary.JOBS, run.default_jobs())  # the checks that run at once; a small machine runs fewer
        names = ",".join("c%d" % n for n in range(count))
        self.check_stop("canary.py", ["--checks", names], signum, count, checks=True)

    def test_canary_stops_its_tests_on_sigterm(self):
        self.check_canary_stop(signal.SIGTERM)

    def test_canary_stops_its_tests_on_sigint(self):
        self.check_canary_stop(signal.SIGINT)


if __name__ == "__main__":
    unittest.main()

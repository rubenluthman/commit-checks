"""roll-out runs a consumer's `test` command before its commits and records the pass, so the push never runs it.
The package is a copy of this checkout, so the consumer's loader, `passed record` and pre-push hook are the real ones."""
import json
import os
import shutil
import subprocess
from unittest import mock

from test_rollout import PACKAGE, RollOutBase, git, read, write

COUNT_OK = "echo run >> %s"
COUNT_FAIL = "echo run >> %s; exit 1"
# In the shape agents-shape asks for, since these tests run the real checks.
AGENTS = """# AGENTS.md

A consumer.
%s
## Commands

- `scripts/install-hooks.sh` once after cloning; it installs the pinned betterleaks.
- `./scripts/verify_commit.sh` is the full gate.

## Rules
"""


class GateFlowBase(RollOutBase):
    def make_package(self):
        pkg = os.path.join(self.tmp, "pkg")
        remote = os.path.join(self.tmp, "pkg-remote.git")
        os.makedirs(pkg)
        for folder in ("commit_checks", "templates"):
            shutil.copytree(os.path.join(PACKAGE, folder), os.path.join(pkg, folder),
                            ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(PACKAGE, "run_checks.py"), os.path.join(pkg, "run_checks.py"))
        git(pkg, "init", "-q", "-b", "main")
        git(pkg, "config", "user.email", "1+t@users.noreply.github.com")
        git(pkg, "config", "user.name", "T")
        for tag, extra in (("v1.0.0", None), ("v1.1.0", "notes.txt")):  # the second release leaves the loader alone
            if extra:
                write(os.path.join(pkg, extra), "x\n")
            git(pkg, "add", "-A")
            git(pkg, "commit", "-q", "-m", "release " + tag)
            git(pkg, "tag", "-a", tag, "-m", tag)
        git(self.tmp, "init", "-q", "--bare", remote)
        git(pkg, "remote", "add", "origin", remote)
        git(pkg, "push", "-q", "origin", "main", "--tags")
        return pkg, remote

    def consumer(self, name, test=None, collaborative=False):
        """A consumer at v1.0.0 with the real loader and pre-push hook; `test` is a command template taking the
        counter file's path. Returns (root, counter path)."""
        counter = os.path.join(self.tmp, name + ".count")
        root = self.make_consumer(name, agents=AGENTS % ("Collaborative: use branches and pull requests.\n" if collaborative else ""),
                                  loader=read(os.path.join(PACKAGE, "templates/loader.py")))
        os.chmod(os.path.join(root, "scripts/commit-checks"), 0o755)
        data = json.loads(read(os.path.join(root, ".commit-checks.json")))
        if test:
            data["test"] = test % counter
        write(os.path.join(root, ".commit-checks.json"), json.dumps(data, indent=2) + "\n")
        write(os.path.join(root, "src/A.swift"), "let a = 1\n")
        shutil.copy(os.path.join(PACKAGE, ".gitignore"), os.path.join(root, ".gitignore"))
        shutil.copytree(os.path.join(PACKAGE, "templates/githooks"), os.path.join(root, ".githooks"))
        for hook in os.listdir(os.path.join(root, ".githooks")):
            os.chmod(os.path.join(root, ".githooks", hook), 0o755)
        git(root, "config", "core.hooksPath", ".githooks")
        git(root, "add", "-A")
        git(root, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: add settings")
        git(root, "-c", "core.hooksPath=/dev/null", "push", "-q", "origin", "main")
        return root, counter

    def count(self, counter):
        return len(read(counter).split()) if os.path.exists(counter) else 0


class TestGateBeforeCommit(GateFlowBase):
    def run_log(self, log_dir, name):
        return read(os.path.join(log_dir, name + ".log")) if os.path.exists(os.path.join(log_dir, name + ".log")) else ""

    def roll_in(self, *flags):
        log_dir = os.path.join(self.tmp, "logs")
        proc = self.roll("v1.1.0", "--apply", "--log-dir", log_dir, *flags)
        return proc, log_dir

    def test_a_check_tool_move_runs_the_test_once_and_the_push_runs_nothing(self):
        root, counter = self.consumer("alpha", COUNT_OK)
        proc, log_dir = self.roll_in("--push")
        self.assertPasses(proc)
        self.assertIn("UPDATED", proc.stdout)
        self.assertIn("pushed", proc.stdout)
        self.assertEqual(self.count(counter), 1)
        text = self.run_log(log_dir, "alpha")
        self.assertNotIn("running the test command", text)
        self.assertEqual(git(root, "rev-parse", "HEAD"), git(root, "rev-parse", "origin/main"))

    def test_a_failing_test_command_fails_the_check_and_commits_nothing(self):
        root, counter = self.consumer("alpha", COUNT_FAIL)
        head = self.head(root)
        proc, _log_dir = self.roll_in("--push")
        self.assertIn("CHECKS FAIL", proc.stdout)
        self.assertEqual(self.count(counter), 1)
        self.assertUntouched(root, head)
        self.assertEqual(self.settings(root)["version"], "v1.0.0")
        self.assertEqual(git(root, "rev-parse", "origin/main"), head)

    def test_a_consumer_without_test_runs_only_commit_checks_verify(self):
        root, counter = self.consumer("alpha")
        proc, log_dir = self.roll_in("--push")
        self.assertPasses(proc)
        self.assertIn("pushed", proc.stdout)
        self.assertFalse(os.path.exists(counter))
        text = self.run_log(log_dir, "alpha")
        self.assertIn("scripts/commit-checks verify", text)
        self.assertNotIn("passed record", text)
        self.assertNotIn("sh -c", text)

    def test_a_collaborative_consumer_runs_the_test_once_before_its_branch_push(self):
        root, counter = self.consumer("alpha", COUNT_OK, collaborative=True)
        gh = os.path.join(self.tmp, "bin", "gh")
        write(gh, '#!/bin/sh\necho https://example.com/acme/repo/pull/7\n', 0o755)
        argv, env = self.roll_command("v1.1.0", ["--apply", "--push", "--log-dir", os.path.join(self.tmp, "logs")])
        env["PATH"] = os.path.dirname(gh) + os.pathsep + env["PATH"]
        proc = subprocess.run(argv, cwd=self.tmp, capture_output=True, text=True, env=env, timeout=300, errors="replace")
        self.assertPasses(proc)
        self.assertEqual(self.count(counter), 1)
        self.assertIn("ci/shared-pins", git(root, "ls-remote", "--heads", "origin"))
        self.assertNotIn("running the test command", self.run_log(os.path.join(self.tmp, "logs"), "alpha"))

    def test_a_test_setting_without_a_loader_fails_the_check(self):
        root, counter = self.consumer("alpha", COUNT_OK)
        git(root, "rm", "-q", "scripts/commit-checks")
        git(root, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: drop the loader")
        git(root, "-c", "core.hooksPath=/dev/null", "push", "-q", "origin", "main")
        head = self.head(root)
        proc, _log_dir = self.roll_in()
        self.assertIn("CHECKS FAIL", proc.stdout)
        self.assertIn("test set but no scripts/commit-checks", proc.stdout)
        self.assertEqual(self.count(counter), 0)
        self.assertUntouched(root, head)


class TestGateOfADocsOnlyUpdate(GateFlowBase):
    def gate(self, root, test):
        from commit_checks import rollout
        run = rollout.Run(True, False, os.path.join(self.tmp, "logs"))
        os.makedirs(run.log_dir, exist_ok=True)
        with mock.patch.dict(os.environ, {"COMMIT_CHECKS_PATH": self.pkg, "CI": ""}):
            return rollout._run_test_gate("alpha", root, test, run)

    def test_it_needs_no_record_and_a_failing_test_still_fails(self):
        root, _counter = self.consumer("alpha", COUNT_OK)
        data = json.loads(read(os.path.join(root, ".commit-checks.json")))
        data["docs_only"] = {"paths": ["*.md"]}
        write(os.path.join(root, ".commit-checks.json"), json.dumps(data, indent=2) + "\n")
        git(root, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: docs rule", "--", ".commit-checks.json")
        write(os.path.join(root, "AGENTS.md"), AGENTS % "One more line.\n")
        git(root, "add", "AGENTS.md")
        code, output, _what = self.gate(root, "true")
        self.assertIn("not recorded (docs-only: ", output)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.gate(root, "exit 3")[0], 3)


class TestGateTimeoutNamesTheStep(GateFlowBase):
    def test_a_passed_record_past_the_limit_is_named_in_the_timeout_line(self):
        from commit_checks import rollout
        root = os.path.join(self.tmp, "slow")
        write(os.path.join(root, rollout.LOADER_FILE), "#!/bin/sh\nsleep 30\n")
        os.chmod(os.path.join(root, rollout.LOADER_FILE), 0o755)
        with mock.patch.dict(os.environ, {rollout.VERIFY_TIMEOUT_ENV: "1"}):
            run = rollout.Run(True, False, os.path.join(self.tmp, "logs"))
        os.makedirs(run.log_dir, exist_ok=True)
        with self.assertRaises(rollout.VerifyTimeout) as caught:
            rollout._run_test_gate("slow", root, "true", run)
        line = rollout._timeout_line(caught.exception, "the test command")  # what _apply_recorded still holds
        self.assertIn("passed record", line)
        self.assertNotIn("the test command", line)

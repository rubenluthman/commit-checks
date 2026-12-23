"""The pre-push notice of a failed CI run. Every test puts a fake `gh` first on PATH, or leaves PATH without one."""
import json
import os
import shutil
import tempfile
from unittest import mock

from support import Base, fake_bin_dir

from commit_checks import lastrun

ZERO = "0" * 40
URL = "https://github.com/own/proj/actions/runs/%d"
NOTICE = "NOTICE: the last finished CI run of %s on %s failed: " + URL
ASKED = "run list -R github.com/own/proj --branch %s --status completed --limit 20 --json conclusion,event,url,workflowName"


def run(number, conclusion, workflow="ci", event="push"):
    return {"conclusion": conclusion, "event": event, "url": URL % number, "workflowName": workflow}


class LastRunTests(Base):
    def setUp(self):
        super().setUp()
        self.bin = tempfile.mkdtemp(prefix="cc-fakegh-")
        self.addCleanup(shutil.rmtree, self.bin, True)
        self.path = self.bin + os.pathsep + os.environ["PATH"]
        self.gh('cat "%s/answer"' % self.bin)
        self.answer([run(1, "failure")])

    def gh(self, body):
        script = os.path.join(self.bin, "gh")
        with open(script, "w") as fh:
            fh.write('#!/bin/sh\necho "$@" >> "%s/calls"\n%s\n' % (self.bin, body))
        os.chmod(script, 0o755)

    def answer(self, runs):
        with open(os.path.join(self.bin, "answer"), "w") as fh:
            fh.write(runs if isinstance(runs, str) else json.dumps(runs))

    def calls(self):
        try:
            with open(os.path.join(self.bin, "calls")) as fh:
                return fh.read().splitlines()
        except FileNotFoundError:
            return []

    def proj(self, origin="https://github.com/own/proj.git", workflow=True):
        r = self.repo(visibility="private", commit_first=True)
        if workflow:
            r.stage(".github/workflows/checks.yml", "jobs: {}\n")
            r.commit("ci: add the workflow")
        if origin:
            r.git("remote", "add", "origin", origin)
        r.base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage("a.txt", "a\n")
        r.tip = r.commit("feat: add a")
        return r

    def push(self, r, *refs, path=None):
        stdin = "".join("refs/heads/x %s %s %s\n" % (r.tip, ref, r.base) for ref in refs or ["refs/heads/main"])
        proc = r.run("pre-push", path=path or self.path, stdin=stdin)
        self.assertPasses(proc)
        self.assertNotIn("Traceback", proc.stderr)
        return proc.stderr.splitlines()

    def test_a_failed_run_is_named_and_the_push_passes(self):
        r = self.proj()
        for conclusion in ("failure", "timed_out", "startup_failure"):
            with self.subTest(conclusion=conclusion):
                self.answer([run(1, conclusion), run(2, "success")])
                self.assertEqual(self.push(r), [NOTICE % ("ci", "main", 1)])
        self.assertEqual(self.calls(), [ASKED % "main"] * 3)

    def test_a_passed_run_says_nothing(self):
        r = self.proj()
        for runs in ([run(1, "success"), run(2, "failure")], []):
            with self.subTest(runs=runs):
                self.answer(runs)
                self.assertEqual(self.push(r), [])

    def test_a_run_without_a_verdict_is_passed_over(self):
        r = self.proj()
        for conclusion in ("cancelled", "skipped", "neutral", ""):
            with self.subTest(conclusion=conclusion):
                self.answer([run(1, conclusion), run(2, "failure")])
                self.assertEqual(self.push(r), [NOTICE % ("ci", "main", 2)])
                self.answer([run(1, conclusion), run(2, "success")])
                self.assertEqual(self.push(r), [])

    def test_each_workflow_is_judged_alone(self):
        self.answer([run(1, "success"), run(2, "failure", "tests"), run(3, "failure"), run(4, "failure", "lint", "schedule")])
        self.assertEqual(self.push(self.proj()), [NOTICE % ("tests", "main", 2), NOTICE % ("lint", "main", 4)])

    def test_a_pull_request_run_is_passed_over(self):
        self.answer([run(1, "failure", event="pull_request"), run(2, "failure", event="pull_request_target"), run(3, "success")])
        self.assertEqual(self.push(self.proj()), [])

    def test_only_the_default_branch_is_asked_about(self):
        r = self.proj()
        self.assertEqual(self.push(r, "refs/heads/work", "refs/tags/note"), [])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.push(r, "refs/heads/work", "refs/heads/master"), [NOTICE % ("ci", "master", 1)])
        r.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.assertEqual(self.push(r, "refs/heads/main"), [])
        self.assertEqual(self.push(r, "refs/heads/trunk"), [NOTICE % ("ci", "trunk", 1)])
        self.assertEqual(self.calls(), [ASKED % "master", ASKED % "trunk"])

    def test_nothing_is_asked_without_github_or_a_workflow(self):
        untracked = self.proj(workflow=False)
        untracked.write(".github/workflows/checks.yml", "jobs: {}\n")
        cases = {"no-workflow": untracked, "no-origin": self.proj(origin=None),
                 "other-host": self.proj(origin="https://gitlab.com/own/proj.git"), "unreadable": self.proj(origin="https://github.com/own")}
        for name, r in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self.push(r), [])
        deletion = self.proj()
        deletion.tip = ZERO
        self.assertEqual(self.push(deletion), [])
        self.assertEqual(self.calls(), [])

    def test_no_answer_says_nothing(self):
        r = self.proj()
        for raw in ("oops", "5", "[5]", "[{}]", json.dumps([dict(run(1, "failure"), event=None)]), '{"message": "x"}'):
            with self.subTest(raw=raw):
                self.answer(raw)
                self.assertEqual(self.push(r), [])
        self.answer([run(1, "failure")])
        self.gh('cat "%s/answer"; echo "not logged in" >&2; exit 4' % self.bin)
        self.assertEqual(self.push(r), [])
        bare = fake_bin_dir()
        self.addCleanup(shutil.rmtree, bare, True)
        self.assertEqual(self.push(r, path=bare), [])

    def test_a_slow_gh_says_nothing(self):
        r = self.proj()
        self.gh("exec sleep 30")
        with mock.patch.dict(os.environ, {"PATH": self.path}), mock.patch.object(lastrun, "GH_TIMEOUT", 0.5):
            self.assertEqual(lastrun.notices(r.root, ["refs/heads/main"]), [])
        self.assertEqual(self.calls(), [ASKED % "main"])

    def test_a_refused_push_gets_no_notice(self):
        r = self.proj()
        r.stage("b.txt", "<<<<<<< HEAD\nsk-" + "proj-" + "A" * 40 + "\n")
        r.tip = r.commit("feat: add b")
        proc = r.run("pre-push", path=self.path, stdin="refs/heads/main %s refs/heads/main %s\n" % (r.tip, r.base))
        self.assertBlocks(proc, "FAIL secrets")
        self.assertEqual(self.calls(), [])

"""The pre-push check of the CI secret. Every test puts a fake `gh` first on PATH, or leaves PATH without one."""
import json
import os
import shutil
import tempfile
from unittest import mock

from support import Base, fake_bin_dir

from commit_checks import cisecret
from commit_checks.errors import CheckError

SECRET = "COMMIT_CHECKS_PRIVATE_NAMES"
LIST_TIME = 1767225600  # 2026-01-01 00:00 UTC
NEWER = "2026-06-01T00:00:00Z"
OLDER = "2025-06-01T00:00:00Z"
ZERO = "0" * 40
WORKFLOW = "jobs:\n  checks:\n    env:\n      %s: ${{ secrets.%s }}\n" % (SECRET, SECRET)


class CiSecretTests(Base):
    CHECK = "ci-secret"

    def setUp(self):
        super().setUp()
        self.bin = tempfile.mkdtemp(prefix="cc-fakegh-")
        self.addCleanup(shutil.rmtree, self.bin, True)
        self.path = self.bin + os.pathsep + os.environ["PATH"]
        self.answer(NEWER)
        self.gh('cat "%s/answer"' % self.bin)

    def gh(self, body):
        script = os.path.join(self.bin, "gh")
        with open(script, "w") as fh:
            fh.write('#!/bin/sh\necho "$@" >> "%s/calls"\n%s\n' % (self.bin, body))
        os.chmod(script, 0o755)

    def answer(self, updated=None, raw=None):
        secrets = [{"name": "OTHER", "updatedAt": NEWER}]
        if updated:
            secrets.append({"name": SECRET, "updatedAt": updated})
        with open(os.path.join(self.bin, "answer"), "w") as fh:
            fh.write(json.dumps(secrets) if raw is None else raw)

    def calls(self):
        """What `gh` was asked about secrets; other parts of a push ask it for runs and repositories."""
        try:
            with open(os.path.join(self.bin, "calls")) as fh:
                return [line for line in fh.read().splitlines() if not line.startswith(("run list ", "repo list "))]
        except FileNotFoundError:
            return []

    def proj(self, visibility="public", origin="https://github.com/own/proj.git", workflow=WORKFLOW):
        r = self.repo(visibility=visibility, commit_first=True)
        if workflow:
            r.stage(".github/workflows/checks.yml", workflow)
            r.commit("ci: add the workflow")
        if origin:
            r.git("remote", "add", "origin", origin)
        r.base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage("a.txt", "a\n")
        r.tip = r.commit("feat: add a")
        os.utime(r.names_file, (LIST_TIME, LIST_TIME))
        return r

    def push(self, r, path=None, stdin=None):
        stdin = stdin or "refs/heads/main %s refs/heads/main %s\n" % (r.tip, r.base)
        proc = r.run("pre-push", use_names=True, path=path or self.path, stdin=stdin)
        for line in ("zebrafoo", "quuxbar"):
            self.assertNotIn(line, proc.stdout + proc.stderr)
        return proc

    def command(self, r):
        return "gh secret set %s -R own/proj < %s" % (SECRET, r.names_file)

    def test_a_missing_secret_refuses_the_push(self):
        r = self.proj()
        self.answer(None)
        proc = self.push(r)
        self.assertBlocks(proc, "FAIL ci-secret")
        self.assertIn("of own/proj is missing", proc.stderr)
        self.assertIn(self.command(r), proc.stderr)
        self.assertEqual(self.calls(), ["secret list -R github.com/own/proj --json name,updatedAt"])

    def test_an_older_secret_refuses_the_push_until_it_is_set(self):
        r = self.proj()
        self.answer(OLDER)
        proc = self.push(r)
        self.assertBlocks(proc, "is older than the private-names list")
        self.assertIn(self.command(r), proc.stderr)
        self.assertBlocks(self.push(r))  # a refusal records nothing
        self.answer(NEWER)
        self.assertPasses(self.push(r))
        self.assertEqual(len(self.calls()), 3)

    def test_going_public_is_checked(self):
        self.answer(None)
        self.assertBlocks(self.push(self.proj(visibility="going-public")), "FAIL ci-secret")

    def test_a_tag_push_is_checked(self):
        r = self.proj()
        self.answer(None)
        r.git("tag", "-a", "-m", "v1", "v1.0.0", r.tip)
        tag = r.git("rev-parse", "v1.0.0").stdout.strip()
        self.assertBlocks(self.push(r, stdin="refs/tags/v1.0.0 %s refs/tags/v1.0.0 %s\n" % (tag, ZERO)), "FAIL ci-secret")

    def origin_head(self, body):
        """A `git` that answers `ls-remote` with `body` and hands every other command to the real one."""
        script = os.path.join(self.bin, "git")
        with open(script, "w") as fh:
            fh.write('#!/bin/sh\nif [ "$1" = ls-remote ]; then\n  echo "$@" >> "%s/asked"\n  %s\n  exit\nfi\nexec "%s" "$@"\n'
                     % (self.bin, body, shutil.which("git")))
        os.chmod(script, 0o755)

    def default_is(self, branch):
        self.origin_head("printf 'ref: refs/heads/%s\\tHEAD\\n%s\\tHEAD\\n'" % (branch, "a" * 40))

    def lines(self, r, *refs):
        return "".join("refs/heads/x %s %s %s\n" % (r.tip, ref, ZERO) for ref in refs)

    def test_a_work_branch_push_needs_no_secret(self):
        r = self.proj()
        self.gh("exit 4")
        self.default_is("main")
        self.assertPasses(self.push(r, stdin=self.lines(r, "refs/heads/work")))
        self.assertPasses(self.push(r, stdin=self.lines(r, "refs/heads/work", "refs/heads/main-2")))
        self.assertEqual(self.calls(), [])
        with open(os.path.join(self.bin, "asked")) as fh:
            self.assertEqual(fh.read().splitlines(), ["ls-remote --symref origin HEAD"] * 2)

    def test_a_work_branch_push_is_still_scanned(self):
        r = self.proj()
        self.default_is("main")
        for name, text in (("private-names", "zebra" + "foo\n"), ("emails", "someone@gmail" + ".com\n")):
            with self.subTest(name=name):
                r.stage("b.txt", text)
                r.tip = r.commit("feat: change b")
                self.assertBlocks(self.push(r, stdin=self.lines(r, "refs/heads/work")), "FAIL " + name)

    def test_a_push_with_the_default_branch_or_a_tag_is_checked(self):
        r = self.proj()
        self.answer(None)
        self.default_is("trunk")
        for refs in (["refs/heads/trunk"], ["refs/heads/work", "refs/heads/trunk"], ["refs/heads/main"], ["refs/heads/work", "refs/heads/master"],
                     ["refs/heads/work", "refs/tags/note"], ["refs/notes/x"]):
            with self.subTest(refs=refs):
                self.assertBlocks(self.push(r, stdin=self.lines(r, *refs)), "FAIL ci-secret")

    def test_an_unknown_default_branch_is_checked(self):
        r = self.proj()
        self.answer(None)
        for name, body in (("fails", "exit 128"), ("silent", ":"), ("no-symref", "printf '%s\\tHEAD\\n'" % ("a" * 40))):
            with self.subTest(name=name):
                self.origin_head(body)
                self.assertBlocks(self.push(r, stdin=self.lines(r, "refs/heads/work")), "FAIL ci-secret")

    def test_no_second_call_until_the_list_or_the_repository_changes(self):
        r = self.proj()
        self.assertPasses(self.push(r))
        self.answer(None)  # a second call would now refuse
        self.assertPasses(self.push(r))
        self.assertEqual(len(self.calls()), 1)
        with open(r.names_file, "a") as fh:
            fh.write("more\n")
        self.assertBlocks(self.push(r), "is missing")  # the new list is newer, and gh is asked again
        self.assertEqual(len(self.calls()), 2)
        self.answer(NEWER)
        os.utime(r.names_file, (LIST_TIME, LIST_TIME))
        self.assertPasses(self.push(r))
        r.git("remote", "set-url", "origin", "https://github.com/own/renamed.git")
        self.assertPasses(self.push(r))
        self.assertEqual(len(self.calls()), 4)
        self.assertIn("own/renamed", self.calls()[-1])

    def test_a_changed_list_newer_than_the_secret_refuses(self):
        r = self.proj()
        self.assertPasses(self.push(r))
        with open(r.names_file, "a") as fh:
            fh.write("more\n")  # its time is now, later than the secret's
        self.assertBlocks(self.push(r), "is older than")

    def test_a_failing_gh_is_an_error(self):
        r = self.proj()
        r.stage("b.txt", "<<<<<<< HEAD\nsomeone@gmail" + ".com\n")
        r.tip = r.commit("feat: add b")
        self.gh("echo 'not logged in' >&2; exit 4")
        proc = self.push(r)
        self.assertErrors(proc, "gh failed (4): not logged in")
        self.assertNotIn("FAIL", proc.stderr)
        self.assertErrors(self.push(r))
        self.assertEqual(len(self.calls()), 2)

    def test_no_gh_is_an_error(self):
        r = self.proj()
        bare = fake_bin_dir()
        self.addCleanup(shutil.rmtree, bare, True)
        self.assertErrors(self.push(r, path=bare), "gh is not installed")

    def test_a_slow_gh_is_an_error(self):
        self.gh("exec sleep 30")
        with mock.patch.dict(os.environ, {"PATH": self.path}), mock.patch.object(cisecret, "GH_TIMEOUT", 0.5):
            with self.assertRaisesRegex(CheckError, "timed out"):
                cisecret._secrets("own/proj")

    def test_an_unreadable_answer_is_an_error(self):
        r = self.proj()
        cases = {
            "not-json": "oops",
            "not-a-list": "5",
            "no-time": json.dumps([{"name": SECRET}]),
            "bad-time": json.dumps([{"name": SECRET, "updatedAt": "yesterday"}]),
            "no-zone": json.dumps([{"name": SECRET, "updatedAt": "2026-06-01T00:00:00"}]),
            "number": json.dumps([{"name": SECRET, "updatedAt": 5}]),
        }
        for name, raw in cases.items():
            with self.subTest(name=name):
                self.answer(raw=raw)
                proc = self.push(r)
                self.assertErrors(proc)
                self.assertNotIn("Traceback", proc.stderr)

    def test_a_missing_list_is_an_error(self):
        r = self.proj()
        os.remove(r.names_file)
        self.assertErrors(self.push(r), "cannot read the private-names list")
        self.assertEqual(self.calls(), [])

    def test_no_call_where_the_secret_is_not_needed(self):
        self.answer(None)
        unstaged = self.proj(workflow=None)
        unstaged.write(".github/workflows/checks.yml", WORKFLOW)
        cases = {
            "private": self.proj(visibility="private"),
            "no-workflow": self.proj(workflow=None),
            "untracked-workflow": unstaged,
            "workflow-without-it": self.proj(workflow="jobs: {}\n"),
            "no-origin": self.proj(origin=None),
            "other-host": self.proj(origin="https://gitlab.com/own/proj.git"),
            "lookalike-host": self.proj(origin="https://notgithub.com/own/proj.git"),
        }
        for name, r in cases.items():
            with self.subTest(name=name):
                self.assertPasses(self.push(r))
        deletion = self.proj()
        self.assertPasses(self.push(deletion, stdin="(delete) %s refs/heads/old %s\n" % (ZERO, deletion.base)))
        self.assertEqual(self.calls(), [])

    def test_every_github_address_names_the_repository(self):
        r = self.proj()
        at = "@"  # built from pieces: an address written whole reads as an email
        for url in ("git" + at + "github.com:own/proj.git", "ssh://git" + at + "github.com/own/proj",
                    "ssh://git" + at + "ssh.github.com:443/own/proj.git", "https://token" + at + "github.com/own/proj/",
                    "github.com:own/proj", "https://GitHub.com/own/proj.git"):
            with self.subTest(url=url):
                r.git("remote", "set-url", "origin", url)
                self.assertEqual(cisecret._repository(r.root), "own/proj")

    def test_an_unreadable_github_address_is_an_error(self):
        r = self.proj(origin="https://github.com/own")
        self.assertErrors(self.push(r), "cannot read the repository's name")
        self.assertEqual(self.calls(), [])

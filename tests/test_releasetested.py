"""A release tag waits until its code has passed on GitHub. A fake `gh` on PATH answers from files, one per workflow."""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from support import Base, fake_bin_dir

from commit_checks import releasetested, triggers

ZERO = "0" * 40
URL = "https://github.com/own/proj/actions/runs/%d"
ALWAYS = "on:\n  push:\n    branches: [main]\njobs: {}\n"
ON_SRC = 'on:\n  push:\n    branches: [main]\n    paths:\n      - "src/**"\njobs: {}\n'
CHANGELOG = "# Changelog\n\n## [%s]%s\n\n- One thing.\n"
SETTINGS = {"docs_only": {"paths": ["*.md"], "except": ["CHANGELOG.md"]},
            "release": {"source": {"type": "pyproject", "path": "pyproject.toml"}}}


def run(sha, conclusion="success", number=1):
    done = conclusion is not None
    return {"head_sha": sha, "status": "completed" if done else "in_progress", "conclusion": conclusion, "html_url": URL % number}


class ReleaseTestedTests(Base):
    CHECK = "release-tested"

    def setUp(self):
        super().setUp()
        self.bin = tempfile.mkdtemp(prefix="cc-fakegh-")
        self.addCleanup(shutil.rmtree, self.bin, True)
        self.path = self.bin + os.pathsep + os.environ["PATH"]
        self.gh('w=${2##*/workflows/}\ncase "$w" in\n*/runs\\?*) cat "$d/runs-${w%%/*}" ;;\n*) cat "$d/state" ;;\nesac')
        with open(os.path.join(self.bin, "state"), "w") as fh:
            fh.write('{"state": "active"}')

    def gh(self, body):
        script = os.path.join(self.bin, "gh")
        with open(script, "w") as fh:
            fh.write('#!/bin/sh\nd="%s"\n[ "$1" = run ] && echo "[]" && exit 0\necho "$@" >> "$d/calls"\n%s\n' % (self.bin, body))
        os.chmod(script, 0o755)

    def answer(self, *runs, workflow="ci.yml"):
        with open(os.path.join(self.bin, "runs-" + workflow), "w") as fh:
            json.dump({"workflow_runs": list(runs)}, fh)

    def calls(self):
        try:
            with open(os.path.join(self.bin, "calls")) as fh:
                return fh.read().splitlines()
        except FileNotFoundError:
            return []

    def proj(self, origin="https://github.com/own/proj.git", **workflows):
        """A repository whose newest commit changes code and is on origin/main."""
        r = self.repo(visibility="private", settings_extra=SETTINGS)
        for name, text in (workflows or {"ci": ALWAYS}).items():
            r.stage(".github/workflows/%s.yml" % name, text)
        r.stage("pyproject.toml", '[project]\nversion = "1.0.0"\n')
        r.stage("CHANGELOG.md", CHANGELOG % ("1.0.0", " - Unreleased"))
        r.first = r.commit("feat: start")
        r.stage("src/a.py", "a = 1\n")
        r.code = r.commit("feat: add a")
        if origin:
            r.git("remote", "add", "origin", origin)
        self.published(r)
        return r

    def published(self, r):
        r.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def date(self, r):
        """The release commit: only the changelog heading changes."""
        r.stage("CHANGELOG.md", CHANGELOG % ("1.0.0", " - 2026-01-10"))
        return r.commit("chore(release): 1.0.0")

    def push(self, r, ref="refs/tags/v1.0.0", path=None, main=False):
        r.git("tag", "-f", "-a", "v1.0.0", "-m", "chore(release): 1.0.0")
        lines = "refs/tags/v1.0.0 %s %s %s\n" % (r.git("rev-parse", "refs/tags/v1.0.0").stdout.strip(), ref, ZERO)
        if main:
            lines += "refs/heads/main %s refs/heads/main %s\n" % (r.git("rev-parse", "HEAD").stdout.strip(), r.code)
        proc = r.run("pre-push", path=path or self.path, stdin=lines)
        self.assertNotIn("Traceback", proc.stderr)
        return proc

    def test_running_or_failed_code_is_refused(self):
        r = self.proj()
        for conclusion, text in ((None, "ci.yml is still running on this code"), ("failure", "ci.yml did not pass on this code"),
                                 ("cancelled", "ci.yml did not pass on this code"), ("timed_out", "ci.yml did not pass on this code")):
            with self.subTest(conclusion=conclusion):
                self.answer(run(r.code, conclusion, 7), run(r.first))
                proc = self.push(r)
                self.assertBlocks(proc, "FAIL release-tested")
                self.assertIn(text, proc.stderr)
                self.assertIn(URL % 7, proc.stderr)

    def test_passed_code_goes_out(self):
        r = self.proj()
        for conclusion in ("success", "skipped", "neutral"):
            with self.subTest(conclusion=conclusion):
                self.answer(run(r.code, conclusion), run(r.first, "failure"))
                self.assertPasses(self.push(r))
        self.assertIn("api repos/own/proj/actions/workflows/ci.yml/runs?branch=main&event=push&per_page=100&created=", self.calls()[0])

    def test_one_passed_run_of_the_same_code_is_enough(self):
        r = self.proj()
        r.stage("README.md", "# Proj\n")
        docs = r.commit("docs: add a page")
        self.published(r)
        for newer in (None, "failure", "cancelled"):
            with self.subTest(newer=newer):
                self.answer(run(docs, newer), run(r.code))
                self.assertPasses(self.push(r))
        self.answer(run(docs), run(r.first))
        self.assertPasses(self.push(r))  # both commits were pushed together, so only the later one has a run

    def test_the_release_commit_itself_needs_no_run(self):
        r = self.proj()
        self.date(r)
        self.answer(run(r.code))
        self.assertPasses(self.push(r, main=True))
        self.answer(run(r.code, None))
        self.assertBlocks(self.push(r, main=True), "still running")

    def test_code_that_was_never_on_github_is_refused(self):
        r = self.proj()
        r.stage("src/a.py", "a = 2\n")
        new = r.commit("fix: change a")
        self.date(r)
        self.answer(run(r.code))
        proc = self.push(r, main=True)
        self.assertBlocks(proc, "commit %s has never been on GitHub" % new[:7])
        self.assertEqual(self.calls(), [])
        r.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertBlocks(self.push(r, main=True), "has never been on GitHub")

    def test_pushed_code_without_a_run_is_refused(self):
        r = self.proj()
        self.answer(run(r.first))
        self.assertBlocks(self.push(r), "ci.yml has no run on GitHub for commit " + r.code[:7])

    def test_a_workflow_that_is_switched_off_is_not_waited_for(self):
        r = self.proj()
        self.answer()
        with open(os.path.join(self.bin, "state"), "w") as fh:
            fh.write('{"state": "disabled_manually"}')
        self.assertPasses(self.push(r))

    def test_a_change_beside_a_version_number_is_code(self):
        r = self.proj()
        r.stage("pyproject.toml", '[project]\nversion = "1.0.1"\n')
        r.commit("chore: open 1.0.1")
        self.published(r)
        self.answer(run(r.code))
        self.assertPasses(self.push(r))
        r.stage("pyproject.toml", '[project]\nversion = "1.0.2"\ndependencies = ["x"]\n')
        r.commit("chore: open 1.0.2")
        self.published(r)
        self.assertBlocks(self.push(r), "has no run on GitHub")

    def test_a_new_changelog_entry_counts_where_it_is_not_docs(self):
        r = self.proj()
        r.stage("CHANGELOG.md", (CHANGELOG % ("1.0.0", " - Unreleased")) + "- Another.\n")
        r.commit("docs: add an entry")
        self.published(r)
        self.answer(run(r.code))
        self.assertBlocks(self.push(r), "has no run on GitHub")

    def test_each_workflow_is_judged_by_the_files_it_runs_on(self):
        r = self.proj(ci=ALWAYS, src=ON_SRC)
        r.stage("tools/b.py", "b = 1\n")
        other = r.commit("feat: add b")
        self.published(r)
        self.answer(run(other))
        self.answer(run(r.code), workflow="src.yml")
        self.assertPasses(self.push(r))
        self.answer(run(r.code, "failure"), workflow="src.yml")
        proc = self.push(r)
        self.assertBlocks(proc, "src.yml did not pass")
        self.assertNotIn("ci.yml", proc.stderr)

    def test_code_older_than_the_workflow_needs_no_run_of_it(self):
        r = self.proj()
        r.stage(".github/workflows/src.yml", ON_SRC)
        added = r.commit("ci: test the sources alone")
        self.published(r)
        self.answer(run(added))
        self.answer(workflow="src.yml")
        self.assertPasses(self.push(r))
        self.answer(run(r.code, "failure"), workflow="src.yml")
        self.assertBlocks(self.push(r), "src.yml did not pass")

    def test_a_workflow_the_reader_cannot_follow_is_judged_by_its_newest_run(self):
        r = self.proj(ci="on:\n  push: !weird\njobs: {}\n")
        self.answer(run(r.code), run(r.first, "failure"))
        self.assertPasses(self.push(r))
        self.answer(run(r.code, "failure"), run(r.first))
        self.assertBlocks(self.push(r), "did not pass")
        self.answer(run(r.code, None), run(r.first))
        self.assertBlocks(self.push(r), "still running")
        self.answer()
        self.assertPasses(self.push(r))

    def test_workflows_that_do_not_run_on_main_are_left_out(self):
        r = self.proj(a="on: pull_request\n", b="on:\n  push:\n    tags: ['v*']\n", c="on:\n  push:\n    branches-ignore: [main]\n",
                      d="on:\n  release:\n    types: [published]\n  workflow_dispatch:\n")
        self.assertPasses(self.push(r))
        self.assertEqual(self.calls(), [])

    def test_only_a_version_tag_on_github_is_held(self):
        r = self.proj()
        self.answer(run(r.code, "failure"))
        for ref in ("refs/tags/note", "refs/tags/v1.0", "refs/heads/v1.0.0"):
            with self.subTest(ref=ref):
                self.assertPasses(self.push(r, ref=ref))
        self.assertBlocks(self.push(r, ref="refs/tags/1.0.0"), "1.0.0: ci.yml")
        elsewhere = self.proj(origin="https://gitlab.com/own/proj.git")
        self.assertPasses(self.push(elsewhere))
        self.assertPasses(self.push(self.proj(origin=None)))

    def test_the_default_branch_may_have_another_name(self):
        r = self.proj(ci=ALWAYS.replace("main", "trunk"))
        r.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        r.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.answer(run(r.code, "failure"))
        self.assertBlocks(self.push(r), "did not pass")
        self.assertIn("branch=trunk", self.calls()[0])

    def test_no_answer_lets_the_tag_through_with_a_notice(self):
        r = self.proj()
        notice = "NOTICE: v1.0.0: GitHub gave no answer about ci.yml"
        for raw in ("oops", "5", "{}", '{"workflow_runs": 5}', '{"workflow_runs": [{}]}'):
            with self.subTest(raw=raw):
                with open(os.path.join(self.bin, "runs-ci.yml"), "w") as fh:
                    fh.write(raw)
                proc = self.push(r)
                self.assertPasses(proc)
                self.assertIn(notice, proc.stderr)
        self.gh("echo offline >&2; exit 1")
        proc = self.push(r)
        self.assertPasses(proc)
        self.assertIn(notice, proc.stderr)
        bare = fake_bin_dir()
        self.addCleanup(shutil.rmtree, bare, True)
        proc = self.push(r, path=bare)
        self.assertPasses(proc)
        self.assertIn(notice, proc.stderr)

    def test_a_slow_gh_is_no_answer(self):
        self.gh("exec sleep 30")
        with mock.patch.dict(os.environ, {"PATH": self.path}), mock.patch.object(releasetested, "GH_TIMEOUT", 0.5):
            with self.assertRaises(releasetested.NoAnswer):
                releasetested._ask("own/proj", ".github/workflows/ci.yml", "main", 0)

    def test_a_missing_run_of_old_code_is_a_notice(self):
        r = self.proj()
        ref = "refs/heads/main"
        for days, held in ((299, True), (301, False)):
            with self.subTest(days=days):
                stops, notices = releasetested.judge(r.root, SETTINGS, "v1.0.0", r.code, ref, time.time() + days * 86400,
                                                     lambda *_: [], lambda _: False)
                self.assertEqual((bool(stops), bool(notices)), (held, not held))
        full = [run(r.first)] * releasetested.PER_PAGE  # the wanted run may sit on the next page
        stops, notices = releasetested.judge(r.root, SETTINGS, "v1.0.0", r.code, ref, time.time(), lambda *_: full, lambda _: False)
        self.assertEqual((stops, len(notices)), ([], 1))

    def test_a_merge_counts_with_all_it_brings(self):
        r = self.proj()
        r.git("checkout", "-q", "-b", "work")
        r.stage("src/b.py", "b = 1\n")
        r.commit("feat: add b")
        r.git("checkout", "-q", "main")
        r.git("merge", "-q", "--no-ff", "-m", "Merge branch 'work'", "work")
        merge = r.git("rev-parse", "HEAD").stdout.strip()
        self.published(r)
        self.answer(run(r.code))
        self.assertBlocks(self.push(r), "for commit " + merge[:7])
        self.answer(run(merge))
        self.assertPasses(self.push(r))


class TriggerTests(unittest.TestCase):
    """The reading of a workflow's push trigger."""

    def filters(self, text):
        return triggers.push_filters(text)

    def test_the_forms_a_push_trigger_takes(self):
        cases = {
            "on: push\n": {}, "on: [push, pull_request]\n": {}, '"on":\n  push:\n': {}, "on:\n- push\n- pull_request\n": {},
            "on: pull_request\n": None, "on: [pull_request]\n": None, "on:\n  schedule:\n    - cron: '0 1 * * *'\n": None,
            "name: x\non:\n  push:\n    branches: main # the default\njobs:\n  push: 1\n": {"branches": ["main"]},
            "on:\n  push:\n    paths: &p\n      - 'a/**' # why\n      # a line\n      - \"!b #c\"\n  pull_request:\n    paths: *p\n":
                {"paths": ["a/**", "!b #c"]},
            "on:\n  pull_request:\n    paths: &p [a, 'b']\n  push:\n    paths: *p\n": {"paths": ["a", "b"]},
            "on:\n  workflow_dispatch:\n    inputs:\n      tag:\n        description: >\n          a: b\n  push:\n    branches:\n    - main\n":
                {"branches": ["main"]},
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.filters(text), want)

    def test_what_it_cannot_read_is_said(self):
        for text in ("", "jobs: {}\n", "on:\n  push: *gone\n", "on:\n  push:\n    paths: [a\n", "on:\n  push:\n    other: 1\n", "on: |\n  push\n",
                     "on:\n  push:\n    paths:\n      - a: b\n        c: d\n", "on:\n  push:\n\tbranches: [main]\n", "on:\n  push: {branches: [main]}\n"):
            with self.subTest(text=text), self.assertRaises(triggers.Unreadable):
                self.filters(text)

    def test_the_last_matching_pattern_decides(self):
        globs = ["**", "!docs/**", "!**.md", "docs/DESIGN.md"]
        for name, want in (("src/a.py", True), ("docs/a.txt", False), ("a.md", False), ("src/a.md", False), ("docs/DESIGN.md", True)):
            with self.subTest(name=name):
                self.assertEqual(triggers.matches(name, globs), want)

    def test_a_pattern_covers_what_github_says(self):
        for glob, name, want in (("*", "a/b", False), ("*.js", "a.js", True), ("*.js", "x/a.js", False), ("**.js", "x/a.js", True),
                                 ("**/README.md", "README.md", True), ("**/README.md", "x/y/README.md", True), ("docs/*", "docs/a/b", False),
                                 ("docs/**", "docs/a/b", True), ("*.jsx?", "a.js", True), ("v[12].*", "v2.0", True), ("v[12].*", "v3.0", False),
                                 ("package*.json", "package-lock.json", True), ("a.b", "axb", False), ("requirements*.txt", "requirements.txt", True)):
            with self.subTest(glob=glob, name=name):
                self.assertEqual(triggers.matches(name, [glob]), want)

    def test_which_branches_and_files_start_it(self):
        for filters, want in ((None, False), ({}, True), ({"branches": ["main"]}, True), ({"branches": ["release/*"]}, False),
                              ({"branches-ignore": ["main"]}, False), ({"branches-ignore": ["x"]}, True), ({"tags": ["v*"]}, False),
                              ({"tags": ["v*"], "branches": ["main"]}, True), ({"paths": ["src/**"]}, True)):
            with self.subTest(filters=filters):
                self.assertEqual(triggers.runs_on_branch(filters, "main"), want)
        self.assertTrue(triggers.runs_on_files({"paths-ignore": ["docs/**"]}, ["docs/a", "b"]))
        self.assertFalse(triggers.runs_on_files({"paths-ignore": ["docs/**"]}, ["docs/a"]))
        self.assertFalse(triggers.runs_on_files({"paths": ["src/**"]}, ["docs/a"]))
        self.assertTrue(triggers.runs_on_files({}, ["docs/a"]))


if __name__ == "__main__":
    unittest.main()

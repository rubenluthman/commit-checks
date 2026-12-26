import json
import os
import shutil
import stat
import subprocess
import tempfile

from support import Base, fake_bin_dir, path_with

ZERO = "0" * 40
NOCI = {"CI": ""}  # the gate skips CI runs, so these tests clear it


class GateBase(Base):
    CHECK = "test-gate"

    def setUp(self):
        super().setUp()
        self.marks = tempfile.mkdtemp(prefix="cc-marks-")
        self.addCleanup(shutil.rmtree, self.marks, True)
        self.marker = os.path.join(self.marks, "ran")

    def runs(self):
        try:
            with open(self.marker) as fh:
                return len(fh.read().splitlines())
        except FileNotFoundError:
            return 0

    def proj(self, command=None, extra=None):
        cmd = command if command is not None else "echo ran >> %s" % self.marker
        settings = {"test": cmd}
        settings.update(extra or {})
        r = self.repo(commit_first=False, settings_extra=settings)
        r.write("README.md", "a\n")
        r.write("src/a.swift", "let a = 1\n")
        r.git("add", "-A")
        r.base = r.commit("chore: start")
        return r

    def commit_file(self, r, rel, text, msg="feat: change"):
        r.write(rel, text)
        r.git("add", "-A")
        return r.commit(msg)

    def push(self, r, tip=None, base=None, env=None, path=None):
        tip = tip or r.git("rev-parse", "HEAD").stdout.strip()
        e = dict(NOCI)
        e.update(env or {})
        return r.run("pre-push", env=e, path=path, stdin="refs/heads/main %s refs/heads/main %s\n" % (tip, base or r.base))


class PrePushGateTests(GateBase):
    def test_unrecorded_tree_runs_the_command_and_records_it(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 1)
        self.assertPasses(self.push(r))  # the pass it just recorded
        self.assertEqual(self.runs(), 1)

    def test_failing_command_refuses_the_push(self):
        r = self.proj("exit 3")
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        proc = self.push(r)
        self.assertBlocks(proc, "FAIL test-gate")
        self.assertIn("exit 3", proc.stderr)
        self.assertBlocks(self.push(r))  # a failure records nothing

    def test_recorded_pass_skips_the_command(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.assertPasses(r.run("passed", "record", env=NOCI))
        self.assertEqual(self.runs(), 0)
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 0)

    def test_a_record_for_another_tree_does_not_count(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.assertPasses(r.run("passed", "record", env=NOCI))
        self.commit_file(r, "src/a.swift", "let a = 3\n")
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 1)

    def test_docs_only_range_skips_even_with_unstaged_code_in_the_work_tree(self):
        r = self.proj(extra={"docs_only": {"paths": ["*.md"]}})
        self.commit_file(r, "README.md", "b\n", "docs: readme")
        r.write("src/a.swift", "let other_session = 1\n")  # another session's unstaged edit
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 0)

    def test_a_code_commit_in_the_range_runs_the_command(self):
        r = self.proj(extra={"docs_only": {"paths": ["*.md"]}})
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.commit_file(r, "README.md", "b\n", "docs: readme")  # the tip alone is docs
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 1)

    def test_no_docs_only_setting_never_skips(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: readme")
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 1)

    def test_a_work_tree_that_differs_from_the_pushed_tree_is_refused(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        r.write("src/a.swift", "let a = 9\n")
        proc = self.push(r)
        self.assertBlocks(proc, "working tree")
        self.assertEqual(self.runs(), 0)

    def test_an_untracked_file_counts_as_a_difference(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        r.write("src/new.swift", "let n = 1\n")
        self.assertBlocks(self.push(r), "working tree")

    def test_an_ignored_file_does_not(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        r.write(".env", "x=1\n")  # in the baseline .gitignore
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 1)

    def test_no_test_field_behaves_as_before(self):
        r = self.repo(commit_first=False)
        r.write("a.txt", "a\n")
        r.git("add", "-A")
        base = r.commit("chore: start")
        r.write("a.txt", "b\n")
        r.write("stray.txt", "x\n")  # the work tree differs; without the field nothing looks at it
        r.git("add", "a.txt")
        r.commit("feat: change")
        self.assertPasses(self.push(r, base=base))

    def test_ci_skips_the_gate(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.assertPasses(self.push(r, env={"CI": "1"}))
        self.assertEqual(self.runs(), 0)

    def test_the_command_runs_directly_even_when_heavy_run_is_on_the_path(self):
        d = fake_bin_dir()
        self.addCleanup(shutil.rmtree, d, True)
        log = os.path.join(self.marks, "heavy")
        script = os.path.join(d, "heavy-run")
        with open(script, "w") as fh:
            fh.write('#!/bin/sh\necho "$@" >> %s\nexec "$@"\n' % log)
        os.chmod(script, os.stat(script).st_mode | stat.S_IXUSR)
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.assertPasses(self.push(r, path=path_with(d)))
        self.assertEqual(self.runs(), 1)
        self.assertFalse(os.path.exists(log))

    # Docs are left out of the compared tree: another session edits the roadmap while a build runs.
    DOCS = {"docs_only": {"paths": ["*.md"], "except": ["CHANGELOG.md"]}}

    def test_a_planners_unstaged_doc_edit_does_not_spoil_a_recorded_pass(self):
        r = self.proj(extra=self.DOCS)
        r.write("src/a.swift", "let a = 2\n")
        r.write("ROADMAP.md", "planner edit\n")  # untracked doc, there while the gate runs
        r.write("README.md", "planner edit\n")  # unstaged tracked doc
        self.assertPasses(r.run("passed", "record", env=NOCI))
        r.git("add", "src/a.swift")
        r.commit("feat: change")  # the build commits only its own file
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 0)

    def test_a_doc_edit_made_after_the_gate_ran_still_matches(self):
        r = self.proj(extra=self.DOCS)
        r.write("src/a.swift", "let a = 2\n")
        r.write("README.md", "during the gate\n")
        self.assertPasses(r.run("passed", "record", env=NOCI))
        r.write("README.md", "after the gate\n")  # the planner edits again before the build commits
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 0)

    def test_a_doc_difference_in_the_work_tree_does_not_refuse_a_run(self):
        r = self.proj(extra=self.DOCS)
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        r.write("ROADMAP.md", "planner edit\n")
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 1)

    def test_an_unstaged_code_edit_is_refused(self):
        r = self.proj(extra=self.DOCS)
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        r.write("src/a.swift", "let a = 3\n")
        self.assertBlocks(self.push(r), "working tree's code differs")

    def test_a_pass_does_not_cover_a_pushed_tip_with_other_code(self):
        r = self.proj(extra=self.DOCS)
        self.assertPasses(r.run("passed", "record", env=NOCI))
        self.commit_file(r, "src/b.swift", "let b = 1\n")
        self.assertPasses(self.push(r))
        self.assertEqual(self.runs(), 1)

    def test_an_untracked_code_file_is_refused(self):
        r = self.proj(extra=self.DOCS)
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        r.write("src/new.swift", "let n = 1\n")
        self.assertBlocks(self.push(r), "working tree's code differs")

    def test_a_doc_listed_in_except_counts_as_code(self):
        r = self.proj(extra=self.DOCS)
        self.commit_file(r, "src/a.swift", "let a = 2\n")
        r.write("CHANGELOG.md", "# changes\n")
        self.assertBlocks(self.push(r), "working tree's code differs")
        self.assertEqual(self.runs(), 0)

    def test_a_cheap_failure_stops_before_the_command_runs(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n", "not a conventional subject")
        self.assertBlocks(self.push(r), "conventional-commits")
        self.assertEqual(self.runs(), 0)

    def test_a_pushed_tag_on_a_known_commit_runs_nothing(self):
        r = self.proj()
        tip = r.git("rev-parse", "HEAD").stdout.strip()
        proc = r.run("pre-push", env=NOCI, stdin="refs/tags/v1 %s refs/tags/v1 %s\n" % (tip, ZERO))
        self.assertPasses(proc)  # no remote exists, so the whole history counts as new: it does run
        self.assertEqual(self.runs(), 1)
        r2 = self.proj()
        proc = r2.run("pre-push", env=NOCI, stdin="refs/heads/main %s refs/heads/main %s\n" % (r2.base, r2.base))
        self.assertPasses(proc)
        self.assertEqual(self.runs(), 1)  # an empty range runs nothing


class DefaultBranchTests(GateBase):
    """A push to the default branch is judged on all it does not hold yet, also what another remote branch has."""
    DOCS = {"docs_only": {"paths": ["*.md"]}}

    def start(self, command=None):
        r = self.proj(command, extra=self.DOCS)
        r.git("update-ref", "refs/remotes/origin/main", r.base)
        return r

    def on_origin(self, r, branch, sha):
        r.git("update-ref", "refs/remotes/origin/" + branch, sha)

    def assertRuns(self, proc, count):
        self.assertPasses(proc)
        self.assertEqual(self.runs(), count)

    def test_a_fast_forward_to_a_pushed_code_branch_runs_the_tests_once(self):
        r = self.start()
        self.on_origin(r, "work", self.commit_file(r, "src/a.swift", "let a = 2\n"))
        self.assertRuns(self.push(r), 1)
        self.assertRuns(self.push(r), 1)  # recorded

    def test_a_failing_command_refuses_the_fast_forward(self):
        r = self.start("exit 3")
        self.on_origin(r, "work", self.commit_file(r, "src/a.swift", "let a = 2\n"))
        self.assertBlocks(self.push(r), "the test command failed (exit 3)")

    def test_a_docs_commit_on_top_of_a_pushed_code_branch_runs_the_tests(self):
        r = self.start()
        self.on_origin(r, "work", self.commit_file(r, "src/a.swift", "let a = 2\n"))
        self.commit_file(r, "README.md", "b\n", "docs: change")
        self.assertRuns(self.push(r), 1)

    def test_a_fast_forward_to_a_docs_branch_runs_nothing(self):
        r = self.start()
        self.on_origin(r, "work", self.commit_file(r, "README.md", "b\n", "docs: change"))
        self.assertRuns(self.push(r), 0)

    def test_a_docs_branch_that_merged_the_default_branch_runs_nothing(self):
        r = self.start()
        r.git("checkout", "-q", "-b", "docs")
        self.commit_file(r, "README.md", "b\n", "docs: change")
        r.git("checkout", "-q", "main")
        code = self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.on_origin(r, "main", code)
        r.git("checkout", "-q", "docs")
        r.git("merge", "-q", "--no-ff", "-m", "Merge branch 'main' into docs", "main")
        self.on_origin(r, "docs", r.git("rev-parse", "HEAD").stdout.strip())
        self.assertRuns(self.push(r, base=code), 0)

    def test_a_push_back_to_an_older_commit_runs_nothing(self):
        r = self.start()
        newer = self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.on_origin(r, "main", newer)
        self.assertRuns(self.push(r, base=newer, tip=r.base), 0)

    def test_a_first_push_to_an_empty_remote_runs_the_tests(self):
        r = self.start()
        self.on_origin(r, "main", self.commit_file(r, "src/a.swift", "let a = 2\n"))
        self.assertRuns(self.push(r, base=ZERO), 1)

    def test_another_sessions_code_refuses_and_names_a_way_out_that_works(self):
        r = self.start()
        tip = self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.on_origin(r, "work", tip)
        r.write("src/draft.swift", "x\n")
        proc = self.push(r)
        self.assertBlocks(proc, "git worktree add --detach FOLDER " + tip[:12])
        self.assertEqual(self.runs(), 0)
        folder = r.root + "-clean"
        self.addCleanup(shutil.rmtree, folder, True)
        r.git("worktree", "add", "-q", "--detach", folder, tip[:12])
        self.assertRuns(r.run("pre-push", env=NOCI, cwd=folder, stdin="HEAD %s refs/heads/main %s\n" % (tip, r.base)), 1)

    def test_another_branch_leaves_out_what_any_remote_has(self):
        r = self.start()
        tip = self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.on_origin(r, "work", tip)
        self.assertRuns(r.run("pre-push", env=NOCI, stdin="refs/heads/more %s refs/heads/more %s\n" % (tip, ZERO)), 0)

    def test_the_default_branch_and_a_tag_in_one_push_run_the_tests_once(self):
        for command, found in ((None, None), ("echo ran >> %s; exit 1" % self.marker, "1 finding(s)")):
            r = self.start(command)
            tip = self.commit_file(r, "src/a.swift", "let a = 2\n")
            r.git("tag", "-a", "v9.0.0", "-m", "v9.0.0")
            tag = r.git("rev-parse", "v9.0.0").stdout.strip()
            before = self.runs()
            proc = r.run("pre-push", env=NOCI, stdin="refs/tags/v9.0.0 %s refs/tags/v9.0.0 %s\nrefs/heads/main %s refs/heads/main %s\n"
                         % (tag, ZERO, tip, r.base))
            self.assertBlocks(proc, found) if found else self.assertPasses(proc)
            self.assertEqual(self.runs(), before + 1)

    def test_origin_head_names_the_default_branch(self):
        """Without it, `main` and `master` count; with it, only the branch it names."""
        r = self.start()
        tip = self.commit_file(r, "src/a.swift", "let a = 2\n")
        self.on_origin(r, "work", tip)
        self.on_origin(r, "trunk", r.base)
        r.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        self.assertRuns(self.push(r), 0)
        self.assertRuns(r.run("pre-push", env=NOCI, stdin="refs/heads/main %s refs/heads/trunk %s\n" % (tip, r.base)), 1)


class PassedRecordTests(GateBase):
    def test_the_record_lives_under_the_git_dir_not_in_the_work_tree(self):
        r = self.proj()
        self.assertPasses(r.run("passed", "record", env=NOCI))
        self.assertTrue(os.path.isfile(os.path.join(r.root, ".git", "commit-checks", "passed")))
        self.assertEqual(r.git("status", "--porcelain", "--ignored").stdout.count("commit-checks"), 0)

    def test_recording_does_not_touch_the_real_index(self):
        r = self.proj()
        r.write("src/new.swift", "n\n")
        r.write("src/a.swift", "let a = 5\n")
        before = r.git("status", "--porcelain").stdout
        self.assertPasses(r.run("passed", "record", env=NOCI))
        self.assertEqual(r.git("status", "--porcelain").stdout, before)

    def test_without_a_test_field_it_is_an_error(self):
        r = self.repo(commit_first=True)
        self.assertErrors(r.run("passed", "record", env=NOCI), "no `test` command")

    def test_bad_arguments_are_an_error(self):
        r = self.proj()
        self.assertErrors(r.run("passed", env=NOCI), "usage")
        self.assertErrors(r.run("passed", "forget", env=NOCI), "usage")

    def test_a_docs_only_change_is_not_recorded(self):
        r = self.proj(extra={"docs_only": {"paths": ["*.md"]}})
        r.write("README.md", "b\n")
        proc = r.run("passed", "record", env=NOCI)
        self.assertPasses(proc)
        self.assertIn("not recorded", proc.stdout)
        self.assertFalse(os.path.exists(os.path.join(r.root, ".git", "commit-checks", "passed")))

    def test_the_record_keeps_a_bounded_number_of_lines(self):
        from commit_checks import testgate
        r = self.proj()
        for n in range(testgate.KEEP + 5):
            r.write("src/a.swift", "let a = %d\n" % n)
            self.assertPasses(r.run("passed", "record", env=NOCI))
        with open(os.path.join(r.root, ".git", "commit-checks", "passed")) as fh:
            self.assertEqual(len(fh.read().splitlines()), testgate.KEEP)

    def test_a_linked_worktree_shares_the_record(self):
        r = self.proj()
        wt = r.root + "-wt"
        self.addCleanup(shutil.rmtree, wt, True)
        r.git("worktree", "add", "-q", wt, "-b", "side")
        proc = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=wt, capture_output=True, text=True)
        self.assertEqual(os.path.realpath(os.path.join(wt, proc.stdout.strip())), os.path.join(r.root, ".git"))
        self.assertPasses(r.run("passed", "record", env=NOCI, cwd=wt))
        self.assertTrue(os.path.isfile(os.path.join(r.root, ".git", "commit-checks", "passed")))


class AtomicReleaseTests(GateBase):
    def release_repo(self, verify="exit 0", test=True):
        r = self.repo()
        rel = {"source": {"type": "package-json", "path": "package.json"}}
        extra = {"release": rel}
        if test:
            extra["test"] = "true"
        r.settings(extra)
        r.write("package.json", json.dumps({"name": "x", "version": "0.2.3"}, indent=2) + "\n")
        r.write("CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n\n- work\n\n## [0.2.3] - 2026-01-01\n\n- old\n")
        r.write("scripts/verify_commit.sh", "#!/bin/sh\n" + verify + "\n")
        os.chmod(r.path("scripts/verify_commit.sh"), 0o755)
        r.git("add", "-A")
        r.git("commit", "-q", "-m", "chore: start")
        self.origin = tempfile.mkdtemp(prefix="cc-origin-")
        self.addCleanup(shutil.rmtree, self.origin, True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.origin], check=True)
        r.git("remote", "add", "origin", self.origin)
        r.git("push", "-q", "origin", "main")
        self.assertPasses(r.run("open"))
        r.git("push", "-q", "origin", "main")
        return r

    def origin_main(self):
        return subprocess.run(["git", "rev-parse", "main"], cwd=self.origin, capture_output=True, text=True).stdout.strip()

    def test_a_refused_tag_leaves_main_where_it_was(self):
        r = self.release_repo()
        before = self.origin_main()
        hook = os.path.join(self.origin, "hooks", "pre-receive")
        with open(hook, "w") as fh:
            fh.write("#!/bin/sh\nwhile read old new ref; do case $ref in refs/tags/*) exit 1;; esac; done\n")
        os.chmod(hook, 0o755)
        self.assertErrors(r.run("release"), "push")
        self.assertEqual(self.origin_main(), before)

    def test_the_commit_and_the_tag_land_together(self):
        r = self.release_repo()
        self.assertPasses(r.run("release"))
        head = r.git("rev-parse", "HEAD").stdout.strip()
        self.assertEqual(self.origin_main(), head)

    def test_the_release_commit_inherits_the_pass_its_verify_recorded(self):
        import sys
        r = self.release_repo(verify='"%s" -m commit_checks passed record' % sys.executable)
        self.assertPasses(r.run("release", env=NOCI))
        tree = r.git("rev-parse", "HEAD^{tree}").stdout.strip()
        with open(os.path.join(r.root, ".git", "commit-checks", "passed")) as fh:
            self.assertIn(tree, fh.read())

    def test_no_record_from_verify_means_none_for_the_release_commit(self):
        r = self.release_repo()
        self.assertPasses(r.run("release", env=NOCI))
        self.assertFalse(os.path.exists(os.path.join(r.root, ".git", "commit-checks", "passed")))

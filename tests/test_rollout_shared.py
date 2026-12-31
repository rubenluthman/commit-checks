"""roll-out while another session works in the same checkout: its commits, staged files and edits are kept and never pushed."""
import json
import os
import signal
import subprocess
import sys

from test_rollout import RollOutBase, git, read, wait_until, write

RECORD = ".git/commit-checks-roll-out.json"
COMMITS = 'echo t > theirs.txt\ngit add theirs.txt\ngit commit -q -m "feat: their work" -- theirs.txt\n'
COMMITS_EVERYTHING = 'echo t > theirs.txt\ngit add theirs.txt\ngit commit -q -m "feat: their work"\n'
STAGES = "echo t > theirs.txt\ngit add theirs.txt\necho edited >> AGENTS.md\n"
ONCE = '[ -f .git/theirs-done ] && exit 0\ntouch .git/theirs-done\n'
# Writes one more key into the settings, a file the pin edits too.
EDITS_THE_PIN = "sed -i.bak 's/^{$/{\\n  \"theirs\": 1,/' .commit-checks.json\nrm .commit-checks.json.bak\n"
# Starts another session's `git commit -- theirs.txt` and goes on while its hook, SLOW_HOOK, holds the index.
COMMITS_SLOWLY = ("echo t > theirs.txt\ngit add theirs.txt\nTHEIRS=1 %s -c \"import subprocess; subprocess.Popen(['git', 'commit', '-q', "
                  "'-m', 'feat: their work', '--', 'theirs.txt'], start_new_session=True, stdin=-3, stdout=-3, stderr=-3)\"\n"
                  "tries=0\nwhile [ ! -f .git/theirs-hook ]; do\n  tries=$((tries + 1))\n"
                  "  [ $tries -le 200 ] || { echo 'SLOW_HOOK did not run within 10 s of their git commit' >&2; exit 1; }\n"
                  "  sleep 0.05\ndone\n" % sys.executable)
SLOW_HOOK = '#!/bin/sh\n[ -n "$THEIRS" ] || exit 0\ntouch .git/theirs-hook\nsleep %s\n'
WAIT = "COMMIT_CHECKS_ROLL_OUT_INDEX_WAIT"
COLLABORATIVE = "# Agents\n\nCollaborative: use branches and pull requests.\n"


def script(work, code=0):
    return "#!/bin/sh\n%sexit %d\n" % (work, code)


class TestAnotherSessionWorksHere(RollOutBase):
    CHECK = ""

    def on_origin(self, root):
        return git(root, "ls-remote", "origin", "refs/heads/main").split()[0]

    def assertTheirCommitKept(self, root, start):
        """Their commit is the only one since the run began, and nothing of the run is left."""
        self.assertEqual(git(root, "log", "--format=%s", start + "..HEAD"), "feat: their work")
        self.assertEqual(self.settings(root)["version"], "v1.0.0")
        self.assertEqual(git(root, "status", "--porcelain"), "")
        self.assertFalse(os.path.exists(os.path.join(root, RECORD)))
        self.assertEqual(self.on_origin(root), start)

    def test_a_commit_during_a_passing_verify_is_kept_and_not_pushed(self):
        root = self.make_consumer("alpha", verify=script(COMMITS))
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertIn("BLOCKED        alpha: main moved during the run", proc.stdout)
        self.assertTheirCommitKept(root, start)

    def test_a_commit_during_a_failing_verify_is_kept(self):
        root = self.make_consumer("alpha", verify=script(COMMITS, 1))
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertIn("CHECKS FAIL    alpha", proc.stdout)
        self.assertTheirCommitKept(root, start)

    def test_a_commit_before_a_signal_is_kept(self):
        root = self.make_consumer("alpha", verify=script(COMMITS + "touch .git/committed\nsleep 300\n"))
        start = self.head(root)
        proc = self.roll_started("v1.1.0", "--apply")
        wait_until(self, lambda: os.path.exists(os.path.join(root, ".git/committed")), "their commit")
        proc.send_signal(signal.SIGTERM)
        out, _err = proc.communicate(timeout=60)
        self.assertIn("INTERRUPTED    alpha: SIGTERM; verification stopped, edits undone", out)
        self.assertTheirCommitKept(root, start)

    def test_a_commit_that_took_the_pin_with_it_is_kept_and_reported(self):
        root = self.make_consumer("alpha", verify=script(COMMITS_EVERYTHING, 1))
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply")
        self.assertBlocks(proc)
        self.assertIn("another session's commits are kept and the new pin is among them", proc.stdout)
        self.assertEqual(git(root, "log", "--format=%s", start + "..HEAD"), "feat: their work")
        self.assertTrue(os.path.exists(os.path.join(root, RECORD)))  # the next run asks for a look too

    def test_a_commit_on_top_of_the_pin_commit_stops_the_push(self):
        root = self.make_consumer("alpha")
        start = self.head(root)
        write(os.path.join(root, ".git/hooks/post-commit"), script(ONCE + COMMITS), 0o755)
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertIn("main moved during the run", proc.stdout)
        self.assertEqual(git(root, "log", "--format=%s", start + "..HEAD").splitlines()[0], "feat: their work")
        self.assertEqual(self.on_origin(root), start)

    def test_staged_and_edited_files_stay_out_of_the_pin_commit(self):
        root = self.make_consumer("alpha", verify=script(STAGES))
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertPasses(proc)
        self.assertEqual(git(root, "show", "--name-only", "--format=", "HEAD").splitlines(), [".commit-checks.json", "scripts/commit-checks"])
        self.assertEqual(git(root, "status", "--porcelain").splitlines(), ["M AGENTS.md", "A  theirs.txt"])  # git() strips the first space
        self.assertEqual(self.on_origin(root), self.head(root))

    def test_staged_and_edited_files_survive_a_failing_verify(self):
        root = self.make_consumer("alpha", verify=script(STAGES, 1))
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply")
        self.assertBlocks(proc)
        self.assertIn("it holds changes roll-out did not make", proc.stdout)
        self.assertEqual(self.head(root), start)
        self.assertEqual(self.settings(root)["version"], "v1.0.0")
        self.assertEqual(git(root, "status", "--porcelain").splitlines(), ["M AGENTS.md", "A  theirs.txt"])
        self.assertTrue(read(os.path.join(root, "AGENTS.md")).endswith("edited\n"))
        self.assertFalse(os.path.exists(os.path.join(root, RECORD)))

    def test_a_commit_on_the_pull_request_branch_keeps_the_branch(self):
        root = self.make_consumer("alpha", agents=COLLABORATIVE, verify=script(COMMITS, 1))
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply")
        self.assertBlocks(proc)
        self.assertIn("ci/shared-pins holds commits this run did not make", proc.stdout)
        self.assertEqual(git(root, "log", "--format=%s", start + "..ci/shared-pins"), "feat: their work")

    def test_an_edit_to_the_pin_file_is_kept_and_named(self):
        for name, code, status in (("alpha", 0, "BLOCKED"), ("beta", 1, "CHECKS FAIL")):
            with self.subTest(code=code):
                root = self.make_consumer(name, verify=script(EDITS_THE_PIN, code))
                start = self.head(root)
                proc = self.roll("v1.1.0", "--apply", "--push", "--only", name)
                self.assertBlocks(proc)
                self.assertRegex(proc.stdout, "(?m)^%-14s %s: " % (status, name))
                self.assertIn("other files restored", proc.stdout)
                self.assertIn(".commit-checks.json was edited during the run and is left as it is", proc.stdout)
                self.assertEqual(self.settings(root)["theirs"], 1)
                self.assertEqual(git(root, "status", "--porcelain"), "M .commit-checks.json")  # unstaged, and the loader is restored
                self.assertEqual((self.head(root), self.on_origin(root)), (start, start))
                self.assertFalse(os.path.exists(os.path.join(root, RECORD)))

    def test_an_edit_just_before_the_commit_is_not_pushed_under_the_pins_name(self):
        root = self.make_consumer("alpha", hook="#!/bin/sh\n%sgit add .commit-checks.json\n" % EDITS_THE_PIN)
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertEqual(self.settings(root)["theirs"], 1)
        self.assertEqual((self.head(root), self.on_origin(root)), (start, start))

    def test_a_switched_branch_is_no_edit(self):
        root = self.make_consumer("alpha", verify=script("git stash -q\ngit checkout -q -b feature\n"))
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertNotIn("was edited", proc.stdout)
        self.assertEqual(git(root, "status", "--porcelain"), "")
        self.assertEqual((self.head(root), self.on_origin(root)), (start, start))

    def during_fetch(self, root, work):
        """Another session's work that lands while the run fetches, after its first look at the repository."""
        helper = os.path.join(self.tmp, "upload-pack.sh")
        write(helper, '#!/bin/sh\n(cd %s && %s) >/dev/null 2>&1\nexec git-upload-pack "$@"\n' % (root, work), 0o755)
        git(root, "config", "remote.origin.uploadpack", helper)

    def test_an_edit_during_the_fetch_is_kept(self):
        root = self.make_consumer("alpha")
        self.during_fetch(root, EDITS_THE_PIN.strip().replace("\nrm", " && rm"))
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertIn("SKIPPED        alpha: has uncommitted changes", proc.stdout)
        self.assertEqual((self.settings(root)["theirs"], self.settings(root)["version"]), (1, "v1.0.0"))

    def test_a_pushed_commit_during_the_fetch_is_not_overwritten(self):
        root = self.make_consumer("alpha")
        self.during_fetch(root, EDITS_THE_PIN.strip().replace("\nrm", " && rm") + " && git commit -q -m 'feat: their work' -- .commit-checks.json"
                          " && git push -q origin main")
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertIn("SKIPPED        alpha", proc.stdout)
        self.assertEqual((self.settings(root)["theirs"], self.settings(root)["version"]), (1, "v1.0.0"))
        self.assertEqual(git(root, "log", "-1", "--format=%s"), "feat: their work")

    def test_a_file_a_commit_hook_adds_is_refused_and_stays_on_disk(self):
        root = self.make_consumer("alpha", verify=script("echo draft >> AGENTS.md\n"), hook=script("git add -u\n"))
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertIn("BLOCKED        alpha: the new commit also holds AGENTS.md", proc.stdout)
        self.assertEqual(git(root, "status", "--porcelain"), "M AGENTS.md")
        self.assertTrue(read(os.path.join(root, "AGENTS.md")).endswith("draft\n"))
        self.assertEqual((self.head(root), self.on_origin(root)), (start, start))
        self.assertEqual(self.settings(root)["version"], "v1.0.0")

    def test_a_commit_in_progress_is_waited_for(self):
        """Its hook holds the index when the verification ends; the run waits, then finds the new commit."""
        root = self.make_consumer("alpha", verify=script(COMMITS_SLOWLY), hook=SLOW_HOOK % 3)
        start = self.head(root)
        proc = self.roll("v1.1.0", "--apply", "--push")
        self.assertBlocks(proc)
        self.assertIn("WAITING        alpha: another git command holds the index; waiting up to 20 min", proc.stdout)
        self.assertIn("BLOCKED        alpha: main moved during the run", proc.stdout)
        self.assertTheirCommitKept(root, start)

    def test_a_commit_in_progress_before_the_run_is_waited_for_and_the_pin_goes_on_top(self):
        root = self.make_consumer("alpha", hook=SLOW_HOOK % 3)
        start = self.head(root)
        write(os.path.join(root, "slow.sh"), script(COMMITS_SLOWLY), 0o755)
        write(os.path.join(root, ".git/info/exclude"), "slow.sh\n")
        subprocess.run(["./slow.sh"], cwd=root, check=True)
        self.assertPasses(self.roll("v1.1.0", "--apply"))
        self.assertEqual(git(root, "log", "--format=%s", start + "..HEAD").splitlines()[1:], ["feat: their work"])
        self.assertEqual(self.settings(root)["version"], "v1.1.0")

    def test_a_run_that_gives_up_before_its_first_edit_changes_nothing(self):
        a, b = self.make_consumer("alpha"), self.make_consumer("beta")
        lock = os.path.join(a, ".git/index.lock")
        write(lock, "")
        proc = self.roll("v1.1.0", "--apply", env={WAIT: "1"})
        self.assertBlocks(proc)
        self.assertIn("SKIPPED        alpha: another git command has held the index for 1 s; nothing changed", proc.stdout)
        self.assertEqual(self.settings(b)["version"], "v1.1.0")
        os.unlink(lock)
        self.assertEqual(git(a, "status", "--porcelain"), "")
        self.assertFalse(os.path.exists(os.path.join(a, RECORD)))

    def test_a_run_that_gives_up_later_says_so_and_the_next_one_undoes_it(self):
        a = self.make_consumer("alpha", verify=script(COMMITS_SLOWLY.replace("echo t", "[ -f .git/theirs-hook ] && exit 0\necho t")), hook=SLOW_HOOK % 8)
        start = self.head(a)
        self.make_consumer("beta")
        proc = self.roll("v1.1.0", "--apply", env={WAIT: "1"})
        self.assertBlocks(proc)
        self.assertRegex(proc.stdout, r"(?m)^BLOCKED        alpha: another git command has held the index for 1 s; nothing was committed; "
                                      r"files not restored; the run's edits are still there: another git command holds the index; the next --apply undoes them")
        self.assertRegex(proc.stdout, "(?m)^UPDATED        beta")
        wait_until(self, lambda: git(a, "log", "--format=%s", start + "..HEAD") == "feat: their work", "their commit")
        wait_until(self, lambda: not os.path.exists(os.path.join(a, ".git/index.lock")), "the index")
        proc = self.roll("v1.1.0", "--apply", "--only", "alpha")
        self.assertPasses(proc)
        self.assertIn("RESTORED       alpha", proc.stdout)
        self.assertEqual(git(a, "log", "--format=%s", start + "..HEAD").splitlines()[1:], ["feat: their work"])
        self.assertEqual(git(a, "status", "--porcelain"), "")

    def test_an_undo_of_a_dead_run_that_fails_leaves_the_others_their_turn(self):
        a, b = self.make_consumer("alpha"), self.make_consumer("beta")
        write(os.path.join(a, RECORD), json.dumps({
            "format": 1, "start": self.head(a), "default": "main", "collab": False, "files": [".commit-checks.json"],
            "subjects": ["ci: x"], "pid": 2 ** 22 + 1, "started": 1}))
        write(os.path.join(a, ".git/index.lock"), "")
        proc = self.roll("v1.1.0", "--apply", env={WAIT: "1"})
        self.assertBlocks(proc)
        self.assertRegex(proc.stdout, "(?m)^BLOCKED        alpha: the run's edits are still there")
        self.assertRegex(proc.stdout, "(?m)^UPDATED        beta")
        self.assertTrue(os.path.exists(os.path.join(a, RECORD)))
        self.assertEqual(self.settings(b)["version"], "v1.1.0")

    def test_a_signal_stops_the_run_even_when_the_undo_fails(self):
        a = self.make_consumer("alpha", verify=script("touch .git/index.lock .git/up\nsleep 300\n"))
        b = self.make_consumer("beta")
        proc = self.roll_started("v1.1.0", "--apply", "--push", env={WAIT: "1"})
        wait_until(self, lambda: os.path.exists(os.path.join(a, ".git/up")), "the verification")
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 2, out + err)
        self.assertIn("INTERRUPTED    alpha: SIGTERM; the run's edits are still there", out)
        self.assertIn("roll-out stopped by SIGTERM; not reached: beta.", out)
        self.assertEqual(self.settings(b)["version"], "v1.0.0")

    def test_a_signal_while_a_failed_run_waits_to_undo_stops_the_run(self):
        a = self.make_consumer("alpha", verify=script("touch .git/index.lock\n", 1))
        b = self.make_consumer("beta")
        out_path = os.path.join(self.tmp, "out.txt")
        argv, env = self.roll_command("v1.1.0", ("--apply",), env={WAIT: "20"})
        with open(out_path, "w") as fh:
            proc = subprocess.Popen(argv, cwd=self.tmp, stdout=fh, stderr=subprocess.STDOUT, env=env)
        self.addCleanup(self._reap, proc)
        wait_until(self, lambda: "WAITING" in read(out_path), "the wait")
        proc.send_signal(signal.SIGTERM)
        wait_until(self, lambda: read(out_path).count("WAITING") == 2, "the short wait")
        os.unlink(os.path.join(a, ".git/index.lock"))
        self.assertEqual(proc.wait(timeout=60), 2, read(out_path))
        self.assertIn("INTERRUPTED    alpha: SIGTERM; edits undone", read(out_path))
        self.assertEqual((self.settings(a)["version"], self.settings(b)["version"]), ("v1.0.0", "v1.0.0"))
        self.assertEqual(git(a, "status", "--porcelain"), "")

    def test_a_pin_commit_that_a_refused_push_left_behind_needs_attention(self):
        root = self.make_consumer("alpha")
        hook = os.path.join(git(root, "remote", "get-url", "origin"), "hooks/pre-receive")
        write(hook, "#!/bin/sh\nexit 1\n", 0o755)
        self.assertIn("committed, but the push failed", self.roll("v1.1.0", "--apply", "--push").stdout)
        for flags in ((), ("--apply",), ("--apply", "--push")):
            proc = self.roll("v1.1.0", *flags)
            self.assertBlocks(proc)
            self.assertIn("UNPUSHED       alpha: commit-checks v1.1.0; the commit of commit-checks is not on origin", proc.stdout)
            self.assertIn("1 need attention: alpha.", proc.stdout)
        os.unlink(hook)
        git(root, "push", "-q", "origin", "main")
        proc = self.roll("v1.1.0")
        self.assertPasses(proc)
        self.assertIn("CURRENT        alpha", proc.stdout)

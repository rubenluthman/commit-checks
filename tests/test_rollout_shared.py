"""roll-out while another session works in the same checkout: its commits, staged files and edits are kept and never pushed."""
import os
import signal

from test_rollout import RollOutBase, git, read, wait_until, write

RECORD = ".git/commit-checks-roll-out.json"
COMMITS = 'echo t > theirs.txt\ngit add theirs.txt\ngit commit -q -m "feat: their work" -- theirs.txt\n'
COMMITS_EVERYTHING = 'echo t > theirs.txt\ngit add theirs.txt\ngit commit -q -m "feat: their work"\n'
STAGES = "echo t > theirs.txt\ngit add theirs.txt\necho edited >> AGENTS.md\n"
ONCE = '[ -f .git/theirs-done ] && exit 0\ntouch .git/theirs-done\n'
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

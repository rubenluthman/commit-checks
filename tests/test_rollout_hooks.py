"""roll-out replaces the part of a consumer's hook above the marker when it is the old release's template."""
import os
import stat
import unittest

import support  # noqa: F401  (puts the package on sys.path)
from test_rollout import LOADER_V2, VERIFY_FAIL, RollOutBase, git, write

MARKER = "# --- repository checks ---\n"
HOOKS = ("pre-commit", "commit-msg", "pre-push")
OLD_LOADER = "#!/usr/bin/env python3\n# loader of the release with the old hooks\n"


def top(hook, age):
    return "#!/bin/sh\n# %s, %s\n" % (hook, age)


# Its own part: the marker line and what follows, with a CR, a tab and no newline at the end.
OWN = MARKER + "echo mine\r\n\techo ours"


class HookRollOut(RollOutBase):
    CHECK = ""

    def setUp(self):
        super().setUp()
        for tag, age, loader in (("v1.2.0", "old", OLD_LOADER), ("v1.3.0", "new", LOADER_V2)):
            for hook in HOOKS:
                write(os.path.join(self.pkg, "templates/githooks", hook), top(hook, age) + MARKER)
            write(os.path.join(self.pkg, "templates/loader.py"), loader)
            git(self.pkg, "add", "-A")
            git(self.pkg, "commit", "-q", "-m", "release " + age)
            git(self.pkg, "tag", "-a", tag, "-m", tag)
        git(self.pkg, "push", "-q", "origin", "main", "--tags")

    def consumer(self, hooks, verify=None):
        """A consumer on v1.2.0 holding `hooks` ({name: text, or None for no file}), committed."""
        root = self.make_consumer("alpha", tag="v1.2.0", loader=OLD_LOADER, verify=verify)
        for hook, text in hooks.items():
            if text is not None:
                write(os.path.join(root, ".githooks", hook), text, 0o755)
        git(root, "add", "-A")
        git(root, "commit", "-q", "--allow-empty", "-m", "chore: hooks")
        return root

    def bytes_of(self, root, hook):
        with open(os.path.join(root, ".githooks", hook), "rb") as fh:
            return fh.read()

    def test_an_unchanged_top_is_replaced_and_the_own_part_and_mode_stay(self):
        root = self.consumer({hook: top(hook, "old") + OWN for hook in HOOKS})
        os.chmod(os.path.join(root, ".githooks/pre-push"), 0o700)
        proc = self.roll("v1.3.0", "--apply")
        self.assertPasses(proc)
        for hook in HOOKS:
            self.assertEqual(self.bytes_of(root, hook), (top(hook, "new") + OWN).encode(), hook)
            self.assertIn("updated .githooks/%s above the marker" % hook, proc.stdout)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(root, ".githooks/pre-push")).st_mode), 0o700)
        self.assertEqual(sorted(git(root, "show", "--name-only", "--format=", "HEAD").splitlines()),
                         [".commit-checks.json"] + sorted(".githooks/" + h for h in HOOKS) + ["scripts/commit-checks"])
        self.assertEqual(git(root, "status", "--porcelain"), "")

    def test_a_changed_top_a_hook_without_a_marker_and_a_missing_hook_are_left_with_a_note(self):
        changed = top("pre-commit", "old") + "echo above the marker\n" + OWN
        unmarked = top("commit-msg", "old") + "echo mine\n"
        root = self.consumer({"pre-commit": changed, "commit-msg": unmarked, "pre-push": None})
        proc = self.roll("v1.3.0", "--apply")
        self.assertPasses(proc)
        self.assertEqual(self.bytes_of(root, "pre-commit"), changed.encode())
        self.assertEqual(self.bytes_of(root, "commit-msg"), unmarked.encode())
        self.assertFalse(os.path.lexists(os.path.join(root, ".githooks/pre-push")))
        for why in (".githooks/pre-commit differs from the old template above the marker",
                    ".githooks/commit-msg has no '# --- repository checks ---' line", ".githooks/pre-push is missing"):
            self.assertIn("not updated (%s); copy by hand" % why, proc.stdout)

    def test_a_link_and_an_untracked_hook_are_left_with_a_note(self):
        root = self.consumer({})
        write(os.path.join(root, "tools/pre-commit"), top("pre-commit", "old") + OWN, 0o755)
        os.makedirs(os.path.join(root, ".githooks"))
        os.symlink("../tools/pre-commit", os.path.join(root, ".githooks/pre-commit"))
        write(os.path.join(root, ".gitignore"), ".githooks/pre-push\n")
        write(os.path.join(root, ".githooks/pre-push"), top("pre-push", "old") + OWN, 0o755)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "chore: links")
        proc = self.roll("v1.3.0", "--apply")
        self.assertPasses(proc)
        self.assertTrue(os.path.islink(os.path.join(root, ".githooks/pre-commit")))
        self.assertEqual(self.bytes_of(root, "pre-commit"), (top("pre-commit", "old") + OWN).encode())
        self.assertEqual(self.bytes_of(root, "pre-push"), (top("pre-push", "old") + OWN).encode())
        self.assertIn(".githooks/pre-commit is a symlink", proc.stdout)
        self.assertIn(".githooks/pre-push is not tracked", proc.stdout)

    def test_a_top_that_is_already_new_needs_nothing(self):
        root = self.consumer({hook: top(hook, "new") + OWN for hook in HOOKS})
        proc = self.roll("v1.3.0", "--apply")
        self.assertPasses(proc)
        self.assertNotIn(".githooks", proc.stdout)

    def test_a_failing_gate_puts_the_old_hooks_back(self):
        hooks = {hook: top(hook, "old") + OWN for hook in HOOKS}
        root = self.consumer(hooks, verify=VERIFY_FAIL)
        head = self.head(root)
        proc = self.roll("v1.3.0", "--apply")
        self.assertBlocks(proc)
        self.assertIn("CHECKS FAIL", proc.stdout)
        self.assertUntouched(root, head)
        for hook, text in hooks.items():
            self.assertEqual(self.bytes_of(root, hook), text.encode(), hook)


if __name__ == "__main__":
    unittest.main()

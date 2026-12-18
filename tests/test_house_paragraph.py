"""roll-out keeps the house-style paragraph in a consumer's Markdown current. Throwaway package and consumer repositories."""
import os
from unittest import mock

from commit_checks.pins import PAST_PARAGRAPHS, PIN_TYPES
from test_rollout import LOADER_V2, RollOutBase, git, read, write

START = "<!-- house-style-paragraph:start -->"
END = "<!-- house-style-paragraph:end -->"
OPENING = "This project follows a shared house style for wording, punctuation, and headings."
PARA_A = OPENING + " Paragraph A."
PARA_B = OPENING + " Paragraph B."
OLD = PAST_PARAGRAPHS[0]
REWORDED = OPENING + " Parenthetical breaks use a spaced en dash."


def block(text, eol="\n"):
    return eol.join([START, text, END]) + eol


def doc(text):
    return "# House style\n\n## House style paragraph\n\n" + block(text)


class TestHouseParagraph(RollOutBase):
    CHECK = ""

    def setUp(self):
        super().setUp()
        for tag, text in (("v1.2.0", PARA_A), ("v1.3.0", PARA_B)):  # releases 1.0.0 to 1.1.0 have no paragraph
            write(os.path.join(self.pkg, "docs/house-style.md"), doc(text))
            git(self.pkg, "add", "-A")
            git(self.pkg, "commit", "-q", "-m", "release " + tag)
            git(self.pkg, "tag", "-a", tag, "-m", tag)
        git(self.pkg, "push", "-q", "origin", "main", "--tags")
        patcher = mock.patch.dict(os.environ, {"COMMIT_CHECKS_PATH": self.pkg})
        patcher.start()
        self.addCleanup(patcher.stop)

    def consumer(self, files, tag="v1.1.0"):
        """A consumer pinned at `tag` whose tracked files are `files` ({path: text}); the loader is the one of v1.1.0."""
        root = self.make_consumer("alpha" + str(len(self.consumers)), tag=tag, loader=LOADER_V2)
        for rel, text in files.items():
            with _open_new(root, rel) as fh:
                fh.write(text)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "docs: add the paragraph")
        return root

    def inspect(self, root, to):
        ptype = PIN_TYPES["commit-checks"]
        return ptype.inspect(root, ptype.resolve_target(to))

    def refreshed(self, pin, rel):
        return pin.files[rel].decode("utf-8")

    def test_a_stale_marked_block_is_replaced(self):
        root = self.consumer({"CONTRIBUTING.md": "# Contributing\n\n" + block(OLD) + "\nAfter.\n",
                              "docs/sub/more.md": "x\n" + block("Something stale") + "y\n"})
        write(os.path.join(root, "untracked.md"), block(OLD))
        pin = self.inspect(root, "v1.2.0")
        self.assertEqual(self.refreshed(pin, "CONTRIBUTING.md"), "# Contributing\n\n" + block(PARA_A) + "\nAfter.\n")
        self.assertEqual(self.refreshed(pin, "docs/sub/more.md"), "x\n" + block(PARA_A) + "y\n")
        self.assertNotIn("untracked.md", pin.files)
        self.assertIn("refreshed the house-style paragraph in CONTRIBUTING.md", pin.notes)
        self.assertIn("refreshed the house-style paragraph in docs/sub/more.md", pin.notes)
        self.assertEqual(pin.status, "update")

    def test_an_unmarked_known_old_line_is_replaced_and_marked(self):
        root = self.consumer({"CONTRIBUTING.md": "# Contributing\n\n" + OLD + "\n\nAfter.\n"})
        pin = self.inspect(root, "v1.2.0")
        self.assertEqual(self.refreshed(pin, "CONTRIBUTING.md"), "# Contributing\n\n" + block(PARA_A) + "\nAfter.\n")
        self.assertEqual(self.refreshed(pin, "CONTRIBUTING.md").count(START), 1)

    def test_a_current_copy_changes_nothing_and_the_pin_stays_current(self):
        root = self.consumer({"CONTRIBUTING.md": "# Contributing\n\n" + block(PARA_A)}, tag="v1.2.0")
        pin = self.inspect(root, "v1.2.0")
        self.assertEqual(pin.files, {})
        self.assertEqual(pin.status, "current")
        self.assertEqual(pin.notes, [])

    def test_a_reworded_line_is_left_alone_with_a_note(self):
        root = self.consumer({"README.md": "# Readme\n\n" + REWORDED + "\n"})
        pin = self.inspect(root, "v1.2.0")
        self.assertNotIn("README.md", pin.files)
        self.assertEqual([n for n in pin.notes if "house-style" in n],
                         ["README.md holds a reworded house-style paragraph; copy docs/house-style.md's by hand"])

    def test_a_reworded_line_beside_a_stale_block_is_still_noted_and_kept(self):
        root = self.consumer({"README.md": REWORDED + "\n" + block(OLD)})
        pin = self.inspect(root, "v1.2.0")
        self.assertEqual(self.refreshed(pin, "README.md"), REWORDED + "\n" + block(PARA_A))
        self.assertIn("README.md holds a reworded house-style paragraph; copy docs/house-style.md's by hand", pin.notes)

    def test_no_copy_means_no_change_and_no_note(self):
        root = self.consumer({"README.md": "# Readme\n\nNothing about style.\n"})
        pin = self.inspect(root, "v1.2.0")
        self.assertEqual(pin.files.keys() & {"README.md", "AGENTS.md"}, set())
        self.assertEqual([n for n in pin.notes if "house-style" in n], [])

    def test_a_release_without_the_paragraph_changes_nothing(self):
        root = self.consumer({"CONTRIBUTING.md": block(OLD) + REWORDED + "\n" + OLD + "\n"}, tag="v1.0.0")
        pin = self.inspect(root, "v1.1.0")
        self.assertNotIn("CONTRIBUTING.md", pin.files)
        self.assertEqual([n for n in pin.notes if "house-style" in n], [])

    def test_crlf_files_keep_crlf(self):
        root = self.consumer({"A.md": "# A\r\n\r\n" + block(OLD, "\r\n") + "End\r\n", "B.md": "# B\r\n" + OLD + "\r\nEnd\r\n"})
        pin = self.inspect(root, "v1.2.0")
        self.assertEqual(pin.files["A.md"], ("# A\r\n\r\n" + block(PARA_A, "\r\n") + "End\r\n").encode())
        self.assertEqual(pin.files["B.md"], ("# B\r\n" + block(PARA_A, "\r\n") + "End\r\n").encode())

    def test_the_block_of_the_old_release_counts_as_a_past_paragraph(self):
        root = self.consumer({"CONTRIBUTING.md": PARA_A + "\n"}, tag="v1.2.0")
        pin = self.inspect(root, "v1.3.0")
        self.assertEqual(self.refreshed(pin, "CONTRIBUTING.md"), block(PARA_B))
        other = self.consumer({"CONTRIBUTING.md": PARA_A + "\n"}, tag="v1.1.0")  # v1.1.0 had no paragraph to remember
        self.assertNotIn("CONTRIBUTING.md", self.inspect(other, "v1.3.0").files)

    def test_an_unclosed_block_is_left_alone(self):
        root = self.consumer({"CONTRIBUTING.md": START + "\nstale\n"})
        pin = self.inspect(root, "v1.2.0")
        self.assertNotIn("CONTRIBUTING.md", pin.files)

    def test_roll_out_commits_the_refresh_with_the_pin(self):
        root = self.consumer({"CONTRIBUTING.md": OLD + "\n"})
        proc = self.roll("v1.2.0", "--apply")
        self.assertPasses(proc)
        self.assertIn("refreshed the house-style paragraph in CONTRIBUTING.md", proc.stdout)
        self.assertEqual(read(os.path.join(root, "CONTRIBUTING.md")), block(PARA_A))
        self.assertEqual(git(root, "status", "--porcelain"), "")
        self.assertEqual(sorted(git(root, "show", "--name-only", "--format=", "HEAD").splitlines()),
                         [".commit-checks.json", "CONTRIBUTING.md"])
        self.assertIn("Refreshed the house-style paragraph in CONTRIBUTING.md.", git(root, "log", "-1", "--format=%b"))

    def test_roll_out_dry_run_edits_nothing(self):
        root = self.consumer({"CONTRIBUTING.md": OLD + "\n"})
        head = self.head(root)
        self.assertPasses(self.roll("v1.2.0"))
        self.assertUntouched(root, head)


def _open_new(root, rel):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return open(path, "w", newline="")

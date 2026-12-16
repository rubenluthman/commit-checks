import json
import os

from support import Base

INDEX = "# Decision records\n\n| ADR | Title | Status |\n| --- | --- | --- |\n"


def record(title, body="We do this."):
    return ("# %s\nStatus: Active · 2026-01-01\n\n## Decision\n\n%s\n\n## Why\n\nBecause.\n\n## What we gave up\n\n"
            "Something.\n\n## Revisit if\n\nThings change.\n" % (title, body))


class RenameTests(Base):
    CHECK = "adr-format"

    def project(self):
        r = self.repo()
        r.stage("docs/adr/0001-one.md", record("One", "See [two](0015-two.md) and [the guide](../guide.md)."))
        r.stage("docs/adr/0015-two.md", record("Two", "It follows ADR-0001."))
        r.stage("docs/adr/README.md", INDEX + "| [0001](0001-one.md) | One | Active |\n| [0015](0015-two.md) | Two | Active |\n")
        r.stage("docs/guide.md", "Per ADR-0001, [one](adr/0001-one.md), [all](adr/README.md) and [the folder](adr/).\n")
        r.stage("tools/x/README.md", "[two](../../docs/adr/0015-two.md), [0015](../../docs/adr/0015-two.md)\n")
        r.stage("scripts/run.sh", "# ADR-0015: docs/adr/0015-two.md\nls \"$ROOT/docs/adr\" docs/adr/\r\n")
        r.stage("scripts/build.ts", "const link = '[one](adr/0001-one.md) [all](adr/README.md)';\n")
        r.stage("skills/adr/README.md", "A skill, not the records.\n")
        r.stage("skills/index.md", "[skill](adr/README.md) [folder](adr/)\n")
        r.settings(adr_exempt=["0015"], readme_max_lines=100)
        r.commit("chore: records")
        return r

    def read(self, r, path):
        with open(r.path(path), "rb") as fh:
            return fh.read().decode("utf-8")

    def status(self, r):
        return r.git("status", "--porcelain").stdout

    def test_the_dry_run_lists_and_changes_nothing(self):
        r = self.project()
        result = r.run("decisions", "rename")
        self.assertEqual(result.returncode, 0, result.stderr)
        for line in ("move docs/adr/0001-one.md -> docs/decisions/001-one.md", "move docs/adr/README.md -> docs/decisions/README.md",
                     "edit docs/guide.md: 1 citation(s), 4 path rewrite(s)", "edit docs/adr/0015-two.md: 1 citation(s), 0 path rewrite(s)",
                     "dry run: nothing changed"):
            self.assertIn(line, result.stdout)
        self.assertEqual(self.status(r), "")

    def test_apply_leaves_a_repository_that_passes(self):
        r = self.project()
        self.assertEqual(r.run("decisions", "rename", "--apply").returncode, 0)
        self.assertFalse(os.path.exists(r.path("docs/adr/0001-one.md")))
        self.assertEqual(self.read(r, "docs/guide.md"),
                         "Per D-001, [one](decisions/001-one.md), [all](decisions/README.md) and [the folder](decisions/).\n")
        self.assertEqual(self.read(r, "tools/x/README.md"),
                         "[two](../../docs/decisions/015-two.md), [015](../../docs/decisions/015-two.md)\n")
        self.assertEqual(self.read(r, "scripts/run.sh"), "# D-015: docs/decisions/015-two.md\nls \"$ROOT/docs/decisions\" docs/decisions/\r\n")
        self.assertEqual(self.read(r, "scripts/build.ts"), "const link = '[one](decisions/001-one.md) [all](decisions/README.md)';\n")
        self.assertEqual(self.read(r, "skills/index.md"), "[skill](adr/README.md) [folder](adr/)\n")
        self.assertIn("| [001](001-one.md) | One | Active |", self.read(r, "docs/decisions/README.md"))
        self.assertIn("[two](015-two.md) and [the guide](../guide.md)", self.read(r, "docs/decisions/001-one.md"))
        self.assertEqual(json.loads(self.read(r, ".commit-checks.json"))["adr_exempt"], ["015"])
        # everything is staged, nothing is committed
        self.assertEqual([l for l in self.status(r).splitlines() if l[1] != " "], [])
        self.assertEqual(r.git("rev-list", "--count", "HEAD").stdout.strip(), "1")
        self.assertPasses(r.run("verify"))
        self.assertPasses(r.run("pre-commit"))

    def test_paths_that_name_something_elsewhere_are_listed_and_left(self):
        r = self.project()
        line = "[a](https://example.com/x/docs/adr/0001-one.md) other/docs/adr/0001-one.md ADRs 1-3\n"
        r.stage("docs/other.md", line)
        r.commit("docs: elsewhere")
        result = r.run("decisions", "rename", "--apply")
        self.assertEqual(self.read(r, "docs/other.md"), line)
        for text in ("look at docs/other.md:1: https://example.com/x/docs/adr/0001-one.md",
                     "look at docs/other.md:1: other/docs/adr/0001-one.md", "ADRs 1-3"):
            self.assertIn(text, result.stdout)

    def refused(self, r, text):
        before = self.status(r)
        result = r.run("decisions", "rename", "--apply")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn(text, result.stderr)
        self.assertEqual(self.status(r), before)
        self.assertTrue(os.path.exists(r.path("docs/adr/0001-one.md")))

    def test_a_number_of_1000_or_more_is_refused(self):
        r = self.project()
        r.stage("docs/adr/1000-big.md", record("Big"))
        r.commit("docs: big")
        self.refused(r, "does not fit in three digits")

    def test_a_file_that_is_no_record_is_refused(self):
        r = self.project()
        r.stage("docs/adr/notes.md", "x\n")
        r.commit("docs: notes")
        self.refused(r, "neither a record")

    def test_uncommitted_changes_are_refused(self):
        r = self.project()
        r.write("docs/guide.md", "unfinished work\n")
        self.refused(r, "commit them first")

    def test_both_folders_are_refused(self):
        r = self.project()
        r.stage("docs/decisions/002-new.md", record("New"))
        r.commit("docs: new")
        self.refused(r, "already has tracked files")


if __name__ == "__main__":
    import unittest
    unittest.main()

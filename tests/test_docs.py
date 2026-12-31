import os
import shlex
import shutil
import tempfile
from unittest import mock

from commit_checks import checks, gitutil, settings
from commit_checks.errors import CheckError
from support import Base, path_with


def record(n, status="Active", body="We do this.", title=None):
    title = title or "Decision %d" % n
    return ("# %s\nStatus: %s · 2026-01-01\n\n## Decision\n\n%s\n\n## Why\n\nBecause.\n\n## What we gave up\n\n"
            "Something.\n\n## Revisit if\n\nThings change.\n" % (title, status, body))


def fname(n):
    return "%04d-decision-%d.md" % (n, n)


def index_row(n, status="Active"):
    return "| [%04d](%s) | Decision %d | %s |" % (n, fname(n), n, status)


class LinkTests(Base):
    CHECK = "links"

    def md(self, text, extra=None):
        r = self.repo()
        r.stage("docs/a.md", text)
        r.stage("docs/b.md", "target\n")
        r.stage("top.md", "top\n")
        for name, body in (extra or {}).items():
            r.stage(name, body)
        return r

    def test_broken_forms_are_blocked(self):
        cases = ["[x](nope.md)", "![img](missing.png)", "[x](<nope.md>)", "[x]: nope.md", "[x](nope.md \"title\")",
                 "[x](file:///somewhere/else.md)", "[x](../../outside.md)", "[x](B.md)", "[x](../Top.md)"]
        for text in cases:
            with self.subTest(text=text):
                r = self.md(text + "\n")
                self.assertBlocks(r.run("verify"), "FAIL links: docs/a.md")
                self.assertBlocks(r.run("pre-commit"), "FAIL links")

    def test_good_forms_pass(self):
        text = "\n".join([
            "[a](b.md) [b](b.md#anchor) [c](../top.md) [d](/top.md) [e](https://example.com/x) [f](mailto:a@example.com)",
            "[g](#section) [h](./) [i](..) [j](b.md \"title\") [k](<b.md>) [l](b.md?x=1) [m](../top.md:42) [n](my%20file.md)",
            "[ref]: b.md", "`[code](nope.md)`", "```", "[fenced](nope.md)", "```", "~~~", "[tilde](nope.md)", "~~~", ""])
        r = self.md(text, {"docs/my file.md": "x\n"})
        self.assertPasses(r.run("verify"))
        self.assertPasses(r.run("pre-commit"))

    def test_code_between_backticks_on_one_line_hides_no_link_below_it(self):
        for code in ("```foo``` is inline code.", "  ```git mv```"):
            with self.subTest(code=code):
                self.assertBlocks(self.md(code + "\n\n[x](nope.md)\n").run("verify"), "FAIL links: docs/a.md")
                self.assertPasses(self.md(code + "\n\n[x](b.md)\n").run("verify"))

    def test_odd_file_names_resolve(self):
        r = self.repo()
        r.stage("docs/åäö fil.md", "x\n")
        r.stage("docs/a.md", "[x](%C3%A5%C3%A4%C3%B6%20fil.md)\n")
        self.assertPasses(r.run("verify"))

    def test_a_link_to_an_untracked_file_fails(self):
        r = self.md("[x](local.md)\n")
        r.write("docs/local.md", "on disk only\n")
        self.assertBlocks(r.run("verify"), "FAIL links")

    def test_the_staged_content_is_what_counts(self):
        r = self.md("[x](nope.md)\n")
        r.write("docs/a.md", "clean now\n")  # unstaged fix
        self.assertBlocks(r.run("verify"), "FAIL links")
        r2 = self.md("clean\n")
        r2.write("docs/a.md", "[x](nope.md)\n")  # unstaged breakage
        self.assertPasses(r2.run("verify"))

    def test_excluded_paths_are_skipped(self):
        r = self.md("[x](nope.md)\n")
        r.settings(links_exclude=["docs/*"])
        self.assertPasses(r.run("verify"))

    def test_an_allowance_with_a_reason_covers_a_link(self):
        r = self.md("[x](nope.md)\n")
        r.settings(allow=[{"rule": "links", "path": "docs/a.md", "reason": "generated at build time"}])
        self.assertPasses(r.run("verify"))


class ObjectsTests(Base):
    """One git process reads many files: each gets its own bytes, and an answer git cuts short is an error."""

    def objects(self, root):
        out = gitutil.Objects(root)
        self.addCleanup(out.close)
        return out

    def fake(self, script):
        """Objects of a git that is this shell script."""
        folder = tempfile.mkdtemp(prefix="cc-fakegit-")
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, "git"), "w", encoding="utf-8") as fh:
            fh.write("#!/bin/sh\n" + script)
        os.chmod(os.path.join(folder, "git"), 0o755)
        patched = mock.patch.dict(os.environ, {"PATH": path_with(folder)})
        patched.start()
        self.addCleanup(patched.stop)
        return self.objects("/")

    def test_every_file_gets_its_own_staged_bytes(self):
        r = self.repo()
        files = {"plain.md": b"one\n", "empty.md": b"", "no newline.md": b"x", "å ö.md": "å\n".encode("utf-8"),
                 "new\nline.md": b"odd\n", "return\r": b"r\n", "bin.dat": b"\x00\n:plain.md missing\n\xff", "big.txt": b"0123456789\n" * 50000}
        for name, data in files.items():
            r.write(name, data, binary=True)
            r.git("add", "--", name)
        r.write("plain.md", b"only on disk\n", binary=True)
        objects = self.objects(r.root)
        self.assertEqual(objects.blobs([":" + name for name in files]), list(files.values()))
        self.assertEqual(objects.blobs([]), [])
        self.assertEqual(objects.blob(":plain.md"), b"one\n")

    def test_what_git_does_not_have_is_none(self):
        r = self.repo(commit_first=True)
        r.stage("plain.md", "one\n")
        objects = self.objects(r.root)
        self.assertEqual(objects.blobs([":gone.md", ":plain.md", ":gone\naway.md", "HEAD:plain.md"]), [None, b"one\n", None, None])
        head = r.git("rev-parse", "HEAD").stdout.strip()
        r.git("tag", "-a", "v1.0.0", "-m", "x")
        self.assertEqual(objects.commit("refs/tags/v1.0.0"), head)
        self.assertIsNone(objects.commit("refs/tags/v2.0.0"))
        ctx = checks.Context(r.root, settings.load(r.root))
        self.addCleanup(ctx.objects.close)
        with self.assertRaisesRegex(CheckError, "no content for gone.md"):
            ctx.staged_texts(["plain.md", "gone.md"])

    def test_a_damaged_answer_is_an_error(self):
        for name, answer in (("empty", ""), ("half a header", "0a blob"), ("cut", "0a blob 3\\na"), ("no end", "0a blob 3\\nabc"),
                             ("too long", "0a blob 3\\nabcd\\n"), ("another file", ":b.md missing\\n")):
            with self.subTest(name), self.assertRaisesRegex(CheckError, "no content for a.md: broken"):
                self.fake("echo broken >&2\nread -r name\nprintf '%s'\n" % answer).blob(":a.md")
        self.assertEqual(self.fake("read -r name\nprintf '0a blob 3\\nabc\\n'\n").blob(":a.md"), b"abc")

    def test_a_git_that_hangs_is_an_error(self):
        objects = self.fake("exec sleep 60\n")
        with mock.patch.object(gitutil, "GIT_TIMEOUT", 0.5), self.assertRaisesRegex(CheckError, "timed out"):
            objects.blob(":a.md")


class ProcessTests(Base):
    """Every commit pays for each git process, so what several checks need is asked once."""

    def test_a_commit_asks_git_each_question_once(self):
        r = self.repo("public", commit_first=True, settings_extra={
            "binary_allow": [], "release": {"source": {"type": "regex", "path": "v.py", "pattern": "V = (\\d+\\.\\d+\\.\\d+)"}}})
        r.git("remote", "add", "origin", "https://github.com/own/proj.git")
        r.stage("v.py", "V = 1.0.0\n")
        r.stage("CHANGELOG.md", "# Changelog\n\n## [1.0.0] - 2026-01-01\n")
        r.stage("README.md", "# Name\n")
        r.stage("docs/decisions/001-one.md", record(1))
        folder = tempfile.mkdtemp(prefix="cc-fakegit-")
        self.addCleanup(shutil.rmtree, folder, True)
        log = os.path.join(folder, "log")
        with open(os.path.join(folder, "git"), "w", encoding="utf-8") as fh:
            fh.write('#!/bin/sh\necho "$*" >> %s\nexec %s "$@"\n' % (shlex.quote(log), shlex.quote(shutil.which("git"))))
        os.chmod(os.path.join(folder, "git"), 0o755)
        r.run("pre-commit", use_names=True, path=folder + os.pathsep + os.environ["PATH"])
        with open(log, encoding="utf-8") as fh:
            calls = fh.read().splitlines()
        self.assertEqual(len(calls), len(set(calls)), calls)
        for question in ("ls-files", "check-ignore", "cat-file", "remote", "grep --cached -I -n"):
            self.assertEqual(sum(question in call for call in calls), 1, (question, calls))
        self.assertFalse([call for call in calls if call.startswith("show")])


class AdrTests(Base):
    CHECK = "adr-format"

    def adrs(self, count, **kw):
        r = self.repo(**kw)
        for n in range(1, count + 1):
            r.stage("docs/adr/" + fname(n), record(n))
        self.index(r, count)
        return r

    def index(self, r, count, statuses=None):
        rows = [index_row(n, (statuses or {}).get(n, "Active")) for n in range(1, count + 1)]
        r.stage("docs/adr/README.md", "# Index\n\n" + "\n".join(rows) + "\n")

    def assertAdr(self, r, text):
        self.assertBlocks(r.run("verify"), text)
        self.assertBlocks(r.run("pre-commit"), text)

    def test_a_clean_repository_passes(self):
        r = self.adrs(3)
        self.assertPasses(r.run("verify"))
        self.assertPasses(r.run("pre-commit"))

    def test_a_repository_without_records_passes(self):
        self.assertPasses(self.repo().run("verify"))

    def test_a_record_edited_in_place_passes(self):
        r = self.adrs(2)
        r.stage("docs/adr/" + fname(1), record(1, body="We now do something else."))
        self.assertPasses(r.run("verify"))

    def test_a_retired_status_fails_and_says_to_delete(self):
        r = self.adrs(2)
        r.stage("docs/adr/" + fname(2), record(2, status="Retired"))
        self.index(r, 2, {2: "Retired"})
        self.assertAdr(r, "Retired is not a status; delete the record instead")

    def test_a_missing_index_row_fails(self):
        r = self.adrs(2)
        self.index(r, 1)
        self.assertAdr(r, "ADR-0002 is missing from the index")

    def test_an_index_row_without_a_record_fails(self):
        r = self.adrs(2)
        r.git("rm", "-q", "-f", "docs/adr/" + fname(2))
        self.assertAdr(r, "the index lists ADR-0002, but there is no matching decision record")

    def test_deleting_a_replaced_record_passes_once_the_index_agrees(self):
        r = self.adrs(3)
        r.git("rm", "-q", "-f", "docs/adr/" + fname(2))
        rows = [index_row(1), index_row(3)]
        r.stage("docs/adr/README.md", "# Index\n\n" + "\n".join(rows) + "\n")
        self.assertPasses(r.run("verify"))

    def test_a_missing_heading_fails(self):
        r = self.adrs(1)
        r.stage("docs/adr/" + fname(1), record(1).replace("## Revisit if\n\nThings change.\n", ""))
        self.assertAdr(r, "headings must be exactly")

    def test_headings_out_of_order_fail(self):
        r = self.adrs(1)
        text = record(1).replace("## Why", "## Temp").replace("## What we gave up", "## Why").replace("## Temp", "## What we gave up")
        r.stage("docs/adr/" + fname(1), text)
        self.assertAdr(r, "headings must be exactly")

    def test_a_heading_inside_a_code_fence_is_not_a_heading(self):
        r = self.adrs(1)
        fenced = "```markdown\n## [1.0.0] - 2026-01-01\n\n## Why\n```"
        r.stage("docs/adr/" + fname(1), record(1, body=fenced))
        self.assertPasses(r.run("verify"))
        r.stage("docs/adr/" + fname(1), record(1, body=fenced).replace("## Why\n\nBecause.\n\n", ""))
        self.assertAdr(r, "headings must be exactly")

    def test_code_between_backticks_on_one_line_opens_no_fence(self):
        r = self.adrs(1)
        r.stage("docs/adr/" + fname(1), record(1, body="```git mv```"))
        self.assertPasses(r.run("verify"))
        r.stage("docs/adr/" + fname(1), record(1, body="````md\n```\n## Why\n```\n````"))
        self.assertPasses(r.run("verify"))

    def test_an_empty_section_fails(self):
        r = self.adrs(1)
        r.stage("docs/adr/" + fname(1), record(1).replace("Because.", ""))
        self.assertAdr(r, '"Why" is empty')

    def test_an_unrecognized_status_fails(self):
        r = self.adrs(1)
        r.stage("docs/adr/" + fname(1), record(1, status="Accepted"))
        self.assertAdr(r, "Status: Active · YYYY-MM-DD")

    def test_old_frontmatter_fails(self):
        r = self.adrs(1)
        r.stage("docs/adr/" + fname(1), "---\nstatus: accepted\n---\n\n" + record(1))
        self.assertAdr(r, "frontmatter is not used")

    def test_an_em_dash_fails(self):
        r = self.adrs(1)
        r.stage("docs/adr/" + fname(1), record(1, body="Left " + chr(0x2014) + " right."))
        self.assertAdr(r, "em dash")

    def test_a_badly_named_file_fails(self):
        r = self.adrs(1)
        r.stage("docs/adr/notes.md", "x\n")
        self.assertAdr(r, "file name must be NNNN-title.md")

    def test_duplicate_numbers_fail(self):
        r = self.adrs(1)
        r.stage("docs/adr/0001-other.md", record(1))
        self.assertAdr(r, "duplicate number 0001")

    def test_a_missing_index_fails(self):
        r = self.adrs(1)
        r.git("rm", "-q", "-f", "docs/adr/README.md")
        self.assertAdr(r, "README.md: file is missing")

    def test_the_staged_content_is_checked_not_the_working_copy(self):
        r = self.adrs(1)
        r.write("docs/adr/" + fname(1), record(1, status="Accepted"))  # unstaged
        self.assertPasses(r.run("verify"))
        r.git("add", "-A")
        self.assertAdr(r, "ADR-0001: its index row differs")

    def test_vale_directive_comments_around_the_title_are_ignored(self):
        r = self.adrs(1)
        text = "<!-- vale HouseStyle.Headings = NO -->\n" + record(1).split("\n", 1)[0] + "\n<!-- vale HouseStyle.Headings = YES -->\n" + record(1).split("\n", 1)[1]
        r.stage("docs/adr/" + fname(1), text)
        self.assertPasses(r.run("verify"))
        r.stage("docs/adr/" + fname(1), text.replace("Status: Active", "Status: Accepted"))
        self.assertAdr(r, "Status: Active · YYYY-MM-DD")

    def test_an_exempt_old_format_record_passes(self):
        r = self.adrs(1)
        r.stage("docs/adr/0015-old.md", "# Old record\n\nFree text, no headings.\n")
        rows = [index_row(1), "| [0015](0015-old.md) | Old record | Active |"]
        r.stage("docs/adr/README.md", "# Index\n\n" + "\n".join(rows) + "\n")
        self.assertAdr(r, "headings") if False else None
        self.assertBlocks(r.run("verify"), "0015")
        r.settings(adr_exempt=["0015"])
        self.assertPasses(r.run("verify"))


class AdrCiteTests(Base):
    CHECK = "adr-cites"
    adrs = AdrTests.adrs
    index = AdrTests.index

    def cite(self, r, text, path="NOTES.md"):
        r.stage(path, text)
        return r

    def test_a_citation_of_an_existing_record_passes(self):
        r = self.cite(self.adrs(2), "See ADR-0002 and [ADR-0001](docs/adr/%s).\n" % fname(1))
        self.assertPasses(r.run("verify"))
        self.assertPasses(r.run("pre-commit"))

    def test_a_citation_of_a_missing_record_fails(self):
        for where in ("NOTES.md", "rules/code.md", "src/main.swift", "docs/adr/%s" % fname(1)):
            with self.subTest(where=where):
                r = self.adrs(2)
                text = "// per ADR-0012\n" if where == "src/main.swift" else "per ADR-0012.\n"
                if where.startswith("docs/adr/"):
                    text = record(1, body="This follows ADR-0012.")
                self.cite(r, text, where)
                self.assertBlocks(r.run("verify"), "FAIL adr-cites: %s:" % where)
                self.assertBlocks(r.run("pre-commit"), "ADR-0012 has no decision record")

    def test_a_record_deleted_leaves_its_citation_failing(self):
        r = self.cite(self.adrs(3), "per ADR-0002\n")
        r.git("rm", "-q", "-f", "docs/adr/" + fname(2))
        r.stage("docs/adr/README.md", "# Index\n\n" + "\n".join([index_row(1), index_row(3)]) + "\n")
        self.assertBlocks(r.run("verify"), "ADR-0002 has no decision record")

    def test_a_repository_without_records_is_not_checked(self):
        r = self.cite(self.repo(), "per ADR-0012\n")
        self.assertPasses(r.run("verify"))

    def test_the_changelog_is_skipped(self):
        r = self.cite(self.adrs(1), "# Changelog\n\n- Removed ADR-0012.\n", "CHANGELOG.md")
        self.assertPasses(r.run("verify"))

    def test_longer_numbers_and_identifiers_do_not_match(self):
        r = self.cite(self.adrs(1), "ADR-00012 and ADR_0012 and XADR-0012 and ADR-12\n")
        self.assertPasses(r.run("verify"))

    def test_the_staged_text_counts_not_the_working_copy(self):
        r = self.cite(self.adrs(1), "per ADR-0012\n")
        r.write("NOTES.md", "clean\n")
        self.assertBlocks(r.run("verify"), "ADR-0012 has no decision record")

    def test_binary_files_are_skipped(self):
        r = self.adrs(1)
        r.write("blob.bin", b"ADR-0012\0\0\n", binary=True)
        r.git("add", "blob.bin")
        self.assertPasses(r.run("verify"))

    def test_a_citation_of_another_repository_needs_an_allowance(self):
        r = self.cite(self.adrs(1), "the handbook's ADR-0019 applies\n")
        self.assertBlocks(r.run("verify"), "ADR-0019 has no decision record")
        r.settings(allow=[{"rule": "adr-cites", "path": "NOTES.md", "reason": "cites another repository's record"}])
        self.assertPasses(r.run("verify"))


GOOD_README = "# Name\n\nWhat it is.\n\n```\n---\n```\n\n## Install\n\nRun it.\n\n## License\n\nMIT.\n"


class ReadmeShapeTests(Base):
    CHECK = "readme-shape"

    def readme(self, text, license=True, settings=None):
        r = self.repo(settings_extra=settings)
        r.stage("README.md", text)
        if license:
            r.stage("LICENSE", "MIT\n")
        return r

    def test_a_good_readme_passes(self):
        r = self.readme(GOOD_README)
        self.assertPasses(r.run("verify"))
        self.assertPasses(r.run("pre-commit"))

    def test_an_html_h1_title_passes(self):
        text = ("<h1>\n  <picture>\n    <source media=\"(prefers-color-scheme: dark)\" srcset=\"d.svg\">\n"
                "    <img src=\"l.svg\" alt=\"Name\" height=\"64\">\n  </picture>\n</h1>\n\nWhat it is.\n\n## License\n\nMIT.\n")
        self.assertPasses(self.readme(text).run("verify"))

    def test_an_h1_with_text_passes(self):
        self.assertPasses(self.readme("<h1 align=\"center\">Name</h1>\n\n## License\n\nMIT.\n").run("verify"))

    def test_an_h1_without_a_name_fails(self):
        cases = {
            "image-without-alt": "<h1>\n  <img src=\"l.svg\" height=\"64\">\n</h1>\n\n## License\n\nMIT.\n",
            "image-with-empty-alt": "<h1><img src=\"l.svg\" alt=\"\"></h1>\n\n## License\n\nMIT.\n",
            "empty": "<h1></h1>\n\n## License\n\nMIT.\n",
            "unclosed": "<h1>Name\n\n## License\n\nMIT.\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                proc = self.readme(text).run("verify")
                self.assertBlocks(proc, "FAIL readme-shape: README.md:1")
                self.assertIn("logo image with the name as its alt text", proc.stderr)

    def test_no_readme_passes(self):
        self.assertPasses(self.repo().run("verify"))

    def test_front_matter_and_fenced_rules_pass(self):
        r = self.readme("---\ntitle: x\n---\n# Name\n\n~~~\n***\n~~~\n\n## License\n\nMIT.\n")
        self.assertPasses(r.run("verify"))

    def test_no_license_file_needs_no_license_section(self):
        self.assertPasses(self.readme("# Name\n\n## Install\n\nRun it.\n", license=False).run("verify"))

    def test_each_finding_fails(self):
        cases = {
            "title": ("Name\n\n## License\n\nMIT.\n", "README.md:1 (the first line must be"),
            "badge": ("# Name\n\n![ci](https://img.shields.io/x.svg)\n\n## License\n\nMIT.\n", "README.md:3 (badge image"),
            "badge-path": ("# Name\n\n[![ci](https://x.example/actions/badge.svg)](https://x.example)\n\n## License\n\nMIT.\n", "README.md:3 (badge image"),
            "badge-html": ("# Name\n\n<img src=\"https://img.shields.io/x.svg\">\n\n## License\n\nMIT.\n", "README.md:3 (badge image"),
            "rule": ("# Name\n\n---\n\n## License\n\nMIT.\n", "README.md:3 (horizontal rule"),
            "rule-stars": ("# Name\n\n* * *\n\n## License\n\nMIT.\n", "README.md:3 (horizontal rule"),
            "length": ("# Name\n" + "line\n" * 100 + "\n## License\n\nMIT.\n", "over the limit of 100"),
            "license-last": ("# Name\n\n## License\n\nMIT.\n\n## Install\n\nRun it.\n", "README.md:7 (the last"),
            "no-sections": ("# Name\n\nText.\n", "must end with a \"## License\" section"),
        }
        for name, (text, message) in cases.items():
            with self.subTest(name=name):
                r = self.readme(text)
                proc = r.run("verify")
                self.assertBlocks(proc, "FAIL readme-shape: README.md")
                self.assertIn(message, proc.stderr)

    def test_the_limit_setting_moves_the_limit(self):
        text = "# Name\n" + "line\n" * 120 + "\n## License\n\nMIT.\n"
        self.assertPasses(self.readme(text, settings={"readme_max_lines": 130}).run("verify"))
        self.assertBlocks(self.readme(text, settings={"readme_max_lines": 50}).run("verify"), "over the limit of 50")

    def test_a_bad_limit_setting_is_an_error(self):
        r = self.readme(GOOD_README, settings={"readme_max_lines": "many"})
        self.assertErrors(r.run("verify"), "readme_max_lines")


HOOKS = "- `scripts/install-hooks.sh` once after cloning; it installs the pinned betterleaks and Vale."
GATE = "- `./scripts/verify_commit.sh` is the full gate: run it before a push."
GOOD_AGENTS = "# AGENTS.md\n\nWhat this is.\n\n## Commands\n\n%s\n%s\n\n## Rules\n\n- One rule.\n" % (HOOKS, GATE)


class AgentsShapeTests(Base):
    CHECK = "agents-shape"

    def agents(self, text, allow=None):
        r = self.repo(settings_extra={"allow": allow} if allow else None)
        r.stage("AGENTS.md", text)
        return r

    def blocked_once(self, r, text, message):
        r.stage("AGENTS.md", text)
        proc = r.run("pre-commit")
        self.assertBlocks(proc, "FAIL agents-shape: AGENTS.md:")
        self.assertIn(message, proc.stderr)
        self.assertIn("\n1 finding(s)", proc.stderr)

    def entry(self, rule):
        return {"rule": rule, "path": "AGENTS.md", "reason": "its own layout"}

    def test_each_fault_fails_alone(self):
        def swap(old, new):
            self.assertIn(old, GOOD_AGENTS)
            return GOOD_AGENTS.replace(old, new, 1)
        cases = {
            "title": (swap("# AGENTS.md", "# Agents"), "AGENTS.md:1 (the first line must be"),
            "no-paragraph": (swap("What this is.\n\n", ""), "exactly one paragraph before the first section, saying what the repository is, not 0"),
            "two-paragraphs": (swap("What this is.\n", "What this is.\n\nMore.\n"), "not 2"),
            "order": (swap("## Commands", "## Rules\n\n- A.\n\n## Commands").replace("\n## Rules\n\n- One rule.\n", ""), "first two sections"),
            "no-rules": (swap("\n## Rules\n\n- One rule.\n", ""), "first two sections"),
            "hooks-line": (swap(HOOKS, "- Run the hooks script."), "AGENTS.md:7 (the first line under Commands"),
            "gate-line": (swap(GATE, "- `make test` is the full gate."), "AGENTS.md:8 (the second line under Commands"),
            "gate-not-full": (swap(GATE, "- `./scripts/verify_commit.sh` is the quick gate."), "second line under Commands"),
            "no-second-line": (swap(GATE + "\n", ""), "second line under Commands"),
            "length": (GOOD_AGENTS + "- x\n" * 49, "AGENTS.md:61 (AGENTS.md has 61 lines"),
        }
        r = self.repo()
        for name, (text, message) in cases.items():
            with self.subTest(name=name):
                self.blocked_once(r, text, message)
        self.assertBlocks(r.run("verify"), "FAIL agents-shape")  # the other mode runs the same function

    def test_an_extra_section_is_named(self):
        r = self.repo()
        self.blocked_once(r, GOOD_AGENTS + "\n## Structure\n\nx\n", "allow the rule agents-section:Structure")
        self.blocked_once(r, GOOD_AGENTS + "\n## Rules\n\nx\n", "allow the rule agents-section:Rules")

    def test_good_forms_pass(self):
        cases = {
            "plain": GOOD_AGENTS,
            "wrapper": GOOD_AGENTS.replace(GATE, "- `make verify` (`scripts/verify_commit.sh`) is the full gate."),
            "sixty-lines": GOOD_AGENTS + "- x\n" * 48,
            "crlf": GOOD_AGENTS.replace("\n", "\r\n"),
            "fenced-heading": GOOD_AGENTS + "\n```\n## Not a section\n```\n",
            "subsection": GOOD_AGENTS + "\n### Detail\n\nx\n",
        }
        r = self.repo()
        for name, text in cases.items():
            with self.subTest(name=name):
                r.stage("AGENTS.md", text)
                self.assertPasses(r.run("pre-commit"))
        self.assertPasses(r.run("verify"))

    def test_no_agents_file_passes(self):
        r = self.repo()
        r.stage("docs/AGENTS.md", "anything\n")  # only the root file has the shape
        self.assertPasses(r.run("verify"))

    def test_the_staged_file_is_what_counts(self):
        r = self.agents("# Agents\n")
        r.write("AGENTS.md", GOOD_AGENTS)
        self.assertBlocks(r.run("verify"), "FAIL agents-shape")
        r = self.agents(GOOD_AGENTS)
        r.write("AGENTS.md", "# Agents\n")
        self.assertPasses(r.run("verify"))

    def test_an_allowed_extra_section_passes(self):
        r = self.agents(GOOD_AGENTS + "\n## Font work\n\nx\n", [self.entry("agents-section:Font work")])
        self.assertPasses(r.run("verify"))

    def test_a_section_entry_silences_only_its_section(self):
        text = GOOD_AGENTS.replace("# AGENTS.md", "# Agents") + "\n## Stack\n\nx\n\n## Targets\n\ny\n"
        proc = self.agents(text, [self.entry("agents-section:Stack")]).run("verify")
        self.assertBlocks(proc, "agents-section:Targets")
        self.assertIn("first line must be", proc.stderr)
        self.assertNotIn("agents-section:Stack", proc.stderr)
        proc = self.agents(GOOD_AGENTS + "\n## Stack\n\nx\n", [self.entry("agents-section:Stak")]).run("verify")
        self.assertBlocks(proc, "agents-section:Stack")

    def test_the_check_entry_silences_every_fault(self):
        text = "Notes\n\n## Stack\n\nx\n\n## Commands\n\n- y\n" + "z\n" * 70
        self.assertBlocks(self.agents(text).run("verify"), "FAIL agents-shape")
        self.assertPasses(self.agents(text, [self.entry("agents-shape")]).run("verify"))


GOOD_ROADMAP = "# Roadmap\n\n## Active\n\n- Build a thing.\n\n## Waiting\n\n- One item. Watch: the weekly task.\n- Another\n  item.\n  - Detail. Watch: the test for it.\n\n## Icebox\n\n- An idea.\n"


class RoadmapWatchTests(Base):
    CHECK = "roadmap-watch"

    def blocked(self, r, text, *lines):
        r.stage("ROADMAP.md", text)
        proc = r.run("pre-commit")
        self.assertBlocks(proc, "FAIL roadmap-watch: ROADMAP.md:")
        for line in lines:
            self.assertIn("ROADMAP.md:%d (a waiting item must name" % line, proc.stderr)
        self.assertIn("\n%d finding(s)" % len(lines), proc.stderr)

    def test_an_item_without_a_watch_fails(self):
        def swap(old, new):
            self.assertIn(old, GOOD_ROADMAP)
            return GOOD_ROADMAP.replace(old, new, 1)
        cases = {
            "first": (swap(" Watch: the weekly task.", ""), 9),
            "second": (swap(" Watch: the test for it.", ""), 10),
            "both": (swap(" Watch: the weekly task.", "").replace(" Watch: the test for it.", ""), 9, 10),
            "empty": (swap("Watch: the weekly task.", "Watch:"), 9),
            "other-words": (swap("Watch: the weekly task.", "The weekly task watches it."), 9),
            "in-a-fence": (swap(" Watch: the weekly task.", "\n  ```\n  Watch: the weekly task.\n  ```"), 9),
            "longer-heading": (swap("## Waiting", "## Waiting for others").replace(" Watch: the weekly task.", ""), 9),
            "star-bullet": (swap("- One item. Watch: the weekly task.", "* One item."), 9),
        }
        r = self.repo()
        for name, (text, *lines) in cases.items():
            with self.subTest(name=name):
                self.blocked(r, text, *lines)
        self.assertBlocks(r.run("verify"), "FAIL roadmap-watch")  # the other mode runs the same function

    def test_good_forms_pass(self):
        cases = {
            "plain": GOOD_ROADMAP,
            "crlf": GOOD_ROADMAP.replace("\n", "\r\n"),
            "no-waiting": "# Roadmap\n\n## Active\n\n- Build a thing.\n",
            "waiting-is-empty": "# Roadmap\n\n## Waiting\n\n## Icebox\n\n- An idea.\n",
        }
        r = self.repo()
        for name, text in cases.items():
            with self.subTest(name=name):
                r.stage("ROADMAP.md", text)
                self.assertPasses(r.run("pre-commit"))
        self.assertPasses(r.run("verify"))

    def test_only_the_staged_root_file_counts(self):
        bad = GOOD_ROADMAP.replace(" Watch: the weekly task.", "")
        r = self.repo()
        r.stage("docs/ROADMAP.md", bad)
        self.assertPasses(r.run("verify"))
        r.stage("ROADMAP.md", bad)
        r.write("ROADMAP.md", GOOD_ROADMAP)
        self.assertBlocks(r.run("verify"), "FAIL roadmap-watch")

    def test_an_allow_entry_silences_it(self):
        r = self.repo(settings_extra={"allow": [{"rule": "roadmap-watch", "path": "ROADMAP.md", "reason": "keeps its own form"}]})
        r.stage("ROADMAP.md", GOOD_ROADMAP.replace(" Watch: the weekly task.", ""))
        self.assertPasses(r.run("verify"))


def decision_row(n):
    return "| [%03d](%03d-decision-%d.md) | Decision %d | Active |" % (n, n, n, n)


class DecisionLayoutTests(Base):
    CHECK = "adr-format"

    def decisions(self, count):
        r = self.repo()
        for n in range(1, count + 1):
            r.stage("docs/decisions/%03d-decision-%d.md" % (n, n), record(n))
        r.stage("docs/decisions/README.md", "# Index\n\n" + "\n".join(decision_row(n) for n in range(1, count + 1)) + "\n")
        return r

    def assertBoth(self, r, text):
        self.assertBlocks(r.run("verify"), text)
        self.assertBlocks(r.run("pre-commit"), text)

    def test_a_clean_repository_passes(self):
        r = self.decisions(3)
        r.stage("NOTES.md", "See D-002, [D-001](docs/decisions/001-decision-1.md), SSD-500, D-12 and ADR-0009.\n")
        self.assertPasses(r.run("verify"))
        self.assertPasses(r.run("pre-commit"))

    def test_the_record_shape_is_the_same(self):
        r = self.decisions(1)
        r.stage("docs/decisions/001-decision-1.md", record(1, status="Accepted"))
        self.assertBoth(r, "Status: Active · YYYY-MM-DD")

    def test_a_four_digit_file_name_fails(self):
        r = self.decisions(1)
        r.stage("docs/decisions/0002-other.md", record(2))
        self.assertBoth(r, "file name must be NNN-title.md")

    def test_a_record_missing_from_the_index_fails(self):
        r = self.decisions(2)
        r.stage("docs/decisions/README.md", "# Index\n\n" + decision_row(1) + "\n")
        self.assertBoth(r, "D-002 is missing from the index")

    def test_an_exempt_record_keeps_its_old_format(self):
        r = self.decisions(1)
        r.stage("docs/decisions/001-decision-1.md", "# Decision 1\n\nFree text.\n")
        self.assertBoth(r, "headings")
        r.settings(adr_exempt=["001"])
        self.assertPasses(r.run("verify"))

    def test_both_folders_fail(self):
        r = self.decisions(1)
        r.stage("docs/adr/0002-old.md", record(2))
        self.assertBoth(r, "FAIL adr-format: docs/adr (decision records are in both docs/adr/ and docs/decisions/: finish the move")
        self.assertBoth(r, "FAIL adr-cites: docs/adr (decision records are in both")


class DecisionCiteTests(Base):
    CHECK = "adr-cites"
    decisions = DecisionLayoutTests.decisions

    def test_a_citation_of_a_missing_record_fails(self):
        r = self.decisions(2)
        r.stage("src/main.swift", "// per D-012\n")
        self.assertBlocks(r.run("verify"), "FAIL adr-cites: src/main.swift:1 (D-012 has no decision record in docs/decisions)")
        self.assertBlocks(r.run("pre-commit"), "D-012 has no decision record")

    def test_a_file_name_with_a_line_break_hides_no_citation(self):
        r = self.decisions(2)
        r.stage("odd\nname.txt", "fine D-001\nper D-012\n")
        self.assertBlocks(r.run("pre-commit"), "FAIL adr-cites: odd\nname.txt:2 (D-012 has no decision record")

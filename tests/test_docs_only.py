import os

from support import Base

CONF = {"paths": ["*.md"], "except": ["platforms/*", "docs/DESIGN.md"]}


class DocsOnlyTests(Base):
    CHECK = "docs-only"

    def proj(self, conf=CONF):
        r = self.repo(commit_first=False, settings_extra={"docs_only": conf} if conf is not None else None)
        r.write("README.md", "a\n")
        r.write("src/a.swift", "let a = 1\n")
        r.write("docs/DESIGN.md", "d\n")
        r.write("src/X.docc/X.md", "x\n")
        r.write("sub/README.md", "s\n")
        r.git("add", "-A")
        r.commit("chore: start")
        return r

    def mode(self, r, env=None):
        e = {"CI": ""}
        e.update(env or {})
        return r.run("docs-only", env=e)

    def test_readme_only_exits_0(self):
        r = self.proj()
        r.write("README.md", "b\n")
        p = self.mode(r)
        self.assertPasses(p)
        self.assertIn("docs-only: 1 changed file, all docs", p.stdout)

    def test_code_exits_1(self):
        r = self.proj()
        r.write("src/a.swift", "let a = 2\n")
        r.write("README.md", "b\n")
        p = self.mode(r)
        self.assertBlocks(p)
        self.assertIn("code: src/a.swift", p.stdout)

    def test_more_count(self):
        r = self.proj()
        for n in "abc":
            r.write("src/%s.swift" % n, "x\n")
        self.assertIn("(and 2 more)", self.mode(r).stdout)

    def test_except_and_docc(self):
        r = self.proj()
        r.write("docs/DESIGN.md", "e\n")
        self.assertBlocks(self.mode(r))
        r2 = self.proj({"paths": ["*.md"], "except": ["*.docc/*"]})
        r2.write("src/X.docc/X.md", "y\n")
        self.assertBlocks(self.mode(r2))

    def test_no_pattern_match(self):
        r = self.proj()
        r.write("notes.txt", "n\n")
        self.assertBlocks(self.mode(r))

    def test_basename_only_does_not_match(self):
        r = self.proj({"paths": ["README.md"]})
        r.write("sub/README.md", "t\n")
        self.assertBlocks(self.mode(r))
        r.git("checkout", "--", "sub/README.md")
        r.write("README.md", "t\n")
        self.assertPasses(self.mode(r))

    def test_untracked_code_beside_docs(self):
        r = self.proj()
        r.write("README.md", "b\n")
        r.write("src/new.swift", "x\n")
        self.assertBlocks(self.mode(r))

    def test_ignored_untracked_is_skipped(self):
        r = self.proj()
        r.write("README.md", "b\n")
        r.write("secret.key", "x\n")
        self.assertPasses(self.mode(r))

    def test_unstaged_code_beside_staged_doc(self):
        r = self.proj()
        r.stage("README.md", "b\n")
        r.write("src/a.swift", "let a = 3\n")
        self.assertBlocks(self.mode(r))

    def test_code_staged_and_set_back_on_disk(self):
        r = self.proj()
        r.write("README.md", "b\n")
        r.stage("src/a.swift", "let a = 2\n")
        r.write("src/a.swift", "let a = 1\n")
        p = self.mode(r)
        self.assertBlocks(p)
        self.assertIn("code: src/a.swift", p.stdout)

    def test_staged_only_and_unstaged_only(self):
        r = self.proj()
        r.stage("README.md", "b\n")
        self.assertPasses(self.mode(r))
        r2 = self.proj()
        r2.write("README.md", "b\n")
        self.assertPasses(self.mode(r2))

    def test_rename_code_to_docs(self):
        r = self.proj()
        r.git("mv", "src/a.swift", "docs/a.md")
        self.assertBlocks(self.mode(r))

    def test_deleted_code(self):
        r = self.proj()
        os.remove(r.path("src/a.swift"))
        self.assertBlocks(self.mode(r))

    def test_empty_change_set(self):
        self.assertBlocks(self.mode(self.proj()))

    def test_ci_set(self):
        r = self.proj()
        r.write("README.md", "b\n")
        self.assertBlocks(self.mode(r, env={"CI": "1"}))

    def test_no_setting(self):
        r = self.proj(None)
        r.write("README.md", "b\n")
        p = self.mode(r)
        self.assertBlocks(p)
        self.assertIn("no docs_only setting", p.stdout)

    def test_no_commits_yet(self):
        r = self.repo(settings_extra={"docs_only": CONF})
        r.write("README.md", "a\n")
        r.git("add", "README.md")
        self.assertBlocks(self.mode(r))

    def test_bad_settings_exit_2(self):
        for bad in ("x", [], {}, {"paths": []}, {"paths": ["*"]}, {"paths": [""]}, {"paths": "*.md"},
                    {"paths": ["*.md"], "except": "x"}, {"paths": ["*.md"], "except": [""]},
                    {"paths": ["*.md"], "other": 1}):
            r = self.proj(bad)
            r.write("README.md", "b\n")
            self.assertErrors(self.mode(r))


class DocsOnlySinceTests(Base):
    CHECK = "docs-only"

    def proj(self, conf=CONF):
        r = self.repo(commit_first=False, settings_extra={"docs_only": conf} if conf is not None else None)
        r.write("README.md", "a\n")
        r.write("src/a.swift", "let a = 1\n")
        r.git("add", "-A")
        r.commit("chore: start")
        r.base = r.git("rev-parse", "HEAD").stdout.strip()
        return r

    def since(self, r, *args, env=None):
        e = {"CI": ""}
        e.update(env or {})
        return r.run("docs-only", "--since", r.base, *args, env=e)

    def commit_file(self, r, rel, text, msg):
        r.write(rel, text)
        r.git("add", "-A")
        r.commit(msg)

    def test_all_docs(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: one")
        self.commit_file(r, "NOTES.md", "n\n", "docs: two")
        p = self.since(r)
        self.assertPasses(p)
        self.assertIn("docs-only: 2 commits in %s..HEAD, all docs" % r.base, p.stdout)
        lines = p.stdout.splitlines()
        self.assertTrue(lines[0].endswith(" docs  docs: one"), lines[0])
        self.assertTrue(lines[1].endswith(" docs  docs: two"), lines[1])

    def test_one_code_commit_among_docs(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: one")
        self.commit_file(r, "src/a.swift", "let a = 2\n", "feat: code")
        self.commit_file(r, "src/b.swift", "x\n", "feat: more")
        self.commit_file(r, "NOTES.md", "n\n", "docs: two")
        p = self.since(r)
        self.assertBlocks(p)
        lines = p.stdout.splitlines()
        self.assertIn(" docs  docs: one", lines[0])
        self.assertIn(" code  feat: code  [src/a.swift]", lines[1])
        self.assertIn(" code  feat: more  [src/b.swift]", lines[2])
        self.assertIn(" docs  docs: two", lines[3])
        self.assertIn("code: 2 of 4 commits in", lines[4])
        self.assertEqual(len(lines), 5)

    def test_only_the_last_commit_is_not_the_verdict(self):
        r = self.proj()
        self.commit_file(r, "src/a.swift", "let a = 2\n", "feat: code")
        self.commit_file(r, "README.md", "b\n", "docs: after")
        self.assertBlocks(self.since(r))

    def test_more_count_and_sorted_first_file(self):
        r = self.proj()
        for n in "cba":
            r.write("src/%s.swift" % n, "x\n")
        r.git("add", "-A")
        r.commit("feat: three")
        self.assertIn("[src/a.swift (and 2 more)]", self.since(r).stdout)

    def test_except_file_only(self):
        r = self.proj()
        self.commit_file(r, "docs/DESIGN.md", "d\n", "docs: design")
        p = self.since(r)
        self.assertBlocks(p)
        self.assertIn(" code  docs: design  [docs/DESIGN.md (docs_only.except)]", p.stdout)
        self.assertIn("kept out by docs_only.except: docs/DESIGN.md (no other code)", p.stdout)

    def test_except_file_plus_other_code(self):
        r = self.proj()
        self.commit_file(r, "docs/DESIGN.md", "d\n", "docs: design")
        self.commit_file(r, "src/a.swift", "let a = 2\n", "feat: code")
        p = self.since(r)
        self.assertBlocks(p)
        self.assertIn("kept out by docs_only.except: docs/DESIGN.md\n", p.stdout)
        self.assertNotIn("no other code", p.stdout)

    def test_merge_of_a_code_branch(self):
        r = self.proj()
        r.git("checkout", "-q", "-b", "side")
        self.commit_file(r, "src/side.swift", "s\n", "feat: side")
        r.git("checkout", "-q", "-")
        self.commit_file(r, "README.md", "b\n", "docs: main")
        r.git("merge", "--no-ff", "-q", "-m", "merge: side", "side")
        p = self.since(r)
        self.assertBlocks(p)
        self.assertIn(" code  merge: side  [src/side.swift]", p.stdout)
        self.assertIn("code: 2 of 3 commits", p.stdout)

    def test_rename_from_doc_to_code(self):
        r = self.proj()
        r.git("mv", "README.md", "src/readme.swift")
        r.git("commit", "-q", "-m", "refactor: move")
        p = self.since(r)
        self.assertBlocks(p)
        self.assertIn("[src/readme.swift]", p.stdout)

    def test_rename_from_code_to_doc(self):
        r = self.proj()
        r.git("mv", "src/a.swift", "a.md")
        r.git("commit", "-q", "-m", "refactor: move")
        p = self.since(r)
        self.assertBlocks(p)
        self.assertIn("[src/a.swift]", p.stdout)

    def test_deleted_code(self):
        r = self.proj()
        r.git("rm", "-q", "src/a.swift")
        r.git("commit", "-q", "-m", "chore: drop")
        self.assertBlocks(self.since(r))

    def test_empty_commit_is_docs(self):
        r = self.proj()
        r.git("commit", "-q", "--allow-empty", "-m", "chore: nothing")
        self.assertPasses(self.since(r))

    def test_empty_range_exits_1(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: one")
        p = r.run("docs-only", "--since", "HEAD", env={"CI": ""})
        self.assertBlocks(p)
        self.assertIn("code: no commits in HEAD..HEAD (nothing to judge)", p.stdout)

    def test_reversed_range_exits_1(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: one")
        p = r.run("docs-only", "--since", "HEAD", "--against", r.base, env={"CI": ""})
        self.assertBlocks(p)
        self.assertIn("nothing to judge", p.stdout)

    def test_bad_ref_exits_2(self):
        r = self.proj()
        self.assertErrors(r.run("docs-only", "--since", "nosuchref", env={"CI": ""}))
        self.assertErrors(self.since(r, "--against", "nosuchref"))
        self.assertErrors(r.run("docs-only", "--since", "HEAD:README.md", env={"CI": ""}))  # a blob, not a commit

    def test_against_other_tip(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: one")
        mid = r.git("rev-parse", "HEAD").stdout.strip()
        self.commit_file(r, "src/a.swift", "let a = 2\n", "feat: code")
        self.assertPasses(self.since(r, "--against", mid))
        self.assertBlocks(self.since(r))

    def test_ci_set(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: one")
        self.assertBlocks(self.since(r, env={"CI": "1"}))

    def test_no_setting(self):
        r = self.proj(None)
        self.commit_file(r, "README.md", "b\n", "docs: one")
        p = self.since(r)
        self.assertBlocks(p)
        self.assertIn("no docs_only setting", p.stdout)

    def test_root_commit_is_judged(self):
        r = self.proj()
        r.git("checkout", "-q", "--orphan", "other")
        r.write("src/new.swift", "n\n")
        r.git("add", "-A")
        r.commit("feat: root")
        p = r.run("docs-only", "--since", r.base, env={"CI": ""})
        self.assertBlocks(p)
        self.assertIn(" code  feat: root  [", p.stdout)

    def test_root_commit_of_docs_only_passes(self):
        r = self.proj()
        r.git("checkout", "-q", "--orphan", "other")
        with open(r.path(".commit-checks.json")) as fh:
            conf = fh.read()
        r.git("rm", "-rfq", ".")
        r.write(".commit-checks.json", conf)  # the list is read from the working tree; left untracked
        r.write("README.md", "n\n")
        r.git("add", "README.md")
        r.git("commit", "-q", "-m", "docs: root")
        self.assertPasses(r.run("docs-only", "--since", r.base, env={"CI": ""}))

    def test_argument_errors_exit_2(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: one")
        for args in (["--against", "HEAD"], ["--since"], ["--since", "--against", "HEAD"], ["--since", r.base, "--against"],
                     ["--since", r.base, "--since", r.base], ["--since", r.base, "--against", "HEAD", "--against", "HEAD"],
                     ["--since", r.base, "--bogus"], ["--bogus"], ["HEAD"], ["--since", ""]):
            self.assertErrors(r.run("docs-only", *args, env={"CI": ""}), None)

    def test_plain_mode_unchanged(self):
        r = self.proj()
        self.commit_file(r, "README.md", "b\n", "docs: one")
        r.write("README.md", "c\n")
        p = r.run("docs-only", env={"CI": ""})
        self.assertPasses(p)
        self.assertEqual(p.stdout, "docs-only: 1 changed file, all docs\n")

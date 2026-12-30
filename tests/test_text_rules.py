import os
import shutil
import subprocess
import sys
import tempfile

from support import Base, conflict_marker, email, env_for, fake_keys, fake_scanner, fake_tools_dir, home_path


class HomePathTests(Base):
    CHECK = "home-paths"

    def test_home_paths_are_blocked(self):
        for text in (home_path("bob"), "/hom" + "e/alice/x", "see ~/Develop" + "er/thing", "/Use" + "rs/Åsa-1/x/"):
            with self.subTest(text=text):
                r = self.repo()
                r.stage("a.md", "path: %s\n" % text)
                self.assertBlocks(r.run("pre-commit"), "FAIL home-paths: a.md")
                self.assertBlocks(r.run("verify"), "FAIL home-paths")

    def test_home_path_in_a_commit_message_is_blocked(self):
        r = self.repo()
        r.write("MSG", "fix: moved %s\n" % home_path())
        self.assertBlocks(r.run("commit-msg", r.path("MSG")), "home-paths")

    SCISSORS = "# ------------------------ >8 ------------------------\n"

    def test_the_diff_that_git_commit_verbose_shows_is_not_the_message(self):
        """Git cuts it off itself, after the hook has run; the staged text is the pre-commit hook's to check."""
        diff = "# Do not modify or remove the line above.\n# Everything below it will be ignored.\ndiff --git a/a.md b/a.md\n-path: %s\n" % home_path()
        r = self.repo()
        r.write("MSG", "docs: drop the path\n" + self.SCISSORS + diff)
        self.assertPasses(r.run("commit-msg", r.path("MSG")))
        r.write("MSG", "docs: drop %s\n" % home_path() + self.SCISSORS + diff)
        self.assertBlocks(r.run("commit-msg", r.path("MSG")), "home-paths")
        r.write("MSG", "docs: a line that is not Git's own\n\n" + self.SCISSORS + "path: %s\n" % home_path())
        self.assertBlocks(r.run("commit-msg", r.path("MSG")), "home-paths")

    def test_placeholders_and_ci_paths_pass(self):
        r = self.repo()
        r.stage("a.md", "/Use" + "rs/runner/work and /hom" + "e/runner/x and /Use" + "rs/name/x and a Users folder\n")
        self.assertPasses(r.run("pre-commit"))
        self.assertPasses(r.run("verify"))

    def test_a_moved_file_is_scanned_under_its_new_path(self):
        r = self.repo(settings_extra={"allow": [{"rule": "home-paths", "path": "old.md", "reason": "an example path"}]})
        r.stage("old.md", "path: %s\nmore\nlines\n" % home_path())
        self.assertPasses(r.run("pre-commit"))
        r.commit()
        r.git("mv", "old.md", "new.md")
        self.assertBlocks(r.run("pre-commit"), "FAIL home-paths: new.md:1")

    def test_a_home_path_only_in_a_removed_line_passes(self):
        r = self.repo()
        r.stage("a.md", "path: %s\n" % home_path())
        r.commit()
        r.stage("a.md", "clean\n")
        self.assertPasses(r.run("pre-commit"))


class EmailTests(Base):
    CHECK = "emails"

    def test_personal_addresses_are_blocked(self):
        for addr in (email(), email("first.last+tag", "company.co.uk"), email("x", "icloud.com")):
            with self.subTest(addr=addr):
                r = self.repo()
                r.stage("a.md", "contact %s now\n" % addr)
                self.assertBlocks(r.run("pre-commit"), "FAIL emails: a.md")
                self.assertBlocks(r.run("verify"), "FAIL emails")

    def test_email_in_a_commit_message_is_blocked(self):
        r = self.repo()
        r.write("MSG", "fix: thanks %s\n" % email())
        self.assertBlocks(r.run("commit-msg", r.path("MSG")), "emails")

    def test_allowed_forms_pass(self):
        r = self.repo()
        r.stage("a.md", "\n".join([
            email("1+x", "users.noreply.github.com"), email("noreply", "anthropic.com"),
            email("me", "example.com"), email("a", "example.test"), "git" + "@github.com:owner/repo.git", "icon" + "@2x.png", email("t", "mail.invalid"), email("t", "host.test"), ""]))
        self.assertPasses(r.run("pre-commit"))
        self.assertPasses(r.run("verify"))

    def test_the_repository_can_allow_its_own_domain(self):
        r = self.repo()
        r.stage("a.md", "mail %s\n" % email("hello", "bookclub.se"))
        self.assertBlocks(r.run("verify"))
        r.settings(allow=[{"rule": "emails", "path": "a.md", "reason": "the club's public address"}])
        self.assertPasses(r.run("verify"))


class PrivateNameTests(Base):
    CHECK = "private-names"

    def test_names_are_blocked_in_files_and_messages(self):
        r = self.repo(visibility="public")
        r.stage("a.md", "the Zebra" + "foo project\n")
        self.assertBlocks(r.run("pre-commit", use_names=True), "FAIL private-names: a.md")
        self.assertBlocks(r.run("verify", use_names=True), "FAIL private-names")
        r.write("MSG", "feat: add quux" + "BAR\n")
        self.assertBlocks(r.run("commit-msg", r.path("MSG"), use_names=True), "private-names")

    def test_a_name_in_a_file_name_is_blocked(self):
        name = "docs/Zebra" + "foo/notes.md"
        r = self.repo(visibility="public", commit_first=True)
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage(name, "fine\n")
        for mode in ("pre-commit", "verify"):
            with self.subTest(mode=mode):
                self.assertBlocks(r.run(mode, use_names=True), "FAIL private-names: " + name)
        r.commit("feat: add notes")
        r.git("mv", name, "docs/notes.md")
        tip = r.commit("docs: rename the notes")
        self.assertPasses(r.run("verify", use_names=True))
        push = "refs/heads/%s %s refs/heads/%s %s\n"
        self.assertBlocks(r.run("pre-push", use_names=True, stdin=push % ("work", tip, "work", base)), "FAIL private-names: " + name)
        self.assertBlocks(r.run("history", use_names=True), "FAIL private-names: " + name)
        r.settings(allow=[{"path": "docs/Zebra*", "rule": "private-names", "reason": "test"}])
        self.assertPasses(r.run("pre-push", use_names=True, stdin=push % ("work", tip, "work", base)))
        private = self.repo(visibility="private")
        private.stage(name, "fine\n")
        self.assertPasses(private.run("verify", use_names=True))

    def test_a_merge_counts_for_the_file_names_it_adds_itself(self):
        r = self.repo(visibility="public", commit_first=True)
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.git("checkout", "-q", "-b", "side")
        r.stage("side.txt", "x\n")
        r.commit("feat: side")
        r.git("checkout", "-q", "main")
        r.git("merge", "-q", "--no-ff", "--no-commit", "side")
        r.stage("quux" + "bar.txt", "x\n")
        tip = r.commit("Merge branch 'side'")
        proc = r.run("pre-push", use_names=True, stdin="refs/heads/main %s refs/heads/main %s\n" % (tip, base))
        self.assertBlocks(proc, "FAIL private-names: quux" + "bar.txt")

    def test_a_name_in_a_pushed_tag_or_branch_is_blocked(self):
        r = self.repo(visibility="public", commit_first=True)
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.git("update-ref", "refs/remotes/origin/main", base)
        for ref in ("refs/tags/zebra" + "foo-1", "refs/heads/fix/Quux" + "Bar"):
            with self.subTest(ref=ref):
                line = "%s %s %s %s\n" % (ref, base, ref, "0" * 40)
                self.assertBlocks(r.run("pre-push", use_names=True, stdin=line), "FAIL private-names: " + ref.split("/", 2)[2])
                gone = "(delete) %s %s %s\n" % ("0" * 40, ref, base)  # taking it away is the fix
                self.assertPasses(r.run("pre-push", use_names=True, stdin=gone))
                r.git("update-ref", ref, base)
                self.assertBlocks(r.run("history", use_names=True), "FAIL private-names")
                r.git("update-ref", "-d", ref)
        self.assertPasses(r.run("pre-push", use_names=True, stdin="refs/tags/v1 %s refs/tags/v1 %s\n" % (base, "0" * 40)))

    def test_clean_text_passes_with_the_list(self):
        r = self.repo(visibility="public")
        r.stage("a.md", "an ordinary line\n")
        self.assertPasses(r.run("pre-commit", use_names=True))
        self.assertPasses(r.run("verify", use_names=True))

    def test_public_repository_without_the_list_fails(self):
        r = self.repo(visibility="public")
        r.stage("a.md", "fine\n")
        self.assertErrors(r.run("pre-commit"), "private-names list is missing")
        self.assertErrors(r.run("verify"), "private-names list is missing")

    def test_going_public_repository_without_the_list_fails(self):
        r = self.repo(visibility="going-public")
        self.assertErrors(r.run("verify"), "private-names list is missing")

    def test_public_repository_with_an_empty_list_fails(self):
        r = self.repo(visibility="public")
        with open(r.names_file, "w") as fh:
            fh.write("# only a comment\n\n")
        self.assertErrors(r.run("verify", use_names=True), "private-names list is missing")

    def test_private_repository_ignores_the_list(self):
        r = self.repo(visibility="private")
        r.stage("a.md", "the zebra" + "foo project\n")
        self.assertPasses(r.run("pre-commit", use_names=True))
        self.assertPasses(r.run("verify", use_names=True))

    def test_private_repository_without_the_list_still_passes(self):
        r = self.repo(visibility="private")
        r.stage("a.md", "fine\n")
        self.assertPasses(r.run("verify"))

    def test_the_ci_secret_supplies_the_list(self):
        r = self.repo(visibility="public")
        r.stage("a.md", "the zebra" + "foo project\n")
        proc = r.run("ci", env={"COMMIT_CHECKS_PRIVATE_NAMES": "# names\nzebra" + "foo\n"})
        self.assertBlocks(proc, "private-names")
        r2 = self.repo(visibility="public")
        r2.stage("a.md", "fine\n")
        self.assertPasses(r2.run("ci", env={"COMMIT_CHECKS_PRIVATE_NAMES": "zebra" + "foo\n"}))

    def test_a_missing_ci_secret_fails(self):
        r = self.repo(visibility="public")
        self.assertErrors(r.run("ci", env={"COMMIT_CHECKS_PRIVATE_NAMES": ""}), "private-names list is missing")

    def test_ci_output_hides_the_matched_name(self):
        r = self.repo(visibility="public")
        r.stage("a.md", "the zebra" + "foo project\n")
        proc = r.run("ci", env={"COMMIT_CHECKS_PRIVATE_NAMES": "zebra" + "foo\n"})
        self.assertNotIn("zebra" + "foo", (proc.stdout + proc.stderr).lower())

    def _refused(self, lines):
        """Every way a scan can read the list, with these lines in it. The scanner refuses the last one."""
        r = self.repo(visibility="public", commit_first=True)
        with open(r.names_file, "w") as fh:
            fh.write("\n".join(lines) + "\n")
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage("a.md", "x\n")
        r.write("MSG", "docs: x\n")
        out = [r.run("pre-commit", use_names=True), r.run("commit-msg", r.path("MSG"), use_names=True), r.run("verify", use_names=True),
               r.run("history", use_names=True), r.run("ci", env={"COMMIT_CHECKS_PRIVATE_NAMES": "\n".join(lines)})]
        out.append(r.run("pre-push", use_names=True, stdin="refs/heads/main %s refs/heads/main %s\n" % (r.commit("docs: x"), base)))
        return out

    def test_a_line_the_scanner_refuses_is_named_by_number_and_no_name_is_printed(self):
        for bad in ("(?!not)okapi" + "baz", "(okapi" + "baz", "okapi" + "baz\U0001F600"):  # a lookahead, a typo, a letter TOML cannot escape
            for proc in self._refused(["# names", "zebra" + "foo", "quux" + "bar", bad]):
                self.assertErrors(proc, "entry 3 is not a regular expression it takes")
                for name in ("zebra" + "foo", "quux" + "bar", "okapi" + "baz"):
                    self.assertNotIn(name, (proc.stdout + proc.stderr).lower())

    def test_a_list_that_is_not_utf8_is_an_error_that_quotes_nothing(self):
        r = self.repo(visibility="public")
        r.stage("a.md", "x\n")
        data = ("zebra" + "foo").encode() + b"\xe5\n"  # Latin-1
        with open(r.names_file, "wb") as fh:
            fh.write(data)
        for proc in (r.run("pre-commit", use_names=True), r.run("ci", env={"COMMIT_CHECKS_PRIVATE_NAMES": os.fsdecode(data)})):
            self.assertErrors(proc, "is not UTF-8 text")
            self.assertNotIn("Traceback", proc.stderr)
            self.assertNotIn("zebra" + "foo", proc.stdout + proc.stderr)

    def test_a_scanner_that_fails_for_another_reason_still_says_why(self):
        r = self.repo(visibility="public")
        r.stage("a.md", "x\n")
        for body, said in ((fake_scanner(stderr="WRN skipped blob over the size limit"), "unexpected: WRN skipped blob"),
                           (fake_scanner(stderr="disk full", exit_code=1), "betterleaks failed (exit 1): disk full")):
            tools = fake_tools_dir(body)
            self.addCleanup(shutil.rmtree, tools, True)
            self.assertErrors(r.run("pre-commit", use_names=True, env={"COMMIT_CHECKS_TOOLS_DIR": tools}), said)

    def test_a_broken_pattern_is_an_error(self):
        r = self.repo(visibility="public")
        r.stage("a.md", "x\n")
        self.assertErrors(r.run("verify", env={"COMMIT_CHECKS_PRIVATE_NAMES": "(unclosed\n"}))


class OwnNameTests(Base):
    """`own_name` skips the list lines that match the whole name, on every scan path, and nothing else."""
    CHECK = "private-names"
    OWN = "Zebra" + "foo"
    OTHER = "quux" + "bar"

    def going_public(self, own=None, **kw):
        return self.repo(visibility="going-public", settings_extra={"own_name": own or self.OWN}, commit_first=True, **kw)

    def each_path(self, r, text):
        """Run every path that reads the list; returns name -> process. Leaves one commit with `text` in file and message."""
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage("README.md", "# %s\n\n%s\n" % (self.OWN, text))
        r.write("MSG", "feat: start %s\n" % text)
        out = {"staged": r.run("pre-commit", use_names=True), "files": r.run("verify", use_names=True),
               "message": r.run("commit-msg", r.path("MSG"), use_names=True)}
        new = r.commit("feat: start " + text)
        out["pushed"] = r.run("pre-push", use_names=True, stdin="refs/heads/main %s refs/heads/main %s\n" % (new, base))
        out["ci"] = r.run("ci", use_names=True)
        out["history"] = r.run("history", use_names=True)
        wt = r.root + "-wt"
        r.git("worktree", "add", "-q", "-b", "side", wt)
        self.addCleanup(shutil.rmtree, wt, True)
        out["worktree"] = r.run("verify", use_names=True, cwd=wt)
        return out

    def test_the_own_name_passes_on_every_path(self):
        for path, proc in self.each_path(self.going_public(), self.OWN).items():
            with self.subTest(path=path):
                self.assertPasses(proc)

    def test_another_listed_name_still_fails_on_every_path(self):
        for path, proc in self.each_path(self.going_public(), "%s and %s" % (self.OWN, self.OTHER)).items():
            with self.subTest(path=path):
                self.assertBlocks(proc, "private-names")
                self.assertNotIn(self.OTHER, (proc.stdout + proc.stderr).lower())

    def test_a_line_that_matches_only_part_of_the_own_name_still_fails(self):
        r = self.going_public(own=self.OWN + " " + self.OTHER)  # the list has no line for this whole name
        proc = r.run("verify", use_names=True)
        self.assertErrors(proc, "matches no line")
        r2 = self.repo(visibility="going-public", commit_first=True, settings_extra={"own_name": self.OWN})
        with open(r2.names_file, "a") as fh:
            fh.write("foo\n")  # a line for another project that matches the end of the own name
        r2.stage("a.md", "the foo project\n")
        self.assertBlocks(r2.run("verify", use_names=True), "private-names")

    def test_the_name_is_matched_ignoring_case(self):
        r = self.going_public(own=self.OWN.upper())
        r.stage("a.md", "%s\n" % self.OWN.lower())
        self.assertPasses(r.run("verify", use_names=True))

    def test_a_private_repository_with_own_name_passes_and_history_still_applies(self):
        r = self.repo(visibility="private", settings_extra={"own_name": self.OWN}, commit_first=True)
        r.stage("a.md", "%s and %s\n" % (self.OWN, self.OTHER))
        self.assertPasses(r.run("verify", use_names=True))
        r.commit("feat: add %s" % self.OWN)
        self.assertBlocks(r.run("history", use_names=True), "FAIL private-names")

    def test_a_public_repository_with_own_name_is_an_error(self):
        r = self.repo(visibility="public", settings_extra={"own_name": self.OWN})
        for mode in ("verify", "pre-commit", "history"):
            with self.subTest(mode=mode):
                self.assertErrors(r.run(mode, use_names=True), "own_name is for a repository that is not public yet")

    def test_a_name_that_matches_no_line_is_an_error_on_every_path(self):
        r = self.going_public(own="Zebra" + "fo")
        r.stage("a.md", "fine\n")
        r.write("MSG", "feat: x\n")
        for args in (("pre-commit",), ("verify",), ("commit-msg", r.path("MSG")), ("ci",), ("history",)):
            with self.subTest(mode=args[0]):
                self.assertErrors(r.run(*args, use_names=True), "own_name matches no line")

    def test_a_bad_value_is_an_error(self):
        for value in ("", "   ", 5, ["x"], None, True):
            with self.subTest(value=value):
                r = self.repo(visibility="going-public", settings_extra={"own_name": value})
                self.assertErrors(r.run("verify", use_names=True), "own_name must be a non-empty string")

    def test_an_unreadable_line_is_an_error_that_does_not_quote_it(self):
        r = self.going_public()
        with open(r.names_file, "a") as fh:
            fh.write("sec" + "ret(unclosed\n")
        proc = r.run("verify", use_names=True)
        self.assertErrors(proc, "not a valid regular expression")
        self.assertNotIn("sec" + "ret", proc.stderr)

    def test_a_missing_list_is_an_error(self):
        r = self.going_public()
        self.assertErrors(r.run("verify"), "private-names list is missing")


class SecretFileTests(Base):
    CHECK = "secret-files"

    NAMES = [".env", ".env.local", ".dev.vars", ".dev.vars.production", "key.p8", "cert.p12", "a/b/server.key",
             "x.pem", "Dev.mobileprovision", "id_ed25519", "id_rsa", "GoogleService-Info.plist"]

    def test_secret_file_names_are_blocked(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                r = self.repo()
                r.stage(name, "nothing sensitive\n") if False else None
                r.write(name, "plain\n")
                r.git("add", "-f", "--", name)
                self.assertBlocks(r.run("pre-commit"), "FAIL secret-files: " + name)
                self.assertBlocks(r.run("verify"), "FAIL secret-files")

    def test_example_and_public_key_files_pass(self):
        r = self.repo()
        for name in (".env.example", ".dev.vars.example", "id_ed25519.pub", "notes.txt"):
            r.write(name, "plain\n")
        r.git("add", "-f", "--", ".env.example", ".dev.vars.example", "id_ed25519.pub", "notes.txt")
        self.assertPasses(r.run("pre-commit"))
        self.assertPasses(r.run("verify"))

    def test_a_secret_file_already_committed_fails_verify_but_not_pre_commit(self):
        r = self.repo()
        r.write("x.pem", "plain\n")
        r.git("add", "-f", "x.pem")
        r.commit()
        r.stage("other.txt", "fine\n")
        self.assertPasses(r.run("pre-commit"))
        self.assertBlocks(r.run("verify"), "x.pem")

    def test_an_allowance_covers_a_fixture(self):
        r = self.repo()
        r.settings(allow=[{"rule": "secret-files", "path": "tests/fixtures/*.pem", "reason": "empty test fixture"}])
        r.write("tests/fixtures/a.pem", "plain\n")
        r.git("add", "-f", "tests/fixtures/a.pem")
        self.assertPasses(r.run("verify"))


class ConflictMarkerTests(Base):
    CHECK = "conflict-markers"

    def test_markers_are_blocked(self):
        for c in ("<", ">"):
            with self.subTest(marker=c):
                r = self.repo()
                r.stage("a.txt", "one\n" + conflict_marker(c) + "two\n")
                self.assertBlocks(r.run("pre-commit"), "FAIL conflict-markers: a.txt")
                self.assertBlocks(r.run("verify"), "conflict-markers")

    def test_equals_rules_and_inline_text_pass(self):
        r = self.repo()
        r.stage("a.md", "Title\n=======\nBody with <<<<<<< inside a line\n")
        self.assertPasses(r.run("pre-commit"))
        self.assertPasses(r.run("verify"))

    def test_binary_files_are_skipped(self):
        r = self.repo()
        r.write("a.bin", b"\x00\x01" + conflict_marker().encode(), binary=True)
        r.git("add", "a.bin")
        self.assertPasses(r.run("verify"))


class GitignoreBaselineTests(Base):
    CHECK = "gitignore-baseline"

    def test_missing_baseline_fails(self):
        r = self.repo()
        r.write(".gitignore", "node_modules\n")
        self.assertBlocks(r.run("verify"), "does not ignore .env")
        self.assertBlocks(r.run("pre-commit"), "gitignore-baseline")

    def test_no_gitignore_at_all_fails(self):
        r = self.repo()
        os.remove(r.path(".gitignore"))
        self.assertBlocks(r.run("verify"), "gitignore-baseline")

    def test_each_missing_line_is_reported(self):
        for drop in (".env", "*.p8", "*.pem", "id_*", ".dev.vars*"):
            with self.subTest(dropped=drop):
                r = self.repo()
                with open(r.path(".gitignore")) as fh:
                    lines = [l for l in fh.read().split("\n") if l != drop]
                r.write(".gitignore", "\n".join(lines))
                self.assertBlocks(r.run("verify"), "gitignore-baseline")

    def test_full_baseline_passes(self):
        r = self.repo()
        self.assertPasses(r.run("verify"))

    def test_a_global_ignore_file_does_not_count(self):
        r = self.repo()
        r.write(".gitignore", "node_modules\n")
        g = r.root + "-global-ignore"
        with open(g, "w") as fh:
            fh.write(".env\n.env.*\n*.pem\n")
        self.addCleanup(os.remove, g)
        self.assertBlocks(r.run("verify", env={"GIT_CONFIG_GLOBAL": "/dev/null", "XDG_CONFIG_HOME": g}), "gitignore-baseline")


class AuthorEmailTests(Base):
    CHECK = "author-emails"

    def test_public_repository_blocks_a_personal_author_address(self):
        r = self.repo(visibility="public", email_addr=email())
        r.stage("a.txt", "fine\n")
        self.assertBlocks(r.run("pre-commit", use_names=True), "author-emails")

    def test_going_public_repository_blocks_a_personal_committer_address(self):
        r = self.repo(visibility="going-public")
        r.stage("a.txt", "fine\n")
        proc = r.run("pre-commit", use_names=True, env={"GIT_COMMITTER_EMAIL": email()})
        self.assertBlocks(proc, "author-emails")

    def test_noreply_addresses_pass(self):
        r = self.repo(visibility="public")
        r.stage("a.txt", "fine\n")
        self.assertPasses(r.run("pre-commit", use_names=True))

    def test_private_repository_allows_any_address(self):
        r = self.repo(visibility="private", email_addr=email())
        r.stage("a.txt", "fine\n")
        self.assertPasses(r.run("pre-commit"))

    def test_the_repository_can_allow_an_address(self):
        r = self.repo(visibility="public", email_addr=email("bot", "ci.test"), settings_extra={"email_allow": [r"@ci\.test$"]})
        r.stage("a.txt", "fine\n")
        self.assertPasses(r.run("pre-commit", use_names=True))

    def test_pushed_commits_are_checked(self):
        r = self.repo(visibility="public", commit_first=True)
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage("a.txt", "fine\n")
        r.git("-c", "user.email=" + email(), "commit", "-q", "-m", "chore: other")
        new = r.git("rev-parse", "HEAD").stdout.strip()
        proc = r.run("pre-push", use_names=True, stdin="refs/heads/main %s refs/heads/main %s\n" % (new, base))
        self.assertBlocks(proc, "author-emails")

    def test_pushed_noreply_commits_pass(self):
        r = self.repo(visibility="public", commit_first=True)
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage("a.txt", "fine\n")
        new = r.commit()
        proc = r.run("pre-push", use_names=True, stdin="refs/heads/main %s refs/heads/main %s\n" % (new, base))
        self.assertPasses(proc)

    def test_merged_commits_already_on_a_remote_pass(self):
        """A fork that merges an upstream repository: the upstream's addresses were checked, or accepted, upstream."""
        r = self.repo(visibility="public", commit_first=True)
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.git("branch", "work")
        r.git("update-ref", "refs/remotes/origin/work", base)
        r.stage("up.txt", "up\n")
        r.git("-c", "user.email=" + email(), "commit", "-q", "-m", "chore: upstream")
        r.git("update-ref", "refs/remotes/origin/main", r.git("rev-parse", "HEAD").stdout.strip())
        r.git("checkout", "-q", "work")
        r.stage("mine.txt", "mine\n")
        r.commit("feat: mine")
        r.git("merge", "-q", "--no-ff", "-m", "Merge branch 'main' into work", "main")
        new = r.git("rev-parse", "HEAD").stdout.strip()
        proc = r.run("pre-push", use_names=True, stdin="refs/heads/work %s refs/heads/work %s\n" % (new, base))
        self.assertPasses(proc)

    def _push_tag(self, r, message="release", address=None, name="v1.0.0", args=("HEAD",)):
        r.git("tag", "-a", name, "-m", message, *args, env={"GIT_COMMITTER_EMAIL": address} if address else None)
        sha = r.git("rev-parse", name).stdout.strip()
        return r.run("pre-push", use_names=True, stdin="refs/tags/%s %s refs/tags/%s %s\n" % (name, sha, name, "0" * 40))

    def test_a_pushed_tag_with_a_personal_tagger_address_fails(self):
        r = self.repo(visibility="public", commit_first=True)
        self.assertPasses(self._push_tag(r))
        self.assertBlocks(self._push_tag(r, address=email(), name="v1.0.1"), "FAIL author-emails: tag v1.0.1")
        self.assertBlocks(self._push_tag(r, name="outer", args=("v1.0.1",)), "FAIL author-emails: tag outer")  # it carries v1.0.1's object
        self.assertPasses(self._push_tag(self.repo(visibility="private", commit_first=True), address=email()))

    def test_a_tagger_address_can_be_allowed_by_tag(self):
        r = self.repo(visibility="public", commit_first=True,
                      settings_extra={"allow": [{"rule": "author-emails", "path": "tag up-*", "reason": "tags of the upstream project"}]})
        self.assertPasses(self._push_tag(r, address=email(), name="up-1"))
        self.assertBlocks(self._push_tag(r, address=email()), "FAIL author-emails: tag v1.0.0")

    def test_a_pushed_tag_message_is_scanned(self):
        for text, check in ((home_path(), "home-paths"), (email(), "emails"), ("zebra" + "foo", "private-names"), (fake_keys()["aws"], "secrets")):
            r = self.repo(visibility="public", commit_first=True)
            proc = self._push_tag(r, "release\n\nfrom %s\n" % text)
            self.assertBlocks(proc, "FAIL %s: tag messages:3" % check)
            self.assertNotIn(text, proc.stdout + proc.stderr)

    GH = "noreply@github." + "com"

    def _pr_merge(self, author="1+t@users.noreply.github.com", committer=None):
        """A commit as GitHub makes it on a web merge: the user is author, GitHub is committer."""
        r = self.repo(visibility="public", commit_first=True)
        base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage("a.txt", "fine\n")
        r.git("-c", "user.name=GitHub", "-c", "user.email=" + (committer or self.GH), "commit", "-q", "-m", "chore: merged",
              "--author=Test <%s>" % author)
        new = r.git("rev-parse", "HEAD").stdout.strip()
        return r, "refs/heads/main %s refs/heads/main %s\n" % (new, base)

    def test_github_as_committer_passes_in_range_mode(self):
        r, stdin = self._pr_merge()
        self.assertPasses(r.run("pre-push", use_names=True, stdin=stdin))

    def test_github_as_committer_passes_in_history_mode(self):
        r, _ = self._pr_merge()
        self.assertPasses(r.run("history", use_names=True))

    def test_github_as_author_fails_in_range_mode(self):
        r, stdin = self._pr_merge(author=self.GH, committer="1+t@users.noreply.github.com")
        self.assertBlocks(r.run("pre-push", use_names=True, stdin=stdin), "author-emails")

    def test_github_as_author_fails_in_history_mode(self):
        r, _ = self._pr_merge(author=self.GH)
        self.assertBlocks(r.run("history", use_names=True), "FAIL author-emails")

    def test_github_as_tagger_fails_in_history_mode(self):
        r = self.repo(visibility="public", commit_first=True)
        r.git("-c", "user.name=GitHub", "-c", "user.email=" + self.GH, "tag", "-a", "v0.1.0", "-m", "feat: first")
        self.assertBlocks(r.run("history", use_names=True), "FAIL author-emails")

    def test_look_alike_committer_addresses_fail(self):
        for bad in ("x-" + self.GH, self.GH + ".evil", "a" + self.GH, email()):
            r, stdin = self._pr_merge(committer=bad)
            self.assertBlocks(r.run("pre-push", use_names=True, stdin=stdin), "author-emails")
            self.assertBlocks(r.run("history", use_names=True), "FAIL author-emails")

    def test_a_local_committer_is_never_github(self):
        r = self.repo(visibility="public")
        r.stage("a.txt", "fine\n")
        proc = r.run("pre-commit", use_names=True, env={"GIT_COMMITTER_EMAIL": self.GH})
        self.assertBlocks(proc, "author-emails")


class HooksInstalledTests(Base):
    CHECK = "hooks-installed"

    def _install(self, r, body="exec scripts/commit-checks pre-commit\n"):
        for hook in ("pre-commit", "commit-msg", "pre-push"):
            r.write(".githooks/" + hook, "#!/bin/sh\n" + body)
            os.chmod(r.path(".githooks/" + hook), 0o755)
        r.git("config", "core.hooksPath", ".githooks")

    def test_not_installed_fails(self):
        r = self.repo()
        self.assertBlocks(r.run("verify", env={"CI": ""}), "hooks-installed")

    def test_installed_passes(self):
        r = self.repo()
        self._install(r)
        self.assertPasses(r.run("verify", env={"CI": ""}))

    def test_hooksPath_pointing_elsewhere_fails(self):
        r = self.repo()
        self._install(r)
        r.git("config", "core.hooksPath", "/dev/null")
        self.assertBlocks(r.run("verify", env={"CI": ""}), "core.hooksPath")

    def _worktree(self, r):
        r.git("-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "chore: start")
        r.git("config", "extensions.worktreeConfig", "true")
        wt = os.path.join(tempfile.mkdtemp(prefix="cc-wt-"), "wt")
        self.addCleanup(shutil.rmtree, os.path.dirname(wt), True)
        r.git("worktree", "add", "-q", "-b", "side", wt)
        return os.path.realpath(wt)

    def _in_worktree(self, r, wt, value):
        env = env_for(extra={"CI": ""})
        subprocess.run(["git", "config", "--worktree", "core.hooksPath", value], cwd=wt, check=True, env=env)
        return subprocess.run([sys.executable, "-m", "commit_checks", "verify"], cwd=wt, capture_output=True, text=True, env=env)

    def _hooked_main(self):
        r = self.repo()
        self._install(r)
        r.git("add", ".githooks")
        return r

    def test_worktree_with_the_main_checkout_hooks_path_passes(self):
        r = self._hooked_main()
        wt = self._worktree(r)
        self.assertPasses(self._in_worktree(r, wt, os.path.join(r.root, ".githooks")))

    def test_worktree_with_its_own_absolute_hooks_path_passes(self):
        r = self._hooked_main()
        wt = self._worktree(r)
        self.assertPasses(self._in_worktree(r, wt, os.path.join(wt, ".githooks")))

    def test_worktree_with_another_absolute_path_fails(self):
        r = self._hooked_main()
        wt = self._worktree(r)
        self.assertBlocks(self._in_worktree(r, wt, tempfile.gettempdir()), "core.hooksPath")

    def test_a_hook_that_does_not_call_the_package_fails(self):
        r = self.repo()
        self._install(r, body="exit 0\n")
        self.assertBlocks(r.run("verify", env={"CI": ""}), "does not call commit-checks")

    def test_a_hook_that_is_not_executable_fails(self):
        r = self.repo()
        self._install(r)
        os.chmod(r.path(".githooks/pre-push"), 0o644)
        self.assertBlocks(r.run("verify", env={"CI": ""}), "not executable")

    def test_ci_skips_the_hook_check(self):
        r = self.repo()
        self.assertPasses(r.run("ci"))

import io
import os
import shutil
import stat
import tarfile
import subprocess
import tempfile
import zipfile
from unittest import mock

from support import Base, fake_keys, fake_bin_dir, fake_vale_dir, path_with

from commit_checks import tools, vale
from commit_checks.errors import CheckError

KEYS = fake_keys()
STYLE_RULE = "extends: existence\nmessage: \"Avoid '%s'.\"\nlevel: error\nignorecase: true\ntokens:\n  - foo" + "bar\n"


def vale_repo(test, **kw):
    r = test.repo(**kw)
    r.write(".vale.ini", "StylesPath = .vale/styles\nMinAlertLevel = suggestion\n\n[*.{md,txt}]\nBasedOnStyles = Local\n")
    r.write(".vale/styles/Local/Banned.yml", STYLE_RULE)
    r.git("add", ".vale.ini")
    return r


class ValeTests(Base):
    CHECK = "vale"

    def test_a_banned_word_fails(self):
        r = vale_repo(self)
        r.stage("a.md", "This is a foo" + "bar sentence.\n")
        self.assertBlocks(r.run("verify"), "FAIL vale: a.md:1")

    def test_clean_prose_passes(self):
        r = vale_repo(self)
        r.stage("a.md", "This is fine.\n")
        self.assertPasses(r.run("verify"))

    def test_a_repository_without_a_vale_config_gets_the_house_style_on_markdown(self):
        r = self.repo()
        dash = "A word " + chr(0x2014) + " and more.\n"
        r.stage("docs/a.md", dash)
        proc = r.run("verify")
        self.assertBlocks(proc, "FAIL vale: docs/a.md:1")
        self.assertIn("HouseStyle.Dashes", proc.stderr)

    def test_a_repository_without_a_vale_config_passes_clean_markdown_and_leaves_other_files(self):
        r = self.repo()
        r.stage("a.md", "A clean sentence.\n")
        r.stage("a.txt", "A seamless sentence.\n")
        self.assertPasses(r.run("verify"))

    def test_a_config_without_a_shared_package_runs_its_own_styles(self):
        r = vale_repo(self)
        r.stage("a.md", "foo" + "bar\n")
        self.assertBlocks(r.run("verify"), "Local.Banned")

    def _old_copy(self):
        r = vale_repo(self)
        r.write(".vale.ini", "StylesPath = .vale/styles\nMinAlertLevel = error\n\n[*.md]\nBasedOnStyles = HouseStyle\n")
        r.git("add", ".vale.ini")
        r.write(".vale/styles/HouseStyle/Promotional.yml", STYLE_RULE)  # the same name as a bundled rule
        r.write(".vale/styles/HouseStyle/Removed.yml", STYLE_RULE)  # a rule the bundled set no longer has
        r.stage("a.md", "A seamless foo" + "bar.\n")
        return r, r.run("verify")

    def test_the_bundled_rules_win_over_a_same_named_rule_in_the_repository(self):
        _r, proc = self._old_copy()
        self.assertBlocks(proc, "HouseStyle.Promotional: 'seamless'")
        self.assertIn("HouseStyle.Removed", proc.stderr)  # not ours to delete

    def test_a_config_without_a_styles_path_is_an_error(self):
        r = vale_repo(self)
        r.write(".vale.ini", "[*.md]\nBasedOnStyles = HouseStyle\n")
        r.git("add", ".vale.ini")
        r.stage("a.md", "fine\n")
        self.assertErrors(r.run("verify"), "no StylesPath")

    def test_it_reads_the_staged_text_not_the_file_on_disk(self):
        r = vale_repo(self)
        r.stage("a.md", "A foo" + "bar.\n")
        r.write("a.md", "fine\n")
        self.assertBlocks(r.run("verify"), "FAIL vale: a.md:1")
        r.git("add", "a.md")
        r.write("a.md", "A foo" + "bar.\n")
        self.assertPasses(r.run("verify"))
        r.stage("b.md", "A foo" + "bar.\n")
        os.remove(r.path("b.md"))
        self.assertBlocks(r.run("verify"), "FAIL vale: b.md:1")

    def test_it_reads_the_staged_config(self):
        r = vale_repo(self)
        r.stage("a.md", "A foo" + "bar.\n")
        staged = "StylesPath = .vale/styles\nMinAlertLevel = error\n\n[*.md]\nBasedOnStyles = %s\n"
        r.stage(".vale.ini", staged % "HouseStyle")
        r.write(".vale.ini", staged % "Local")
        self.assertPasses(r.run("verify"))
        r.stage(".vale.ini", staged % "Local")
        r.write(".vale.ini", staged % "HouseStyle")
        self.assertBlocks(r.run("verify"), "Local.Banned")
        with open(r.path(".vale.ini")) as fh:
            self.assertEqual(fh.read(), staged % "HouseStyle")

    def test_every_way_to_write_the_styles_path_finds_the_repositorys_styles(self):
        r = vale_repo(self)
        r.stage("a.md", "A foo" + "bar.\n")
        odd = "my styles #1; %d"
        shutil.copytree(r.path(".vale/styles"), r.path(odd))
        for value in (".vale/styles", "./.vale/styles/", "'.vale/styles'", '".vale/styles" # here', ".vale/styles ; here", "`%s`" % odd,
                      r.path(".vale/styles")):
            with self.subTest(value=value):
                r.stage(".vale.ini", "StylesPath = %s\n\n[*.md]\nBasedOnStyles = Local\n" % value)
                self.assertBlocks(r.run("verify"), "Local.Banned")

    def test_a_linked_config_is_an_error(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        os.rename(r.path(".vale.ini"), r.path("vale.txt"))
        os.symlink(r.path("vale.txt"), r.path(".vale.ini"))
        r.git("add", ".vale.ini")
        self.assertErrors(r.run("verify"), ".vale.ini is a link")

    def test_a_link_to_a_file_left_out_is_not_read(self):
        r = vale_repo(self)
        r.stage("raw.dat", "A foo" + "bar.\n")
        os.symlink("raw.dat", r.path("a.md"))
        r.git("add", "a.md")
        self.assertPasses(r.run("verify"))

    def test_globs_and_excludes(self):
        r = vale_repo(self)
        r.stage("a.txt", "foo" + "bar\n")
        r.stage("docs/audit.md", "foo" + "bar\n")
        r.settings(vale={"globs": ["*.md"], "exclude": ["docs/*"]})
        self.assertPasses(r.run("verify"))
        r.settings(vale={"globs": ["*.md", "*.txt"], "exclude": ["docs/*"]})
        self.assertBlocks(r.run("verify"), "a.txt")

    def _with_fake_vale(self, r, body, env=None, answer=None, sync="exit 0"):
        """Run verify with a fake Vale as the pinned one; a body of None leaves Vale out of the tools folder."""
        script = None
        if body is not None:
            answer = answer or 'echo "vale version %s"' % vale.VALE_VERSION
            script = 'if [ "$1" = --version ]; then %s; exit; fi\nif [ "$1" = sync ]; then %s; fi\n%s' % (answer, sync, body)
        d = fake_vale_dir(script)
        self.addCleanup(shutil.rmtree, d, True)
        return r.run("verify", env={"COMMIT_CHECKS_TOOLS_DIR": d, **(env or {})})

    def _vale_on_path(self, r):
        """A Vale on PATH that says it is the pinned release, leaves a mark when run and passes everything."""
        d = fake_bin_dir()
        self.addCleanup(shutil.rmtree, d, True)
        p, mark = os.path.join(d, "vale"), os.path.join(d, "ran")
        with open(p, "w") as fh:
            fh.write('#!/bin/sh\ntouch "%s"\nif [ "$1" = --version ]; then echo "vale version %s"; fi\n'
                     % (mark, vale.VALE_VERSION))
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
        return path_with(d), mark

    def test_a_vale_on_path_is_never_run(self):
        r = vale_repo(self)
        r.stage("a.md", "This is a foo" + "bar sentence.\n")
        path, mark = self._vale_on_path(r)
        self.assertBlocks(r.run("verify", path=path), "FAIL vale: a.md:1")
        self.assertFalse(os.path.exists(mark))
        d = fake_vale_dir(None)  # no pinned Vale: the one on PATH still does not stand in
        self.addCleanup(shutil.rmtree, d, True)
        self.assertErrors(r.run("verify", path=path, env={"COMMIT_CHECKS_TOOLS_DIR": d}), "is not installed")
        self.assertFalse(os.path.exists(mark))

    def test_the_missing_vale_message_names_a_command_that_runs_in_the_repository(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        self.assertErrors(self._with_fake_vale(r, None), "run python3 -B -m commit_checks install-tools")
        r.write("scripts/commit-checks", "#!/bin/sh\n")
        self.assertErrors(self._with_fake_vale(r, None), "run scripts/commit-checks install-tools")

    def test_a_repository_that_turns_vale_off_needs_no_vale(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        r.settings(vale={"globs": []})
        self.assertPasses(self._with_fake_vale(r, None))

    def _contributing_repo(self):
        r = vale_repo(self)
        r.stage("CONTRIBUTING.md", "Contribute.\n")
        for hook in ("pre-commit", "commit-msg", "pre-push"):  # local runs also check the hooks
            r.write(".githooks/" + hook, "#!/bin/sh\n# commit-checks\n")
            os.chmod(r.path(".githooks/" + hook), 0o755)
        r.git("config", "core.hooksPath", ".githooks")
        return r

    def test_vale_missing_is_an_error(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        self.assertErrors(self._with_fake_vale(r, None), "vale 3.33.1 is not installed")

    def test_vale_missing_with_contributing_is_a_notice_locally_and_an_error_in_ci(self):
        r = self._contributing_repo()
        proc = self._with_fake_vale(r, None, env={"CI": ""})
        self.assertPasses(proc)
        self.assertIn("NOTICE", proc.stderr)
        self.assertErrors(self._with_fake_vale(r, None, env={"CI": "1"}), "is not installed")

    def test_a_failing_sync_is_an_error(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        self.assertErrors(self._with_fake_vale(r, "exit 0", sync="exit 1"), "vale sync failed")

    def test_a_crash_is_an_error(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        self.assertErrors(self._with_fake_vale(r, "exit 2"), "vale failed")

    def test_a_failure_with_unreadable_output_is_an_error(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        self.assertErrors(self._with_fake_vale(r, "echo nonsense; exit 1"), "no readable alerts")

    def test_another_version_is_an_error_even_with_contributing(self):
        r = self._contributing_repo()
        r.stage("a.md", "fine\n")
        # Older, and newer: a newer Vale passes text that CI then flags.
        for version, ci in (("3.4.0", ""), ("3.32.0", ""), ("4.0.0", ""), ("3.33.2", ""), ("3.32.0", "1")):
            with self.subTest(version=version, ci=ci):
                answer = 'echo "vale version %s"' % version
                self.assertErrors(self._with_fake_vale(r, "exit 0", env={"CI": ci}, answer=answer),
                                  "vale 3.33.1 is required, found %s" % version)

    def test_an_unreadable_version_is_an_error_even_with_contributing(self):
        r = self._contributing_repo()
        for answer in ("echo nonsense", "echo vale version 3.33", "echo vale version 3.33.1-rc1",
                       "echo vale version 3.33.1; false"):
            with self.subTest(answer=answer):
                self.assertErrors(self._with_fake_vale(r, "exit 0", env={"CI": ""}, answer=answer),
                                  "vale would not report its version")

    def test_a_version_timeout_is_an_error(self):
        with mock.patch.object(tools.subprocess, "run", side_effect=subprocess.TimeoutExpired("vale", 1)):
            with self.assertRaisesRegex(CheckError, "would not report its version"):
                tools._probe("/no/such/vale", tools.TOOLS["vale"])

    def test_the_pinned_version_passes(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        self.assertPasses(self._with_fake_vale(r, "exit 0"))

    def test_a_skipped_rule_warning_is_an_error(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        body = ("echo 'W101 grammar \"c\" is not installed; add it' >&2\n"
                "echo 'W101 Skipped HouseStyle.Broken, which does not compile " + "a" * 300 + "' >&2")
        proc = self._with_fake_vale(r, body)
        self.assertErrors(proc, "vale warned: W101 Skipped HouseStyle.Broken")
        self.assertNotIn("a" * 200, proc.stderr)  # the quoted line is cut

    def test_a_grammar_notice_passes_with_or_without_color(self):
        r = vale_repo(self)
        r.stage("a.md", "fine\n")
        notice = 'grammar "c" is not installed; add \'Grammars = c\' to .vale.ini'
        for lead in ("W101", "\\033[43mW101\\033[0m"):
            with self.subTest(lead=lead):
                body = "printf '%s %%s\\n' \"%s\" >&2" % (lead, notice.replace('"', '\\"'))
                self.assertPasses(self._with_fake_vale(r, body))


def make_tar(path, members, mode="w:gz"):
    with tarfile.open(path, mode) as tf:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


class ArchiveTests(Base):
    CHECK = "archive"

    def archive(self, kind, members):
        d = tempfile.mkdtemp(prefix="cc-arch-")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "pkg." + kind)
        if kind == "zip":
            with zipfile.ZipFile(path, "w") as zf:
                for n, b in members.items():
                    zf.writestr(n, b)
        else:
            make_tar(path, members)
        return path

    def test_a_secret_in_a_tarball_or_zip_fails(self):
        for kind in ("tgz", "zip"):
            with self.subTest(kind=kind):
                r = self.repo()
                a = self.archive(kind, {"package/index.js": ("k = %s\n" % KEYS["github-token"]).encode()})
                self.assertBlocks(r.run("scan-archive", a), "FAIL secrets")

    def test_home_paths_and_emails_in_an_archive_fail(self):
        r = self.repo()
        a = self.archive("tgz", {"package/a.js": ("// /Use" + "rs/bob/x and bob@gmail." + "com\n").encode()})
        proc = r.run("scan-archive", a)
        self.assertBlocks(proc, "FAIL home-paths")
        self.assertIn("FAIL emails", proc.stderr)

    def test_a_clean_archive_passes(self):
        r = self.repo()
        a = self.archive("tgz", {"package/index.js": b"console.log(1)\n", "package/README.md": b"hello\n"})
        self.assertPasses(r.run("scan-archive", a))

    def test_source_maps_and_secret_file_names_fail(self):
        r = self.repo()
        a = self.archive("zip", {"dist/app.js.map": b"{}", "config/.env": b"A=1\n", "dist/app.js": b"x\n"})
        proc = r.run("scan-archive", a)
        self.assertBlocks(proc, "FAIL source-maps")
        self.assertIn("FAIL secret-files", proc.stderr)

    def test_private_names_are_checked_for_public_repositories(self):
        r = self.repo(visibility="public")
        a = self.archive("tgz", {"package/a.md": b"the zebra" + b"foo project\n"})
        self.assertBlocks(r.run("scan-archive", a, use_names=True), "FAIL private-names")
        self.assertErrors(r.run("scan-archive", a), "private-names list is missing")
        a = self.archive("tgz", {"package/zebra" + "foo.md": b"fine\n"})
        self.assertBlocks(r.run("scan-archive", a, use_names=True), "FAIL private-names: package/zebra" + "foo.md")

    def test_path_traversal_is_an_error(self):
        r = self.repo()
        a = self.archive("tgz", {"../escape.txt": b"x\n"})
        self.assertErrors(r.run("scan-archive", a), "unsafe path")

    def test_the_own_name_passes_and_another_listed_name_fails_in_an_archive(self):
        own = "Zebra" + "foo"
        r = self.repo(visibility="going-public", settings_extra={"own_name": own})
        a = self.archive("tgz", {"package/a.md": ("the %s project\n" % own).encode()})
        self.assertPasses(r.run("scan-archive", a, use_names=True))
        b = self.archive("tgz", {"package/a.md": ("%s and quux" % own + "bar\n").encode()})
        self.assertBlocks(r.run("scan-archive", b, use_names=True), "FAIL private-names")
        bad = self.repo(visibility="going-public", settings_extra={"own_name": "Zebra" + "fo"})
        self.assertErrors(bad.run("scan-archive", a, use_names=True), "own_name matches no line")

    def test_a_non_archive_and_a_missing_file_are_errors(self):
        r = self.repo()
        r.write("plain.txt", "x\n")
        self.assertErrors(r.run("scan-archive", r.path("plain.txt")), "not a tar or zip")
        self.assertErrors(r.run("scan-archive", r.path("nope.tgz")), "archive not found")
        self.assertErrors(r.run("scan-archive"), "needs at least one file")

    def test_one_secret_among_many_files(self):
        r = self.repo()
        members = {"package/f%d.txt" % i: b"line\n" for i in range(3000)}
        members["package/deep/hit.txt"] = ("k = %s\n" % KEYS["aws"]).encode()
        a = self.archive("tgz", members)
        self.assertBlocks(r.run("scan-archive", a), "package/deep/hit.txt")


class HistoryTests(Base):
    CHECK = "history"

    def test_a_secret_added_and_removed_is_found(self):
        r = self.repo(commit_first=True)
        r.stage("a.txt", "k = %s\n" % KEYS["openai-proj"])
        r.commit("feat: add")
        r.stage("a.txt", "clean\n")
        r.commit("fix: remove")
        self.assertBlocks(r.run("history", use_names=True), "FAIL secrets")

    def test_a_clean_history_passes(self):
        r = self.repo(commit_first=True)
        r.stage("a.txt", "fine\n")
        r.commit("feat: add")
        r.git("tag", "-a", "v0.1.0", "-m", "feat: first release")
        self.assertPasses(r.run("history", use_names=True))

    def test_a_personal_author_address_in_history_is_found(self):
        r = self.repo(commit_first=True)
        r.stage("a.txt", "fine\n")
        r.git("-c", "user.email=bob@gmail." + "com", "commit", "-q", "-m", "feat: add")
        self.assertBlocks(r.run("history", use_names=True), "FAIL author-emails")

    def test_a_private_name_in_an_old_message_is_found(self):
        r = self.repo(commit_first=True)
        r.stage("a.txt", "fine\n")
        r.commit("feat: add the zebra" + "foo module")
        self.assertBlocks(r.run("history", use_names=True), "FAIL private-names")

    def test_a_private_name_in_a_tag_message_is_found(self):
        r = self.repo(commit_first=True)
        r.git("tag", "-a", "v0.1.0", "-m", "release of zebra" + "foo")
        self.assertBlocks(r.run("history", use_names=True), "FAIL private-names")

    def test_a_secret_in_a_commit_on_another_branch_is_found(self):
        r = self.repo(commit_first=True)
        r.git("checkout", "-q", "-b", "side")
        r.stage("a.txt", "k = %s\n" % KEYS["stripe-live"])
        r.commit("feat: side")
        r.git("checkout", "-q", "main")
        self.assertBlocks(r.run("history", use_names=True), "FAIL secrets")

    def test_the_own_name_passes_and_another_listed_name_fails_in_history(self):
        own = "Zebra" + "foo"
        r = self.repo(visibility="going-public", settings_extra={"own_name": own}, commit_first=True)
        r.stage("a.txt", "the %s project\n" % own)
        r.commit("feat: start %s" % own)
        r.git("tag", "-a", "v0.1.0", "-m", "release of %s" % own)
        self.assertPasses(r.run("history", use_names=True))
        r.stage("b.txt", "fine\n")
        r.commit("feat: also quux" + "bar")
        self.assertBlocks(r.run("history", use_names=True), "FAIL private-names")

    def test_a_missing_names_list_is_an_error_even_for_a_private_repository(self):
        r = self.repo(visibility="private", commit_first=True)
        self.assertErrors(r.run("history"), "private-names list is missing")

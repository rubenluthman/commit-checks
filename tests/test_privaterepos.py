"""The names of the account's private repositories. Every push puts a fake `gh` on PATH, or leaves PATH without one."""
import json
import os
import shutil
import stat
import tarfile
import tempfile
import time

from support import Base, fake_bin_dir, home_path

ZERO = "0" * 40
SECRET_REPO = "okapi" + "-lab"  # private on GitHub, and not on the list
SAYS = "names a private repository"


class Fakes(Base):
    def setUp(self):
        super().setUp()
        self.bin = tempfile.mkdtemp(prefix="cc-fakegh-")
        self.addCleanup(shutil.rmtree, self.bin, True)
        self.path = self.bin + os.pathsep + os.environ["PATH"]
        self.answer(("own/proj", False), ("own/" + SECRET_REPO, True), ("own/shown", False))

    def gh(self, body):
        script = os.path.join(self.bin, "gh")
        with open(script, "w") as fh:
            fh.write('#!/bin/sh\necho "$@" >> "%s/calls"\n%s\n' % (self.bin, body))
        os.chmod(script, 0o755)

    def answer(self, *repositories):
        with open(os.path.join(self.bin, "answer"), "w") as fh:
            json.dump([{"nameWithOwner": name, "isPrivate": private} for name, private in repositories], fh)
        self.gh('[ "$1 $2 $GH_HOST" = "repo list github.com" ] && cat "%s/answer" || echo "[]"' % self.bin)

    def calls(self):
        try:
            with open(os.path.join(self.bin, "calls")) as fh:
                return [line for line in fh.read().splitlines() if line.startswith("repo list ")]
        except FileNotFoundError:
            return []

    def proj(self, text="fine", message="feat: add a", visibility="public", origin="https://github.com/own/proj.git", **kw):
        r = self.repo(visibility=visibility, commit_first=True, **kw)
        for ending in ("-github.json", "-allowed", "-published"):
            self.addCleanup(lambda path: os.path.exists(path) and os.remove(path), r.names_file + ending)
        if origin:
            r.git("remote", "add", "origin", origin)
        r.base = r.git("rev-parse", "HEAD").stdout.strip()
        r.stage("a.txt", text + "\n")
        r.tip = r.commit(message)
        return r

    def beside(self, r, ending, text):
        with open(r.names_file + ending, "w") as fh:
            fh.write(text)

    def push(self, r, path=None, stdin=None):
        proc = r.run("pre-push", use_names=True, path=path or self.path,
                     stdin=stdin or "refs/heads/main %s refs/heads/main %s\n" % (r.tip, r.base))
        self.assertNotIn(SECRET_REPO, (proc.stdout + proc.stderr).lower())
        self.assertNotIn("Traceback", proc.stderr)
        return proc


class PrivateRepositoryTests(Fakes):
    CHECK = "private-names"

    def test_an_unlisted_private_repository_refuses_the_push(self):
        proc = self.push(self.proj(message="feat: add a\n\nTests: in " + SECRET_REPO))
        self.assertBlocks(proc, "FAIL private-names: commit messages")
        self.assertIn(SAYS, proc.stderr)
        self.assertEqual(self.calls(), ["repo list --limit 10000 --json nameWithOwner,isPrivate"])
        self.assertBlocks(self.push(self.proj(text="see %s for more" % SECRET_REPO)), "FAIL private-names: a.txt")
        self.assertBlocks(self.push(self.proj(visibility="going-public", message="feat: " + SECRET_REPO)), SAYS)

    def test_other_text_passes(self):
        proc = self.push(self.proj(text="shown, proj, okapi and lab", message="feat: add shown to proj"))
        self.assertPasses(proc)
        self.assertNotIn("NOTICE", proc.stderr)

    def test_every_spelling_of_a_name_counts_but_not_a_part_of_a_word(self):
        self.answer(("own/proj", False), ("own/" + SECRET_REPO, True), ("own/yak", True))
        for text in ("Okapi" + "Lab", "okapi" + "_lab", "OKAPI" + "-LAB", "own/okapi" + "-lab.git", "a yak"):
            with self.subTest(text=text):
                self.assertBlocks(self.push(self.proj(text=text)), SAYS)
        self.assertPasses(self.push(self.proj(text="okapi labs, a kayak, two yaks and an okapi lab")))

    def test_the_hooks_of_later_commits_use_the_answer_without_asking(self):
        r = self.proj()
        self.assertPasses(self.push(r))
        self.assertEqual(stat.S_IMODE(os.stat(r.names_file + "-github.json").st_mode), 0o600)
        self.gh("exit 1")
        r.write("MSG", "feat: use %s\n" % SECRET_REPO)
        self.assertBlocks(r.run("commit-msg", r.path("MSG"), use_names=True, path=self.path), SAYS)
        r.stage("b.txt", SECRET_REPO + "\n")
        for mode in ("pre-commit", "verify"):
            self.assertBlocks(r.run(mode, use_names=True, path=self.path), "FAIL private-names: b.txt")
        self.assertEqual(len(self.calls()), 1)

    def test_a_name_that_may_show_passes(self):
        r = self.proj(text=SECRET_REPO)
        self.beside(r, "-allowed", "# may show\n%s  # a note\n" % SECRET_REPO.upper())
        self.assertPasses(self.push(r))
        self.beside(r, "-allowed", "okapi\n")
        self.assertBlocks(self.push(r), SAYS)

    def test_a_name_may_show_in_the_named_repositories_alone(self):
        r = self.proj(text=SECRET_REPO)
        for where, passes in (("proj", True), ("Shown PROJ  # both", True), ("shown", False), ("own", False), ("project", False)):
            with self.subTest(where=where):
                self.beside(r, "-allowed", "%s in %s\n" % (SECRET_REPO, where))
                if passes:
                    self.assertPasses(self.push(r))
                else:
                    self.assertBlocks(self.push(r), SAYS)

    def test_an_allowed_line_of_another_shape_is_an_error(self):
        r = self.proj()
        for line in (SECRET_REPO + " in", SECRET_REPO + " proj", SECRET_REPO + " on proj", "in proj", SECRET_REPO + ", yak"):
            with self.subTest(line=line):
                self.beside(r, "-allowed", "yak\n%s\n" % line)
                self.assertErrors(self.push(r), "neither NAME nor NAME in REPOSITORY")

    def test_the_repository_itself_and_names_with_a_meaning_on_github_pass(self):
        self.answer(("own/proj", True), ("own/own", True), ("own/.github", True))
        self.assertPasses(self.push(self.proj(text="https://github.com/own/proj has .github/workflows", visibility="going-public")))

    def test_the_account_is_known_in_any_case(self):
        self.answer(("Own/Proj", True), ("Own/Okapi" + "-Lab", True))
        origin = "https://github.com/oWN/pROJ.git"
        self.assertBlocks(self.push(self.proj(text=SECRET_REPO, origin=origin)), SAYS)
        self.assertPasses(self.push(self.proj(text="Proj", origin=origin, visibility="going-public")))

    def test_a_private_repository_is_not_checked_and_asks_nothing(self):
        self.assertPasses(self.push(self.proj(text=SECRET_REPO, message="feat: " + SECRET_REPO, visibility="private")))
        self.assertEqual(self.calls(), [])

    def test_a_repository_elsewhere_or_of_another_account_passes_as_before(self):
        for origin in ("https://github.com/other/proj.git", "https://example.com/own/proj.git", None):
            with self.subTest(origin=origin):
                proc = self.push(self.proj(text=SECRET_REPO, origin=origin))
                self.assertPasses(proc)
                self.assertNotIn("NOTICE", proc.stderr)

    def test_without_an_answer_the_push_goes_on_and_says_so(self):
        for body, why in (("exit 4", "gh failed (4)"), ("echo nonsense", "cannot be read"), ("echo '[{}]'", "cannot be read")):
            with self.subTest(body=body):
                self.gh(body)
                proc = self.push(self.proj(text=SECRET_REPO))
                self.assertPasses(proc)
                self.assertIn("NOTICE: ", proc.stderr)
                self.assertIn(why, proc.stderr)
                self.assertIn("against the private-names list alone", proc.stderr)
        fakes = fake_bin_dir()
        self.addCleanup(shutil.rmtree, fakes, True)
        self.assertIn("gh is not installed", self.push(self.proj(), path=fakes).stderr)

    def test_without_an_answer_the_last_one_is_used_and_its_age_is_said(self):
        r = self.proj(text=SECRET_REPO)
        self.beside(r, "-github.json", json.dumps({"own": {"asked": time.time() - 3 * 86400 - 60, "private": [SECRET_REPO]}}))
        for body in ("exit 4", 'echo \'[{"nameWithOwner": "other/x", "isPrivate": true}]\''):  # offline; another account
            with self.subTest(body=body):
                self.gh(body)
                proc = self.push(r)
                self.assertBlocks(proc, SAYS)
                self.assertIn("the answer of 3 days ago", proc.stderr)

    def test_a_damaged_answer_is_an_error_until_github_gives_a_new_one(self):
        r = self.proj(text=SECRET_REPO)
        for damaged in ("{", "[]", '{"own": {"asked": 1}}'):
            with self.subTest(damaged=damaged):
                self.beside(r, "-github.json", damaged)
                self.assertErrors(r.run("verify", use_names=True), "the last answer from GitHub; delete it")
                self.gh("exit 4")
                self.assertErrors(self.push(r), "the last answer from GitHub; delete it")
                self.answer(("own/proj", False), ("own/" + SECRET_REPO, True))
                self.assertBlocks(self.push(r), SAYS)

    def test_an_answer_that_cannot_be_saved_is_said(self):
        r = self.proj(text=SECRET_REPO)
        folder = os.path.join(self.bin, "config")
        os.mkdir(folder)
        shutil.move(r.names_file, os.path.join(folder, "names"))
        r.names_file = os.path.join(folder, "names")
        os.chmod(folder, 0o500)
        self.addCleanup(os.chmod, folder, 0o700)
        proc = self.push(r)
        self.assertPasses(proc)
        self.assertIn("NOTICE: the answer from gh cannot be saved", proc.stderr)

    def test_an_allowed_file_that_is_not_text_is_an_error(self):
        r = self.proj()
        with open(r.names_file + "-allowed", "wb") as fh:
            fh.write(b"\xe5\n")
        self.assertErrors(self.push(r), "the names that may show")

    def test_an_archive_is_read_for_the_names_too(self):
        r = self.proj()
        self.assertPasses(self.push(r))
        r.write("page.md", "see %s\n" % SECRET_REPO)
        archive = r.path("a.tgz")
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(r.path("page.md"), "page.md")
        self.assertBlocks(r.run("scan-archive", archive, use_names=True), SAYS)

    def test_ci_reads_the_secret_alone(self):
        r = self.proj(text=SECRET_REPO)
        self.assertBlocks(self.push(r), SAYS)
        self.assertPasses(r.run("ci", use_names=True, env={"COMMIT_CHECKS_PRIVATE_NAMES": "zebra" + "foo\n"}))

    def test_a_push_that_only_deletes_asks_nothing(self):
        r = self.proj()
        self.assertPasses(self.push(r, stdin="(delete) %s refs/heads/old %s\n" % (ZERO, r.base)))
        self.assertEqual(self.calls(), [])


class PublishedCommitTests(Fakes):
    """`history` accepts what listed commits already made public, by commit ID, and nothing else."""
    CHECK = "history"

    def history(self, r):
        return r.run("history", use_names=True)

    def test_a_published_commit_is_accepted_and_every_other_is_not(self):
        r = self.proj(text="zebra" + "foo", message="feat: add zebra" + "foo")
        r.stage("docs/quux" + "bar.md", "from %s\n" % home_path())
        second = r.commit("docs: add a page")
        proc = self.history(r)
        for commit in (r.tip, second):
            self.assertBlocks(proc, "commit " + commit)
        self.beside(r, "-published", "# old\n%s\n" % r.tip)
        proc = self.history(r)
        self.assertBlocks(proc, "docs/quux" + "bar.md")
        self.assertNotIn(r.tip, proc.stderr)
        self.beside(r, "-published", "%s\n%s # a page\n" % (r.tip, second))
        self.assertPasses(self.history(r))
        r.stage("b.txt", "zebra" + "foo\n")
        third = r.commit("feat: add b")
        self.assertBlocks(self.history(r), "commit " + third)
        self.assertBlocks(self.push(r, stdin="refs/heads/main %s refs/heads/main %s\n" % (third, r.base)), "private-names: a.txt")

    def test_a_secret_in_a_published_commit_is_still_found(self):
        r = self.proj(text="AK" + "IA" + "Q3EGRIJ5XK2MZT7P")
        self.beside(r, "-published", r.tip + "\n")
        self.assertBlocks(self.history(r), "FAIL secrets: a.txt")

    def test_a_line_that_is_no_full_commit_id_is_an_error(self):
        r = self.proj()
        for line in (r.tip[:12], "main"):
            self.beside(r, "-published", line + "\n")
            self.assertErrors(self.history(r), "not a full commit ID")

    def test_the_finding_names_the_commit_of_a_message(self):
        r = self.proj()
        for n in range(3):
            r.stage("n%d" % n, "x\n")
            last = r.commit("feat: %d\n\nbody\n\nmore zebra%s" % (n, "foo" if n == 1 else ""))
            if n == 1:
                wanted = last
        proc = self.history(r)
        self.assertBlocks(proc, "commit " + wanted)
        self.assertEqual(proc.stderr.count("FAIL "), 1)

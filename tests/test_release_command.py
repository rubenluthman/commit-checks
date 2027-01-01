import contextlib
import datetime
import io
import json
import os
import shutil
import subprocess
import tempfile
from unittest import mock

from support import Base, env_for

from commit_checks import gitutil, releasecmd, releasetested
from commit_checks.errors import CheckError

TODAY = datetime.date.today().isoformat()
CHANGELOG = "# Changelog\n\n## [Unreleased]\n\n- work\n\n## [0.2.3] - 2026-01-01\n\n- old\n"
PBX = "\t\t\t\tMARKETING_VERSION = 0.4.9;\n\t\t\t\tCURRENT_PROJECT_VERSION = 7;\n\t\t\t\tMARKETING_VERSION = 0.4.9;\n"


class OpenReleaseBase(Base):
    CHECK = "release-command"

    def setup_repo(self, release, files, changelog=None, verify="exit 0", tag=None):
        r = self.repo()
        r.settings(release=release)
        for rel, text in files.items():
            r.write(rel, text)
        r.write("CHANGELOG.md", CHANGELOG if changelog is None else changelog)
        r.write("scripts/verify_commit.sh", "#!/bin/sh\n" + verify + "\n")
        os.chmod(r.path("scripts/verify_commit.sh"), 0o755)
        r.git("add", "-A")
        r.git("commit", "-q", "-m", "chore: start")
        self.origin = tempfile.mkdtemp(prefix="cc-origin-")
        self.addCleanup(shutil.rmtree, self.origin, True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.origin], check=True)
        r.git("remote", "add", "origin", self.origin)
        r.git("push", "-q", "origin", "main")
        if tag:
            r.git("tag", "-a", tag, "-m", "chore: start")
            r.git("push", "-q", "origin", tag)
        return r

    def pkg(self, version="0.2.3"):
        return json.dumps({"name": "x", "version": version}, indent=2) + "\n"

    def lock(self, version="0.2.3"):
        return json.dumps({"name": "x", "version": version, "lockfileVersion": 3,
                           "packages": {"": {"name": "x", "version": version}, "node_modules/y": {"version": "9.9.9"}}}, indent=2) + "\n"

    def npm_repo(self, **kw):
        rel = {"source": {"type": "package-json", "path": "package.json"},
               "also": [{"type": "package-lock", "path": "package-lock.json"}]}
        return self.setup_repo(rel, {"package.json": self.pkg(), "package-lock.json": self.lock()}, **kw)

    def read(self, r, rel):
        with open(r.path(rel)) as fh:
            return fh.read()

    def failing_hook(self, r):
        hooks = tempfile.mkdtemp(prefix="cc-hooks-")
        self.addCleanup(shutil.rmtree, hooks, True)
        with open(os.path.join(hooks, "pre-commit"), "w") as fh:
            fh.write("#!/bin/sh\necho refused >&2\nexit 1\n")
        os.chmod(os.path.join(hooks, "pre-commit"), 0o755)
        r.git("config", "core.hooksPath", hooks)

    def remote_tag(self, name):
        proc = subprocess.run(["git", "ls-remote", self.origin, "refs/tags/%s^{}" % name], capture_output=True, text=True)
        return proc.stdout.split()[0] if proc.stdout.strip() else ""


class OpenTests(OpenReleaseBase):
    def test_patch_default_sets_files_and_heading(self):
        r = self.npm_repo()
        self.assertPasses(r.run("open"))
        self.assertEqual(json.loads(self.read(r, "package.json"))["version"], "0.2.4")
        lock = json.loads(self.read(r, "package-lock.json"))
        self.assertEqual((lock["version"], lock["packages"][""]["version"], lock["packages"]["node_modules/y"]["version"]), ("0.2.4", "0.2.4", "9.9.9"))
        self.assertIn("## [0.2.4] - Unreleased\n", self.read(r, "CHANGELOG.md"))
        self.assertNotIn("## [Unreleased]", self.read(r, "CHANGELOG.md"))
        self.assertEqual(r.git("log", "-1", "--format=%s").stdout.strip(), "chore(release): open 0.2.4")
        self.assertEqual(r.git("status", "--porcelain").stdout, "")

    def test_given_version(self):
        r = self.npm_repo()
        self.assertPasses(r.run("open", "0.3.0"))
        self.assertEqual(json.loads(self.read(r, "package.json"))["version"], "0.3.0")
        self.assertIn("open 0.3.0", r.git("log", "-1", "--format=%s").stdout)

    def test_given_version_must_be_higher(self):
        r = self.npm_repo()
        self.assertErrors(r.run("open", "0.2.3"), "not higher")
        self.assertErrors(r.run("open", "banana"), "X.Y.Z")

    def test_one_point_zero_needs_the_flag(self):
        r = self.setup_repo({"source": {"type": "pyproject", "path": "pyproject.toml"}},
                            {"pyproject.toml": '[project]\nversion = "0.9.9"\n'},
                            changelog="# C\n\n## [Unreleased]\n\n## [0.9.9] - 2026-01-01\n")
        self.assertErrors(r.run("open", "1.0.0"), "--owner-agreed")
        self.assertPasses(r.run("open", "1.0.0", "--owner-agreed"))
        self.assertIn('version = "1.0.0"', self.read(r, "pyproject.toml"))

    def test_build_number_rises_by_one(self):
        rel = {"source": {"type": "xcode", "path": "P.pbxproj"}, "build": {"type": "xcode-build", "path": "P.pbxproj"}}
        r = self.setup_repo(rel, {"P.pbxproj": PBX}, changelog="# C\n\n## [Unreleased]\n\n## [0.4.9] - 2026-01-01\n")
        self.assertPasses(r.run("open"))
        text = self.read(r, "P.pbxproj")
        self.assertEqual(text.count("MARKETING_VERSION = 0.4.10;"), 2)
        self.assertIn("CURRENT_PROJECT_VERSION = 8;", text)

    def test_two_part_build_number_raises_the_last_part(self):
        pattern = r"(?s)<key>major</key>\s*<integer>(\d+)</integer>.*?<key>minor</key>\s*<integer>(\d+)</integer>"
        rel = {"source": {"type": "regex", "path": "f.plist", "pattern": r"ver (\d+\.\d+\.\d+)"},
               "build": {"type": "regex", "path": "f.plist", "pattern": pattern}}
        plist = "ver 0.4.9\n<key>major</key>\n<integer>1</integer>\n<key>minor</key>\n<integer>9</integer>\n"
        r = self.setup_repo(rel, {"f.plist": plist}, changelog="# C\n\n## [Unreleased]\n\n## [0.4.9] - 2026-01-01\n")
        self.assertPasses(r.run("open"))
        text = self.read(r, "f.plist")
        self.assertIn("ver 0.4.10", text)
        self.assertIn("<integer>1</integer>", text)
        self.assertIn("<integer>10</integer>", text)

    def test_source_read_from_the_changelog_heading(self):
        pattern = r"(?m)\A[\s\S]*?^## \[(\d+\.\d+\.\d+)\]"
        r = self.setup_repo({"source": {"type": "regex", "path": "CHANGELOG.md", "pattern": pattern}}, {})
        self.assertPasses(r.run("open"))
        self.assertIn("## [0.2.4] - Unreleased\n", self.read(r, "CHANGELOG.md"))

    def test_heading_is_inserted_when_there_is_no_unreleased_section(self):
        r = self.npm_repo(changelog="# Changelog\n\n## [0.2.3] - 2026-01-01\n\n- old\n")
        self.assertPasses(r.run("open"))
        text = self.read(r, "CHANGELOG.md")
        self.assertTrue(text.startswith("# Changelog\n\n## [0.2.4] - Unreleased\n\n## [0.2.3] - 2026-01-01\n"), text)

    def test_refuses_a_version_that_is_already_open(self):
        r = self.npm_repo()
        self.assertPasses(r.run("open"))
        self.assertErrors(r.run("open"), "already opens")

    def test_refuses_a_bare_heading_for_the_current_version(self):
        r = self.npm_repo(changelog="# Changelog\n\n## [0.2.3]\n\n- work\n\n## [0.2.2] - 2026-01-01\n")
        self.assertErrors(r.run("open"), "has no date")
        self.assertEqual(r.git("status", "--porcelain").stdout, "")

    def test_failed_commit_puts_the_files_back(self):
        r = self.npm_repo()
        self.failing_hook(r)
        self.assertErrors(r.run("open"))
        self.assertEqual(r.git("status", "--porcelain").stdout, "")
        self.assertEqual(json.loads(self.read(r, "package.json"))["version"], "0.2.3")
        self.assertIn("## [Unreleased]", self.read(r, "CHANGELOG.md"))

    def test_a_later_write_that_fails_puts_every_file_back(self):
        r = self.npm_repo()
        os.chmod(r.path("CHANGELOG.md"), 0o444)
        self.assertErrors(r.run("open"))
        os.chmod(r.path("CHANGELOG.md"), 0o644)
        self.assertEqual(r.git("status", "--porcelain").stdout, "")
        self.assertEqual(json.loads(self.read(r, "package.json"))["version"], "0.2.3")
        self.assertEqual(json.loads(self.read(r, "package-lock.json"))["version"], "0.2.3")

    def test_settings_errors_name_the_setting(self):
        src = {"type": "package-json", "path": "package.json"}
        cases = [({"source": src, "build": True}, "release.build"),
                 ({"source": src, "build": {"type": "xcode-build"}}, "release.build"),
                 ({"source": src, "changelog": 3}, "release.changelog"),
                 ({"source": src, "code": [1]}, "release.code"),
                 ({"source": {"type": "package-json", "path": 123}}, "release.source")]
        for release, name in cases:
            with self.subTest(release=release):
                r = self.setup_repo(release, {"package.json": self.pkg()})
                self.assertErrors(r.run("open"), name)
                self.assertErrors(r.run("release"), name)

    def test_any_json_indentation(self):
        for indent in ("\t", 4):
            with self.subTest(indent=indent):
                r = self.setup_repo({"source": {"type": "package-json", "path": "package.json"}},
                                    {"package.json": json.dumps({"name": "x", "version": "0.2.3", "dependencies": {"y": "1.0.0"}},
                                                                indent=indent) + "\n"})
                self.assertPasses(r.run("open"))
                text = self.read(r, "package.json")
                self.assertEqual(json.loads(text)["version"], "0.2.4")
                self.assertIn(("\t" if indent == "\t" else "    ") + '"version": "0.2.4"', text)

    def test_malformed_settings_are_errors(self):
        cases = [True, {"source": {"type": "package-json", "path": "package.json"}, "also": None},
                 {"source": {"type": "package-json", "path": "package.json"}, "build": {"type": "xcode-build"}},
                 {"source": {"type": "regex", "path": "package.json", "pattern": "("}},
                 {"source": {"type": "package-json", "path": "package.json"}, "changelog": 3}]
        for release in cases:
            with self.subTest(release=release):
                r = self.setup_repo(release, {"package.json": self.pkg()})
                self.assertErrors(r.run("open"))
                self.assertErrors(r.run("release"))

    def test_refuses_a_branch_other_than_main(self):
        r = self.npm_repo()
        r.git("checkout", "-q", "-b", "feature")
        self.assertErrors(r.run("open"), "not main")
        self.assertErrors(r.run("open", "--dry-run"), "not main")
        r.git("checkout", "-q", "--detach")
        self.assertErrors(r.run("open"), "not main")
        self.assertEqual(r.git("status", "--porcelain").stdout, "")
        self.assertEqual(r.git("log", "-1", "--format=%s").stdout.strip(), "chore: start")

    def test_dirty_version_file_is_refused_but_other_edits_are_not_committed(self):
        r = self.npm_repo()
        r.write("notes.txt", "mine\n")
        r.git("add", "notes.txt")
        self.assertPasses(r.run("open"))
        self.assertIn("notes.txt", r.git("status", "--porcelain").stdout)
        self.assertNotIn("notes.txt", r.git("show", "--stat", "--format=", "HEAD").stdout)
        r.write("package.json", self.pkg("9.9.9"))
        self.assertErrors(r.run("open", "2.0.0", "--owner-agreed"), "uncommitted")

    def test_disagreeing_files_are_an_error(self):
        r = self.setup_repo({"source": {"type": "package-json", "path": "package.json"},
                             "also": [{"type": "package-lock", "path": "package-lock.json"}]},
                            {"package.json": self.pkg(), "package-lock.json": self.lock("0.2.0")})
        self.assertErrors(r.run("open"), "disagree")

    def test_dry_run_writes_nothing(self):
        r = self.npm_repo()
        proc = r.run("open", "--dry-run")
        self.assertPasses(proc)
        self.assertIn("would open 0.2.4", proc.stdout)
        self.assertEqual(r.git("status", "--porcelain").stdout, "")
        self.assertEqual(r.git("log", "-1", "--format=%s").stdout.strip(), "chore: start")

    def test_no_release_block_is_an_error(self):
        r = self.repo()
        self.assertErrors(r.run("open"), "no release.source")


class ReleaseTests(OpenReleaseBase):
    def opened(self, **kw):
        r = self.npm_repo(**kw)
        self.assertPasses(r.run("open"))
        r.git("push", "-q", "origin", "main")
        return r

    def test_release_dates_commits_tags_and_pushes(self):
        r = self.opened()
        proc = r.run("release")
        self.assertPasses(proc)
        head = r.git("rev-parse", "HEAD").stdout.strip()
        self.assertIn("## [0.2.4] - %s\n" % TODAY, self.read(r, "CHANGELOG.md"))
        self.assertEqual(r.git("log", "-1", "--format=%s").stdout.strip(), "chore(release): 0.2.4")
        self.assertEqual(r.git("cat-file", "-t", "v0.2.4").stdout.strip(), "tag")
        self.assertEqual(r.git("tag", "-l", "v0.2.4", "--format=%(contents:subject)").stdout.strip(), "chore(release): 0.2.4")
        self.assertEqual(self.remote_tag("v0.2.4"), head)
        self.assertEqual(subprocess.run(["git", "rev-parse", "main"], cwd=self.origin, capture_output=True, text=True).stdout.strip(), head)
        self.assertIn(head, proc.stdout)

    def on_github(self):
        """An opened version on github.com, for Git and `gh`: a fake ssh serves it from the local bare repository."""
        r = self.npm_repo(verify="touch ../ran-%s; exit 0" % os.getpid())
        self.ran = os.path.join(os.path.dirname(r.root), "ran-%d" % os.getpid())
        self.addCleanup(lambda: os.path.exists(self.ran) and os.remove(self.ran))
        r.stage(".github/workflows/ci.yml", "on: push\njobs: {}\n")
        self.code = r.commit("ci: add the workflow")
        self.assertPasses(r.run("open"))
        r.git("push", "-q", "origin", "main")
        self.fakes = tempfile.mkdtemp(prefix="cc-fakegh-")
        self.addCleanup(shutil.rmtree, self.fakes, True)
        scripts = {"ssh": 'case "$*" in *receive-pack*) exec git receive-pack "%s" ;; *) exec git upload-pack "%s" ;; esac\n' % (self.origin, self.origin),
                   "gh": '[ "$1" = run ] && echo "[]" && exit\necho "$@" >> "%s/calls"\ncat "%s/runs"\n' % (self.fakes, self.fakes)}
        for name, body in scripts.items():
            with open(os.path.join(self.fakes, name), "w") as fh:
                fh.write("#!/bin/sh\n" + body)
            os.chmod(os.path.join(self.fakes, name), 0o755)
        r.git("config", "core.sshCommand", os.path.join(self.fakes, "ssh"))
        r.git("remote", "set-url", "origin", "git@github.com:own/proj.git")
        self.path = self.fakes + os.pathsep + os.environ["PATH"]
        return r

    def answer(self, status, conclusion, sha=None):
        with open(os.path.join(self.fakes, "runs"), "w") as fh:
            json.dump({"total_count": 1, "workflow_runs": [{
                "head_sha": sha or self.code, "status": status, "conclusion": conclusion, "html_url": "https://x/1", "id": 1, "run_attempt": 1,
                "path": ".github/workflows/ci.yml", "event": "push", "head_branch": "main"}]}, fh)

    def test_code_that_has_not_passed_on_github_stops_it_before_the_tests(self):
        r = self.on_github()
        head = r.git("rev-parse", "HEAD").stdout.strip()
        self.answer("in_progress", None)
        self.assertErrors(r.run("release", path=self.path), "v0.2.4: ci.yml is still running on this code")
        self.assertFalse(os.path.exists(self.ran))
        self.assertEqual((r.git("rev-parse", "HEAD").stdout.strip(), r.git("tag").stdout), (head, ""))
        self.answer("completed", "success")
        self.assertPasses(r.run("release", path=self.path))
        self.assertTrue(os.path.exists(self.ran))
        self.assertEqual(self.remote_tag("v0.2.4"), r.git("rev-parse", "HEAD").stdout.strip())

    def waiting(self, r, *args, pause):
        """`release --wait` in this process, with `pause` in place of the time between two looks."""
        with mock.patch.dict(os.environ, env_for(path=self.path), clear=True), mock.patch.object(releasetested, "_pause", pause), \
                mock.patch.object(releasecmd, "_git_stream", gitutil.run), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return releasecmd.release_main(["--wait"] + list(args), r.root)

    def test_wait_releases_once_the_run_has_passed(self):
        r = self.on_github()
        head = r.git("rev-parse", "HEAD").stdout.strip()
        ran = []

        def pause(_seconds):
            ran.append(os.path.exists(self.ran))
            self.answer("completed", "success", head)

        self.answer("in_progress", None, head)
        self.assertEqual(self.waiting(r, "30", "--dry-run", pause=pause), 0)
        self.assertEqual(r.git("tag").stdout, "")
        self.answer("in_progress", None, head)
        self.assertEqual(self.waiting(r, pause=pause), 0)
        self.assertEqual(ran, [False] * 4)
        self.assertEqual(self.remote_tag("v0.2.4"), r.git("rev-parse", "HEAD").stdout.strip())

    def test_wait_stops_when_a_run_fails_or_the_checkout_changes(self):
        r = self.on_github()
        head = r.git("rev-parse", "HEAD").stdout.strip()

        def dirty():
            r.write("stray.txt", "x\n")
            self.answer("completed", "success", head)

        def moved():
            r.stage("more.txt", "x\n")
            r.commit("feat: add more")
            subprocess.run(["git", "fetch", "-q", r.root, "main:main"], cwd=self.origin, check=True)
            self.answer("completed", "success", head)

        for change, text in ((lambda: self.answer("completed", "failure", head), "did not pass"), (dirty, "not clean"), (moved, "changed during the wait")):
            with self.subTest(text=text):
                steps = [change]
                self.answer("in_progress", None, head)
                with self.assertRaisesRegex(CheckError, text):
                    self.waiting(r, pause=lambda _seconds: steps and steps.pop()())
                self.assertFalse(os.path.exists(self.ran))
                self.assertEqual(r.git("tag").stdout, "")
                r.git("clean", "-fdq")

    def test_what_can_fail_at_once_fails_before_the_wait(self):
        r = self.on_github()
        self.answer("in_progress", None)
        text = self.read(r, "CHANGELOG.md")
        for args, change, said in ((("-m", "released it"), None, "type(scope)"), ((), ("stray.txt", "x\n"), "not clean"),
                                   ((), ("CHANGELOG.md", text.replace("Unreleased", TODAY)), "already has a date"),
                                   ((), ("CHANGELOG.md", text.replace("0.2.4", "0.2.5")), "does not name version"),
                                   (("0",), None, "usage:"), (("soon",), None, "usage:")):
            with self.subTest(said=said, args=args):
                if change:
                    r.write(*change)
                    if change[0] == "CHANGELOG.md":
                        r.git("commit", "-q", "-m", "docs: change the heading", "--", "CHANGELOG.md")
                self.assertErrors(r.run("release", "--wait", *args, path=self.path, timeout=20), said)
                r.git("clean", "-fdq")
        self.assertFalse(os.path.exists(os.path.join(self.fakes, "calls")))

    def test_subject_option_becomes_commit_and_tag_message(self):
        r = self.opened()
        self.assertPasses(r.run("release", "-m", "feat(x): add y, 0.2.4"))
        self.assertEqual(r.git("log", "-1", "--format=%s").stdout.strip(), "feat(x): add y, 0.2.4")
        self.assertEqual(r.git("tag", "-l", "v0.2.4", "--format=%(contents:subject)").stdout.strip(), "feat(x): add y, 0.2.4")

    def test_bad_subject_is_refused_before_anything_changes(self):
        r = self.opened()
        self.assertErrors(r.run("release", "-m", "released it"), "type(scope)")
        self.assertEqual(r.git("status", "--porcelain").stdout, "")

    def test_dirty_tree_is_refused(self):
        r = self.opened()
        r.write("stray.txt", "x\n")
        self.assertErrors(r.run("release"), "not clean")
        self.assertEqual(r.git("tag", "-l").stdout, "")

    def test_origin_moved_is_refused(self):
        r = self.opened()
        other = tempfile.mkdtemp(prefix="cc-other-")
        self.addCleanup(shutil.rmtree, other, True)
        subprocess.run(["git", "clone", "-q", self.origin, other], check=True)
        for k, v in (("user.email", "1+t@users.noreply.github.com"), ("user.name", "T")):
            subprocess.run(["git", "config", k, v], cwd=other, check=True)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "chore: other"], cwd=other, check=True)
        subprocess.run(["git", "push", "-q", "origin", "main"], cwd=other, check=True)
        self.assertErrors(r.run("release"), "is not origin/main")
        self.assertEqual(r.git("tag", "-l").stdout, "")

    def test_unpushed_commit_is_refused(self):
        r = self.opened()
        r.git("commit", "-q", "--allow-empty", "-m", "chore: local")
        self.assertErrors(r.run("release"), "is not origin/main")

    def test_tag_on_origin_is_refused(self):
        r = self.opened()
        subprocess.run(["git", "tag", "-a", "v0.2.4", "-m", "x", "HEAD"], cwd=r.root, check=True, env=dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null"))
        r.git("push", "-q", "origin", "v0.2.4")
        r.git("tag", "-d", "v0.2.4")
        self.assertErrors(r.run("release"), "exists on origin")

    def test_failed_verify_leaves_the_heading_as_it_was(self):
        r = self.opened(verify="exit 1")
        self.assertErrors(r.run("release"), "failed")
        self.assertIn("## [0.2.4] - Unreleased", self.read(r, "CHANGELOG.md"))
        self.assertEqual(r.git("status", "--porcelain").stdout, "")
        self.assertEqual(r.git("tag", "-l").stdout, "")

    def test_verify_runs_on_the_clean_tree(self):
        # A changed changelog alone would let a verify script take its docs-only shortcut and skip the tests.
        r = self.opened(verify='test -z "$(git status --porcelain)"')
        self.assertPasses(r.run("release"))

    def test_verify_that_edits_a_tracked_file_stops_the_release(self):
        r = self.opened(verify="echo x >> package.json")
        self.assertErrors(r.run("release"), "changed tracked files")
        self.assertIn("## [0.2.4] - Unreleased", self.read(r, "CHANGELOG.md"))
        self.assertEqual(r.git("tag", "-l").stdout, "")

    def test_a_verify_script_that_cannot_start_is_an_error(self):
        r = self.opened()
        r.write("scripts/verify_commit.sh", "#!/nonexistent/interpreter\n")
        r.git("commit", "-q", "-m", "chore: break verify", "--", "scripts/verify_commit.sh")
        r.git("push", "-q", "origin", "main")
        self.assertErrors(r.run("release"), "cannot run")
        self.assertIn("## [0.2.4] - Unreleased", self.read(r, "CHANGELOG.md"))

    def test_failed_commit_puts_the_heading_back(self):
        r = self.opened()
        self.failing_hook(r)
        self.assertErrors(r.run("release"))
        self.assertIn("## [0.2.4] - Unreleased", self.read(r, "CHANGELOG.md"))
        self.assertEqual(r.git("status", "--porcelain").stdout, "")
        self.assertEqual(r.git("tag", "-l").stdout, "")

    def test_an_unopened_version_is_refused(self):
        r = self.npm_repo()
        self.assertErrors(r.run("release"), "already has a date")

    def test_nothing_to_release_when_the_heading_has_a_date(self):
        r = self.opened()
        self.assertPasses(r.run("release"))
        self.assertErrors(r.run("release"), "already")

    def test_one_point_zero_needs_the_flag(self):
        r = self.setup_repo({"source": {"type": "pyproject", "path": "pyproject.toml"}},
                            {"pyproject.toml": '[project]\nversion = "1.0.0"\n'},
                            changelog="# C\n\n## [1.0.0] - Unreleased\n")
        self.assertErrors(r.run("release"), "--owner-agreed")
        self.assertPasses(r.run("release", "--owner-agreed"))
        self.assertEqual(self.remote_tag("v1.0.0"), r.git("rev-parse", "HEAD").stdout.strip())

    def test_release_reads_the_same_open_headings_as_open(self):
        source = {"source": {"type": "pyproject", "path": "pyproject.toml"}}
        for heading, ok in (("## [0.3.0]", True), ("## [0.3.0] -  Unreleased", True), ("## [0.3.0] - soon", False)):
            with self.subTest(heading=heading):
                r = self.setup_repo(source, {"pyproject.toml": '[project]\nversion = "0.3.0"\n'}, changelog="# C\n\n%s\n" % heading)
                proc = r.run("release", "--dry-run")
                self.assertPasses(proc) if ok else self.assertErrors(proc, "cannot read the top changelog heading")

    def test_plain_tag_style_follows_the_existing_tags(self):
        r = self.opened(tag="0.2.3")
        self.assertPasses(r.run("release"))
        self.assertEqual(self.remote_tag("0.2.4"), r.git("rev-parse", "HEAD").stdout.strip())

    def test_dry_run_changes_nothing(self):
        r = self.opened()
        proc = r.run("release", "--dry-run")
        self.assertPasses(proc)
        self.assertIn("would release 0.2.4", proc.stdout)
        self.assertLess(proc.stdout.index("verify"), proc.stdout.index("date the heading"))
        self.assertEqual(r.git("status", "--porcelain").stdout, "")
        self.assertEqual(r.git("tag", "-l").stdout, "")

"""The hook templates: a repository's own commands run without Git's variables, and commit-checks still reads the
files being committed."""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

from support import PKG, Base, env_for, home_path
from commit_checks import gitutil
from commit_checks.errors import CheckError

HOOKS = os.path.join(PKG, "templates", "githooks")
STUB = '#!/bin/sh\nexec %s -m commit_checks "$@"\n' % shlex.quote(sys.executable)
# Writes down which of Git's variables the command below the marker sees, one per line, then "done".
SEEN = ('for v in $(git rev-parse --local-env-vars); do\n'
        '  eval "[ -z \\"\\${$v+set}\\" ]" || echo "$v" >> "$SEEN"\n'
        'done\necho done >> "$SEEN"\n')
SCRATCH = ('mkdir -p "$SCRATCH" && cd "$SCRATCH" || exit 1\n'
           'git init -q && echo s > s && git add s || exit 1\n'
           'git -c user.name=S -c user.email=s@example.com commit -q -m scratch || exit 1\n')
VERIFY = '"$root/scripts/commit-checks" verify > "$OUT" 2>&1\necho "exit $?" >> "$OUT"\n'


class HookBase(Base):
    CHECK = ""

    def hooked(self, own, hook="pre-commit", linked=False, start="old\n" + home_path() + "\n"):
        """A repository running the real templates with `own` below the marker. Returns (repo, its checkout)."""
        r = self.repo()
        with open(os.path.join(HOOKS, hook), encoding="utf-8") as fh:
            text = fh.read()
        r.write(".githooks/" + hook, text + own)
        r.write("scripts/commit-checks", STUB)
        r.write("a.txt", start)
        for rel in (".githooks/" + hook, "scripts/commit-checks"):
            os.chmod(r.path(rel), 0o755)
        r.git("add", "-A")
        r.git("commit", "-q", "-m", "chore: start")
        r.git("config", "core.hooksPath", ".githooks")
        if not linked:
            return r, r.root
        tree = tempfile.mkdtemp(prefix="cc-worktree-")
        self.addCleanup(shutil.rmtree, tree, True)
        r.git("worktree", "add", "-q", "-b", "side", os.path.join(tree, "w"))
        return r, os.path.join(tree, "w")

    @staticmethod
    def _read(path):
        with open(path) as fh:
            return fh.read()

    def git(self, cwd, *args, **env):
        proc = subprocess.run(["git"] + list(args), cwd=cwd, capture_output=True, text=True, errors="replace",
                              env=env_for(extra=dict({"CI": "1"}, **env)), timeout=300)
        self.assertEqual(proc.returncode, 0, "git %s failed:\n%s%s" % (" ".join(args), proc.stdout, proc.stderr))
        return proc.stdout.strip()

    def outside(self, name):
        d = tempfile.mkdtemp(prefix="cc-outside-")
        self.addCleanup(shutil.rmtree, d, True)
        return os.path.join(d, name)


class TestOwnCommandsCannotReachTheRepository(HookBase):
    def _scratch_commit(self, linked):
        r, checkout = self.hooked(SCRATCH, linked=linked)
        scratch = self.outside("scratch")
        with open(os.path.join(checkout, "a.txt"), "a") as fh:
            fh.write("more\n")
        config = self._read(r.path(".git/config"))
        self.git(checkout, "commit", "-q", "-m", "chore: change", "--", "a.txt", SCRATCH=scratch)
        self.assertEqual(self._read(r.path(".git/config")), config)
        self.assertEqual(self.git(checkout, "show", "--name-only", "--format=%s", "HEAD"), "chore: change\n\na.txt")
        self.assertEqual(self.git(checkout, "status", "--porcelain"), "")
        self.assertNotIn("s", self.git(checkout, "ls-files").splitlines())
        self.assertEqual(self.git(scratch, "log", "--format=%s"), "scratch")

    def test_from_a_linked_worktree(self):
        self._scratch_commit(linked=True)

    def test_from_a_main_checkout(self):
        self._scratch_commit(linked=False)

    def test_pre_push_from_a_linked_worktree_sees_none_of_them(self):
        r, checkout = self.hooked(SEEN, hook="pre-push", linked=True, start="old\n")
        remote = self.outside("remote.git")
        r.git("init", "-q", "--bare", remote)
        seen = self.outside("seen")
        self.git(checkout, "-c", "core.abbrev=9", "push", "-q", remote, "HEAD:refs/heads/side", SEEN=seen)
        self.assertEqual(self._read(seen), "done\n")


class TestCommitChecksStillReadsTheCommit(HookBase):
    def _verify(self, linked, args):
        r, checkout = self.hooked(VERIFY, linked=linked)
        out = self.outside("verify")
        with open(os.path.join(checkout, "a.txt"), "w") as fh:
            fh.write("added\nadded\n" + home_path() + "\n")  # the path moves from line 2 to line 3
        with open(os.path.join(checkout, "n.txt"), "w") as fh:
            fh.write("n\n")
        self.git(checkout, "add", "--", "a.txt" if not args else "n.txt")
        self.git(checkout, "commit", "-q", "-m", "chore: change", *args, OUT=out)
        return self._read(out)

    def _assert_reads_the_commit(self, said):
        self.assertIn("a.txt:3", said)
        self.assertNotIn("a.txt:2", said)
        self.assertNotIn("n.txt", said)
        self.assertIn("exit 1\n", said)

    def test_commit_of_named_files_in_a_main_checkout(self):
        self._assert_reads_the_commit(self._verify(False, ["--", "a.txt"]))

    def test_commit_of_named_files_in_a_linked_worktree(self):
        self._assert_reads_the_commit(self._verify(True, ["--", "a.txt"]))

    def test_plain_commit_in_a_main_checkout(self):
        self._assert_reads_the_commit(self._verify(False, []))

    def test_plain_commit_in_a_linked_worktree(self):
        self._assert_reads_the_commit(self._verify(True, []))


class TestSavedIndex(Base):
    """The path the hooks save is read only for the repository it was saved for."""

    CHECK = ""

    def saved(self):
        """An outer repository and a saved index of it that holds `only-saved` and not `only-own`."""
        r = self.repo()
        r.stage("only-own", "x\n")
        index = r.path(".git/other-index")
        shutil.copy2(r.path(".git/index"), index)
        env = {"GIT_INDEX_FILE": index}
        r.git("rm", "-q", "--cached", "only-own", env=env)
        r.write("only-saved", "x\n")
        r.git("add", "only-saved", env=env)
        return r, {"COMMIT_CHECKS_INDEX": index, "COMMIT_CHECKS_INDEX_REPO": r.path(".git")}

    def paths(self, repo_root, env, read=gitutil.index_paths):
        with mock.patch.dict(os.environ, env_for(extra=env), clear=True):
            return read(repo_root)

    def test_it_is_read_for_its_repository_also_from_a_folder_inside(self):
        r, env = self.saved()
        os.mkdir(r.path("sub"))
        self.assertIn("only-saved", self.paths(r.root, env))
        self.assertNotIn("only-own", self.paths(r.root, env))
        self.assertIn("only-saved", self.paths(r.path("sub"), env, gitutil.staged_added_paths))

    def test_its_repository_is_looked_up_once(self):
        r, env = self.saved()
        with mock.patch.object(gitutil, "_spawn", side_effect=gitutil._spawn) as spawn:
            for _ in range(3):
                self.assertIn("only-saved", self.paths(r.root, env))
        self.assertEqual([call.args[0][0] for call in spawn.call_args_list], ["rev-parse"] + ["ls-files"] * 3)

    def test_another_repository_ignores_it(self):
        r, env = self.saved()
        other = self.repo()
        other.stage("scratch-file", "x\n")
        inside = r.path("nested")
        os.mkdir(inside)
        r.git("-C", inside, "init", "-q")
        self.assertIn("scratch-file", self.paths(other.root, env))
        self.assertNotIn("only-saved", self.paths(other.root, env))
        self.assertEqual(self.paths(inside, env), [])

    def test_git_s_own_variable_wins(self):
        r, env = self.saved()
        env["GIT_INDEX_FILE"] = r.path(".git/index")
        self.assertIn("only-own", self.paths(r.root, env))

    def test_a_saved_index_that_is_gone_is_an_error(self):
        r, env = self.saved()
        os.remove(env["COMMIT_CHECKS_INDEX"])
        with self.assertRaises(CheckError):
            self.paths(r.root, env)

    def test_an_index_saved_without_its_repository_is_an_error(self):
        r, env = self.saved()
        del env["COMMIT_CHECKS_INDEX_REPO"]
        with self.assertRaises(CheckError):
            self.paths(r.root, env)

    def test_the_repository_s_own_index_may_not_exist_yet(self):
        r = self.repo()
        os.remove(r.path(".git/index"))
        env = {"COMMIT_CHECKS_INDEX": r.path(".git/index"), "COMMIT_CHECKS_INDEX_REPO": r.path(".git")}
        self.assertEqual(self.paths(r.root, env), [])


class TestHookFailsWithoutTheList(Base):
    CHECK = ""

    def test_a_hook_stops_when_git_cannot_list_its_variables(self):
        r = self.repo()
        r.write("scripts/commit-checks", "#!/bin/sh\nexit 0\n")
        os.chmod(r.path("scripts/commit-checks"), 0o755)
        fake = tempfile.mkdtemp(prefix="cc-fakegit-")
        self.addCleanup(shutil.rmtree, fake, True)
        with open(os.path.join(fake, "git"), "w") as fh:
            fh.write('#!/bin/sh\ncase "$*" in *--local-env-vars*) exit 7;; esac\nexec %s "$@"\n' % shlex.quote(shutil.which("git")))
        os.chmod(os.path.join(fake, "git"), 0o755)
        for hook in ("pre-commit", "pre-push"):
            with open(os.path.join(HOOKS, hook), encoding="utf-8") as fh:
                r.write("hook", fh.read() + "echo ran > ran\n")
            proc = subprocess.run(["sh", r.path("hook")], cwd=r.root, capture_output=True, text=True,
                                  env=env_for(path=fake + os.pathsep + os.environ["PATH"]), timeout=60)
            self.assertNotEqual(proc.returncode, 0, hook)
            self.assertFalse(os.path.exists(r.path("ran")), hook)

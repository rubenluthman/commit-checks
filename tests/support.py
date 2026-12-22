"""Test helpers. Fake secrets are built from pieces here, so no key-shaped text sits in a file."""
import gc
import json
import os
import random
import shutil
import stat
import string
import subprocess
import sys
import tempfile
import unittest
import warnings

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIM = os.path.join(PKG, "tests", "canary_shim")
sys.path.insert(0, PKG)
from commit_checks import tools  # noqa: E402

TOOLS_DIR = tools.tools_dir()  # the real one: env_for passes it on, since the suite strips COMMIT_CHECKS*
BETTERLEAKS = tools.tool_path("betterleaks")
VALE = tools.tool_path("vale")

_rng = random.Random(20261119)

# A file or socket that is dropped open warns from inside its finalizer, where an exception cannot reach the
# test: `-W error::ResourceWarning` only changes the wording and the run still passes. So record each warning
# here and let Base fail the test that caused it.
_leaks = []
_previous_hook = sys.unraisablehook


def _unraisable(args):
    if args.exc_type is not None and issubclass(args.exc_type, ResourceWarning):
        _leaks.append(str(args.exc_value))
    # Always pass it on, so a leak outside a test's window (a class or module fixture, between tests) still prints.
    _previous_hook(args)


sys.unraisablehook = _unraisable


def rnd(n, alphabet=string.ascii_letters + string.digits):
    return "".join(_rng.choice(alphabet) for _ in range(n))


def _pk(kind):
    return "-----BEGIN " + kind + "PRIV" + "ATE KEY-----\n" + rnd(64) + "\n-----END " + kind + "PRIV" + "ATE KEY-----\n"


def fake_keys():
    """name -> a fake secret of that shape."""
    return {
        "openai-proj": "sk-" + "proj-" + rnd(60),
        "openai-proj-dashes": "sk-" + "proj-" + rnd(20) + "_" + rnd(20) + "-" + rnd(12),
        "anthropic": "sk-" + "ant-" + "api03-" + rnd(40) + "_" + rnd(30),
        "github-pat": "github" + "_pat_" + rnd(22) + "_" + rnd(40),
        "github-token": "gh" + "p_" + rnd(36),
        "github-oauth": "gh" + "o_" + rnd(36),
        "aws": "AK" + "IA" + rnd(16, string.ascii_uppercase + string.digits),
        "stripe-live": "sk_" + "live_" + rnd(24),
        "google": "AI" + "za" + rnd(35, string.ascii_letters + string.digits + "_-"),
        "slack": "xo" + "xb-" + rnd(12, string.digits) + "-" + rnd(24),
        "npm": "np" + "m_" + rnd(36),
        "cloudflare-user": "cf" + "ut_" + rnd(40),
        "cloudflare-api": "cf" + "at_" + rnd(40),
        "resend": "re" + "_" + rnd(32),
        "low-entropy-openai": "sk-" + "proj-" + "A" * 40,
        "key-rsa": _pk("RSA "),
        "key-pkcs8": _pk(""),
        "key-encrypted": _pk("ENCRYPTED "),
        "key-openssh": _pk("OPENSSH "),
        "key-ec": _pk("EC "),
        "key-header-only": "-----BEGIN " + "PRIV" + "ATE KEY-----\n",
    }


def home_path(name="bob"):
    return "/Use" + "rs/" + name + "/project/file.txt"


def email(addr="bob", dom="gmail.com"):
    return addr + "@" + dom


def conflict_marker(c="<"):
    return c * 7 + " HEAD\n"


def env_for(extra=None, canary=False, names_file=None, path=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITLEAKS", "BETTERLEAKS", "COMMIT_CHECKS", "CI", "GITHUB_", "RUNNER_"))}
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["PYTHONPATH"] = PKG + (os.pathsep + SHIM if canary else "")
    env["COMMIT_CHECKS_TOOLS_DIR"] = TOOLS_DIR
    env["COMMIT_CHECKS_PRIVATE_NAMES_FILE"] = names_file or os.path.join(tempfile.gettempdir(), "commit-checks-no-such-list")
    if canary:
        env["COMMIT_CHECKS_CANARY"] = "1"
    if path is not None:
        env["PATH"] = path
    env.update(extra or {})
    return env


class Repo:
    def __init__(self, visibility="private", settings_extra=None, commit_first=False, email_addr="1+t@users.noreply.github.com"):
        self.dir = tempfile.mkdtemp(prefix="cc-test-")
        self.root = os.path.realpath(self.dir)
        self.names_file = os.path.join(self.root + "-names")
        with open(self.names_file, "w") as fh:
            fh.write("# test names\nzebra" + "foo\nquux" + "bar\n")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", email_addr)
        self.git("config", "user.name", "Test")
        self.git("config", "core.hooksPath", "/dev/null")
        data = {"visibility": visibility, "self": True}  # "self" skips the loader check; loader tests turn it off
        data.update(settings_extra or {})
        self.write(".commit-checks.json", json.dumps(data))
        self.write(".gitignore", "\n".join([".env", ".env.*", ".dev.vars*", "*.p8", "*.p12", "*.key", "*.pem", "*.mobileprovision", "id_*", ""]))
        self.git("add", ".commit-checks.json", ".gitignore")
        if commit_first:
            self.git("commit", "-q", "-m", "chore: start")

    def path(self, rel):
        return os.path.join(self.root, rel)

    def write(self, rel, text, binary=False):
        full = self.path(rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb" if binary else "w", encoding=None if binary else "utf-8") as fh:
            fh.write(text)

    def git(self, *args, check=True, env=None):
        proc = subprocess.run(["git"] + list(args), cwd=self.root, capture_output=True, text=True,
                              env=env_for(extra=env), errors="replace")
        if check and proc.returncode != 0:
            raise AssertionError("git %s failed: %s" % (" ".join(args), proc.stderr))
        return proc

    def stage(self, rel, text):
        self.write(rel, text)
        self.git("add", "--", rel)

    def commit(self, msg="chore: change"):
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD").stdout.strip()

    def settings(self, updates=None, **kw):
        with open(self.path(".commit-checks.json")) as fh:
            data = json.load(fh)
        data.update(updates or {})
        data.update(kw)
        self.write(".commit-checks.json", json.dumps(data))
        self.git("add", ".commit-checks.json")

    def run(self, mode, *args, canary=False, use_names=False, env=None, path=None, stdin=None, cwd=None, timeout=300):
        merged = {"CI": "1"}  # the hooks check is local only; its own tests pass CI=""
        merged.update(env or {})
        e = env_for(extra=merged, canary=canary, names_file=self.names_file if use_names else None, path=path)
        return subprocess.run([sys.executable, "-m", "commit_checks", mode] + list(args), cwd=cwd or self.root,
                              capture_output=True, text=True, env=e, input=stdin, timeout=timeout, errors="replace")

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        try:
            os.remove(self.names_file)
        except OSError:
            pass


def fake_bin_dir():
    """A folder holding git and python, for tests that put fake tools on a restricted PATH."""
    d = tempfile.mkdtemp(prefix="cc-fakebin-")
    for tool in ("git", "python3"):
        real = shutil.which(tool)
        os.symlink(real, os.path.join(d, tool))
    os.symlink(sys.executable, os.path.join(d, "python"))
    return d


def _fake_dir(name, version, script_body):
    """A tools folder with the real tools, except `name`: a shell script at that version, or nothing for None."""
    d = tempfile.mkdtemp(prefix="cc-faketools-")
    for other in tools.TOOLS:
        if other != name:
            os.symlink(os.path.join(TOOLS_DIR, other), os.path.join(d, other))
    if script_body is not None:
        p = os.path.join(d, name, version, name)
        os.makedirs(os.path.dirname(p))
        with open(p, "w") as fh:
            fh.write("#!/bin/sh\n" + script_body + "\n")
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)
    return d


def fake_tools_dir(script_body, version=tools.BETTERLEAKS_VERSION):
    """A fake betterleaks, for failure-mode tests; None leaves it out."""
    return _fake_dir("betterleaks", version, script_body)


def fake_vale_dir(script_body, version=tools.VALE_VERSION):
    """A fake Vale; None leaves it out."""
    return _fake_dir("vale", version, script_body)


def fake_scanner(findings="[]", state="complete", version=tools.BETTERLEAKS_VERSION, count=None, exit_code=0,
                 stderr="", report=None, pre=""):
    """A fake betterleaks that writes a v2 report to its -o path (or the raw `report` text) and exits with exit_code."""
    if report is None:
        n = count if count is not None else len(json.loads(findings))
        report = json.dumps({"schema_version": "1", "findings": json.loads(findings),
                             "scan": {"state": state, "betterleaks_version": version, "num_findings": n}})
    return ("if [ \"$1\" = version ]; then echo %s; exit 0; fi\n%s"
            "while [ $# -gt 0 ]; do if [ \"$1\" = -o ]; then out=\"$2\"; fi; shift; done\n"
            "printf '%%s' '%s' > \"$out\"\n%sexit %d"
            % (tools.BETTERLEAKS_VERSION, pre, report, ("echo '%s' >&2\n" % stderr) if stderr else "", exit_code))


def path_with(fake_dir):
    """PATH holding only the fake folder and the system tools sh/sleep need."""
    return fake_dir + os.pathsep + "/bin" + os.pathsep + "/usr/bin"


class Base(unittest.TestCase):
    CHECK = ""

    def setUp(self):
        warnings.filterwarnings("error", category=ResourceWarning)  # the runner restores its filters after the run
        before = len(_leaks)
        self.addCleanup(self._check_nothing_left_open, before)
        if not os.path.isfile(BETTERLEAKS):
            self.fail("betterleaks is not installed at %s; run python3 -B -m commit_checks install-tools" % BETTERLEAKS)
        self.repos = []

    def repo(self, *a, **kw):
        r = Repo(*a, **kw)
        self.repos.append(r)
        return r

    def tearDown(self):
        for r in self.repos:
            r.cleanup()

    def _check_nothing_left_open(self, before):
        gc.collect()  # a leak in a reference cycle warns only when the collector frees it
        if len(_leaks) > before:
            self.fail("left open: %s; run with python3 -X tracemalloc=10 to see where each was made"
                      % "; ".join(_leaks[before:]))

    def assertBlocks(self, proc, text=None):
        self.assertEqual(proc.returncode, 1, "expected a finding; got rc=%d\n%s%s" % (proc.returncode, proc.stdout, proc.stderr))
        if text:
            self.assertIn(text, proc.stderr)

    def assertPasses(self, proc):
        self.assertEqual(proc.returncode, 0, "expected a pass; got rc=%d\n%s%s" % (proc.returncode, proc.stdout, proc.stderr))

    def assertErrors(self, proc, text=None):
        self.assertEqual(proc.returncode, 2, "expected an error; got rc=%d\n%s%s" % (proc.returncode, proc.stdout, proc.stderr))
        if text:
            self.assertIn(text, proc.stderr)

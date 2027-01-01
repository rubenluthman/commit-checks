"""The checks. Each takes a Context and returns findings; an error raises CheckError.

The registry maps a check name to a function so that tests (and the canary run) can replace
every check with one that reports nothing and prove the suite then fails.
"""
from __future__ import annotations

import fnmatch
import os
import re
from typing import Callable, Dict, List, Optional, Tuple

from . import archive, changelog, cisecret, docs, engine, gitutil, history, npmchecks, privaterepos, release, releasetested, repochecks, rules, swiftchecks, testgate, vale
from .errors import CheckError, Finding
from .settings import Settings

SECRET_FILE_GLOBS = [
    ".env", ".env.*", ".dev.vars", ".dev.vars.*", "*.p8", "*.p12", "*.pfx", "*.key", "*.pem", "*.mobileprovision",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "GoogleService-Info.plist",
]
SECRET_FILE_OK = ["*.example", "*.sample", "*.template", "*.pub"]
GITIGNORE_SAMPLES = [".env", ".env.local", ".dev.vars", ".dev.vars.production", "x.p8", "x.p12", "x.key", "x.pem",
                     "x.mobileprovision", "id_ed25519", "id_rsa"]
NOREPLY = re.compile(r"@users\.noreply\.github\.com$")
# GitHub itself is the committer of a pull request merged on the web. Only that role may use this address.
GITHUB_COMMITTER = re.compile(r"^noreply@github\.com$")


FILE_NAME = "the file's name holds a private name"
REF_NAME = "the name of the tag or branch holds a private name"

MARKERS = ["<" * 7, ">" * 7]
MARKER = re.compile(rb"^(<{7}|>{7})( |$)")


class Context:
    """One run: the repository, its settings, and where the text to scan comes from. What several checks need from git
    is asked once and kept, because each git process is paid for at every commit. Nothing in a run may stage a file."""

    def __init__(self, root: str, settings: Settings, source: str = "snapshot", message: Optional[str] = None,
                 revspec: Optional[str] = None, commits: Optional[List[str]] = None):
        self.root = root
        self.settings = settings
        self.source = source  # staged | snapshot | message | range | tags
        self.message = message
        self.revspec = revspec
        self.commits = commits or []
        self._text: Optional[List[Finding]] = None
        self.archives: List[str] = []
        self.replaces: Optional[str] = None  # test-gate: the commit the remote's default branch holds before the push
        self.taggers: List[Tuple[str, str]] = []  # source "tags": (tag name, tagger address); the messages are in `message`
        self.pushed: Optional[List[str]] = None  # pre-push: the remote refs the push updates
        self.own: Optional[str] = None  # pre-push: the part of the range no remote branch holds, where subjects are judged
        self.ref: Optional[str] = None  # pre-push: the tag or branch that the range is pushed to
        self.refs: List[Tuple[str, str]] = []  # release-tested: (remote ref, local sha) of the push
        self.notices: List[str] = []  # lines to print beside a pass
        self.objects = gitutil.Objects(root)
        self._index_paths: Optional[Tuple[str, ...]] = None
        self._staged_paths: Optional[Tuple[str, ...]] = None
        self._marked_lines: Optional[List[Tuple[str, int, bytes]]] = None

    def index_paths(self) -> Tuple[str, ...]:
        """Every tracked path."""
        if self._index_paths is None:
            self._index_paths = tuple(gitutil.index_paths(self.root))
        return self._index_paths

    def staged_paths(self) -> Tuple[str, ...]:
        """The paths this commit adds or changes; a moved file counts under its new path."""
        if self._staged_paths is None:
            self._staged_paths = tuple(gitutil.staged_added_paths(self.root))
        return self._staged_paths

    def staged_texts(self, paths: List[str]) -> Dict[str, str]:
        """The staged content of these files. A file git can't give is an error, never left out."""
        out = {}
        for path, data in zip(paths, self.objects.blobs([":" + p for p in paths])):
            if data is None:
                raise CheckError("git cat-file gave no content for %s" % path)
            out[path] = data.decode("utf-8", "replace")
        return out

    def staged_text(self, path: str) -> str:
        return self.staged_texts([path])[path]

    def marked_lines(self) -> List[Tuple[str, int, bytes]]:
        """Every staged line that holds a merge marker or the start of a decision record's citation. One search for
        both checks, which judge the lines: reading every file is the slowest step in a large repository."""
        if self._marked_lines is None:
            words = MARKERS + [layout.prefix for layout in docs.layouts(self.index_paths())]
            self._marked_lines = gitutil.grep_index(self.root, ["-F"] + [a for w in words for a in ("-e", w)])
        return self._marked_lines

    def private_names(self) -> List[str]:
        """The private-names rule applies only to public and going-public repositories."""
        if not self.settings.strict:
            return []
        return privaterepos.all_names(self.root, self.settings)

    def text_findings(self) -> List[Finding]:
        """Run the text scan once; the four text checks each take their share."""
        if self._text is None:
            pn = self.private_names()
            names_of = self._names() if pn else {}
            found = []  # type: List[Finding]
            if self.source == "staged":
                found = engine.scan_staged(self.root, pn, names_of)
            elif self.source == "message":
                found = engine.scan_text("commit message", self.message or "", pn)
            elif self.source == "tags":
                found = engine.scan_text("tag messages", self.message or "", pn)
            elif self.source == "range":
                found = engine.scan_range(self.root, self.revspec or "", pn)
                if self.message or names_of:
                    found += engine.scan_text("commit messages", self.message or "", pn, names_of)
            elif self.source == "snapshot":
                import tempfile
                with tempfile.TemporaryDirectory(prefix="commit-checks-snap-") as snap:
                    gitutil.export_index(self.root, snap)
                    found = engine.scan_dir(snap, pn, names_of)
            else:
                raise CheckError("unknown scan source " + self.source)
            self._text = privaterepos.explain([f for f in found if not self.allowed(f)], self.root)
        return self._text

    def _names(self) -> Dict[str, str]:
        """The names this run makes public beside the text, each with what a finding says about it."""
        paths = []  # type: List[str]
        if self.source == "staged":
            paths = list(self.staged_paths())
        elif self.source == "snapshot":
            paths = list(self.index_paths())
        elif self.source == "range":
            paths = gitutil.range_paths(self.root, self.revspec or "")
        out = dict.fromkeys(paths, FILE_NAME)
        if self.ref:
            out[self.ref] = REF_NAME
        return out

    def allowed(self, finding: Finding) -> bool:
        for entry in self.settings.allow:
            rule_ok = entry["rule"] in (finding.rule, finding.check)
            if rule_ok and fnmatch.fnmatchcase(finding.path, entry["path"]):
                return True
        return False


def _share(ctx: Context, category: str) -> List[Finding]:
    return [f for f in ctx.text_findings() if f.check == category]


def check_secrets(ctx: Context) -> List[Finding]:
    return _share(ctx, "secrets")


def check_home_paths(ctx: Context) -> List[Finding]:
    return _share(ctx, "home-paths")


def check_emails(ctx: Context) -> List[Finding]:
    return _share(ctx, "emails")


def check_private_names(ctx: Context) -> List[Finding]:
    """In the text, and in the names of the files and of a pushed tag or branch."""
    return _share(ctx, "private-names")


def _secret_file_match(path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    if any(fnmatch.fnmatchcase(base, p) for p in SECRET_FILE_OK):
        return False
    return any(fnmatch.fnmatchcase(base, p) for p in SECRET_FILE_GLOBS)


def check_secret_files(ctx: Context) -> List[Finding]:
    paths = ctx.staged_paths() if ctx.source == "staged" else ctx.index_paths()
    out = []
    for p in paths:
        if _secret_file_match(p):
            f = Finding("secret-files", p, 0, "a file name that usually holds a secret", "secret-files")
            if not ctx.allowed(f):
                out.append(f)
    return out


def check_conflict_markers(ctx: Context) -> List[Finding]:
    paths = dict.fromkeys(path for path, _number, line in ctx.marked_lines() if MARKER.match(line))
    out = [Finding("conflict-markers", p, 0, "leftover merge marker", "conflict-markers") for p in paths]
    return [f for f in out if not ctx.allowed(f)]


def check_gitignore_baseline(ctx: Context) -> List[Finding]:
    proc = gitutil.run(["-c", "core.excludesFile=/dev/null", "check-ignore", "--no-index", "-z", "--stdin"], ctx.root,
                       "".join(s + "\0" for s in GITIGNORE_SAMPLES).encode("ascii"), ok=(0, 1))
    ignored = gitutil.split_z(proc.stdout)
    if bool(ignored) != (proc.returncode == 0) or not set(ignored) <= set(GITIGNORE_SAMPLES):
        raise CheckError("cannot read git check-ignore output")
    out = [Finding("gitignore-baseline", ".gitignore", 0, "does not ignore " + s, "gitignore-baseline")
           for s in GITIGNORE_SAMPLES if s not in ignored]
    return [f for f in out if not ctx.allowed(f)]


def _hooks_path_ok(ctx: Context, value: str) -> bool:
    if value == ".githooks":
        return True
    # The Claude desktop app sets an absolute path in a worktree's config: this worktree's hooks or the main checkout's.
    if not value or not os.path.isabs(value):
        return False
    wanted = [os.path.join(ctx.root, ".githooks")]
    common = gitutil.run(["rev-parse", "--path-format=absolute", "--git-common-dir"], ctx.root, ok=(0, 128))
    common_dir = common.stdout.decode("utf-8", "replace").strip()
    if common.returncode == 0 and os.path.isabs(common_dir):
        wanted.append(os.path.join(os.path.dirname(common_dir), ".githooks"))
    return os.path.realpath(value) in [os.path.realpath(w) for w in wanted]


def check_hooks_installed(ctx: Context) -> List[Finding]:
    if os.environ.get("CI"):
        return []
    proc = gitutil.run(["config", "--get", "core.hooksPath"], ctx.root, ok=(0, 1))
    value = proc.stdout.decode("utf-8", "replace").strip()
    problems = []
    if not _hooks_path_ok(ctx, value):
        problems.append("core.hooksPath is not .githooks (run scripts/install-hooks.sh)")
    for hook in ("pre-commit", "commit-msg", "pre-push"):
        path = os.path.join(ctx.root, ".githooks", hook)
        if not os.path.isfile(path):
            problems.append(".githooks/%s is missing" % hook)
        elif not os.access(path, os.X_OK):
            problems.append(".githooks/%s is not executable" % hook)
        else:
            with open(path, encoding="utf-8", errors="replace") as fh:
                if "commit-checks" not in fh.read():
                    problems.append(".githooks/%s does not call commit-checks" % hook)
            problems += repochecks.hook_drift(ctx, hook, path)
    return [Finding("hooks-installed", ".githooks", 0, p, "hooks-installed") for p in problems]


def _addresses(text: str) -> List[str]:
    return [m for m in re.findall(r"<([^<>]*)>", text)]


def address_ok(address: str, ctx: Context, committer: bool = False) -> bool:
    """The one rule for author, committer and tagger addresses. Only a commit's committer may be GitHub's own address."""
    if NOREPLY.search(address):
        return True
    if committer and GITHUB_COMMITTER.search(address):
        return True
    return any(re.search(p, address) for p in ctx.settings.email_allow)


def check_author_emails(ctx: Context) -> List[Finding]:
    """In public and going-public repositories, authors, committers and taggers use the GitHub noreply address."""
    if not ctx.settings.strict:
        return []
    found = []
    if ctx.source == "range":
        proc = gitutil.run(["log", "--format=%h%x09%ae%x09%ce"] + (ctx.revspec or "").split(), ctx.root)
        for row in proc.stdout.decode("utf-8", "replace").splitlines():
            parts = row.split("\t")
            if len(parts) != 3:
                raise CheckError("unexpected git log line")
            if not address_ok(parts[1], ctx) or not address_ok(parts[2], ctx, committer=True):
                found.append(Finding("author-emails", "commit " + parts[0], 0, "address is not the noreply address", "author-emails"))
    elif ctx.source == "tags":
        for name, address in ctx.taggers:
            f = Finding("author-emails", "tag " + name, 0, "tagger address is not the noreply address", "author-emails")
            if address and not address_ok(address, ctx) and not ctx.allowed(f):  # a fork may push its upstream's tags
                found.append(f)
    else:
        for var in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            ident = gitutil.run(["var", var], ctx.root).stdout.decode("utf-8", "replace")
            addrs = _addresses(ident)
            if not addrs:
                raise CheckError("git has no %s address" % var.split("_")[1].lower())
            if not all(address_ok(a, ctx) for a in addrs):
                found.append(Finding("author-emails", var, 0, "address is not the noreply address", "author-emails"))
    return found


SESSION_LINK = re.compile(r"^[ \t]*Claude-Session[ \t]*:|\bclaude\.ai/code/session_\w", re.I | re.M)


def check_session_links(ctx: Context) -> List[Finding]:
    """No commit or tag message links to an AI session. Other trailers, such as Co-Authored-By, are free."""
    if ctx.source == "range":
        # Two control characters that no message holds part the commits, and a commit's ID from its message.
        log = gitutil.run(["log", "--format=%x1e%h%x1f%B"] + (ctx.revspec or "").split(), ctx.root).stdout.decode("utf-8", "replace")
        texts = [("commit " + sha, text) for sha, _sep, text in (part.partition("\x1f") for part in log.split("\x1e")[1:])]
    else:
        lines = [l for l in (ctx.message or "").split("\n") if ctx.source == "tags" or not l.startswith("#")]
        texts = [("tag messages" if ctx.source == "tags" else "commit message", "\n".join(lines))]
    found = [Finding("session-links", label, 0, "links to an AI session, which is private: take the link out", "session-links")
             for label, text in texts if SESSION_LINK.search(text)]
    return [f for f in found if not ctx.allowed(f)]


def check_loader_current(ctx: Context) -> List[Finding]:
    """The repository's loader must be the pinned release's template, byte for byte."""
    if ctx.settings.is_self:
        return []
    template = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "loader.py")
    mine = os.path.join(ctx.root, "scripts", "commit-checks")
    try:
        with open(template, "rb") as fh:
            want = fh.read()
    except OSError as exc:
        raise CheckError("cannot read the loader template: %s" % exc)
    try:
        with open(mine, "rb") as fh:
            have = fh.read()
    except OSError:
        return [Finding("loader-current", "scripts/commit-checks", 0, "the loader is missing", "loader-current")]
    if have != want:
        return [Finding("loader-current", "scripts/commit-checks", 0, "differs from the pinned release's template", "loader-current")]
    return []


def check_visibility(ctx: Context) -> List[Finding]:
    """In GitHub Actions: the settings' visibility must agree with what GitHub says."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return []
    import json
    import urllib.error
    import urllib.request
    base = os.environ.get("COMMIT_CHECKS_API_URL", "https://api.github.com").rstrip("/")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "commit-checks"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(base + "/repos/" + repo, headers=headers), timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        private = data["private"]
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()  # it holds the open response
        raise CheckError("cannot ask GitHub whether %s is public: %s" % (repo, exc))
    if not isinstance(private, bool):
        raise CheckError("GitHub gave an unexpected answer about visibility")
    want = ("private", "going-public") if private else ("public",)
    if ctx.settings.visibility not in want:
        state = "private" if private else "public"
        return [Finding("visibility", ".commit-checks.json", 0,
                        "GitHub says the repository is %s but settings say %s" % (state, ctx.settings.visibility), "visibility")]
    return []


CHECKS: Dict[str, Callable[[Context], List[Finding]]] = {
    "secrets": check_secrets,
    "home-paths": check_home_paths,
    "emails": check_emails,
    "private-names": check_private_names,
    "secret-files": check_secret_files,
    "conflict-markers": check_conflict_markers,
    "gitignore-baseline": check_gitignore_baseline,
    "hooks-installed": check_hooks_installed,
    "author-emails": check_author_emails,
    "session-links": check_session_links,
    "loader-current": check_loader_current,
    "visibility": check_visibility,
    "links": lambda ctx: docs.check_links(ctx),
    "adr-format": lambda ctx: docs.check_adr_format(ctx),
    "adr-cites": lambda ctx: docs.check_adr_cites(ctx),
    "readme-shape": lambda ctx: docs.check_readme_shape(ctx),
    "agents-shape": lambda ctx: docs.check_agents_shape(ctx),
    "roadmap-watch": lambda ctx: docs.check_roadmap_watch(ctx),
    "versions": lambda ctx: release.check_versions(ctx),
    "changelog-length": lambda ctx: changelog.check_changelog_length(ctx),
    "release-tags": lambda ctx: release.check_release_tags(ctx),
    "conventional-commits": lambda ctx: release.check_conventional_commits(ctx),
    "vale": lambda ctx: vale.check_vale(ctx),
    "settings-keys": lambda ctx: swiftchecks.check_settings_keys(ctx),
    "log-privacy": lambda ctx: swiftchecks.check_log_privacy(ctx),
    "rule-globs": lambda ctx: repochecks.check_rule_globs(ctx),
    "swift-filenames": lambda ctx: repochecks.check_swift_filenames(ctx),
    "binary-media": lambda ctx: repochecks.check_binary_media(ctx),
    "dashes-plain": lambda ctx: repochecks.check_dashes_plain(ctx),
    "verify-script": lambda ctx: repochecks.check_verify_script(ctx),
    "test-gate": lambda ctx: testgate.check(ctx),
    "ci-secret": lambda ctx: cisecret.check(ctx),
    "release-tested": lambda ctx: releasetested.check(ctx),
    "npm-installed": lambda ctx: npmchecks.check_npm_installed(ctx),
    "archive": lambda ctx: [f for p in ctx.archives for f in archive.scan_archive(p, ctx.settings, ctx.root)],
    "history": lambda ctx: history.scan_history(ctx),
}

TEXT = ["secrets", "home-paths", "emails", "private-names"]
TAGS = TEXT + ["author-emails", "session-links"]  # pre-push: the annotated tags of the push
MODES: Dict[str, List[str]] = {
    "scan-archive": ["archive"],
    "history": ["history"],
    "pre-commit": TEXT + ["secret-files", "conflict-markers", "gitignore-baseline", "author-emails", "links", "adr-format", "adr-cites", "readme-shape", "agents-shape", "roadmap-watch", "versions", "changelog-length",
                  "settings-keys", "log-privacy", "rule-globs", "swift-filenames", "binary-media", "dashes-plain", "verify-script", "npm-installed"],
    "commit-msg": TEXT + ["conventional-commits", "session-links"],
    "pre-push": TEXT + ["author-emails", "conventional-commits", "session-links"],
    "verify": TEXT + ["secret-files", "conflict-markers", "gitignore-baseline", "hooks-installed", "loader-current", "links",
                      "adr-format", "adr-cites", "readme-shape", "agents-shape", "roadmap-watch", "versions", "changelog-length", "release-tags", "vale", "settings-keys", "log-privacy", "rule-globs", "swift-filenames",
                      "binary-media", "dashes-plain", "verify-script", "npm-installed"],
    "ci": TEXT + ["secret-files", "conflict-markers", "gitignore-baseline", "loader-current", "visibility", "links",
                  "adr-format", "adr-cites", "readme-shape", "agents-shape", "roadmap-watch", "versions", "changelog-length", "release-tags", "vale", "settings-keys", "log-privacy", "rule-globs", "swift-filenames",
                  "dashes-plain", "verify-script", "npm-installed"],
}


def run_mode(mode: str, ctx: Context) -> List[Finding]:
    findings: List[Finding] = []
    try:
        for name in MODES[mode]:
            findings += CHECKS[name](ctx)
    finally:
        ctx.objects.close()
    return findings

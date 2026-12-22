"""Pin types for `roll-out`: how one kind of package reference is found and moved to a release.

A pin type answers three questions: does this repository load the package (`detect`), which release
is the target and is it really published (`resolve_target`), and what would change in this
repository (`inspect`). `inspect` edits nothing: it returns a `Pin` that holds the new content of
every file it wants to change. A pin type that cannot describe its edit as plain file content (npm,
for example) returns a `Pin` subclass that overrides `write` and `committed`.

To add a pin type, subclass `PinType`, set `name`, and register an instance in `PIN_TYPES`.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import stat
import tempfile
from typing import Dict, List, Optional

from . import gitutil
from .errors import CheckError
from .repochecks import HOOK_MARKER, VERIFY_SCRIPT, marker_at, wrap_verify_script

TAG = re.compile(r"^v\d+\.\d+\.\d+$")
SHA = re.compile(r"^[0-9a-f]{40}$")
LOADER_TEMPLATE = "templates/loader.py"
LOADER_FILE = "scripts/commit-checks"
WORKFLOW_TEMPLATES = "templates/workflows/"
WORKFLOW_DIR = ".github/workflows/"
HOOK_TEMPLATES = "templates/githooks/"
HOOK_DIR = ".githooks/"
TEMPLATE_PATHS = ["templates/githooks", "templates/install-hooks.sh", "templates/workflows"]


class Target:
    """The release every consumer moves to."""

    def __init__(self, package: str, tag: str, commit: str, repo: str):
        self.package = package
        self.tag = tag
        self.commit = commit
        self.repo = repo  # a local git repository that holds the release

    def read(self, path: str) -> bytes:
        return gitutil.run(["show", "%s:%s" % (self.commit, path)], self.repo).stdout

    def read_at(self, commit: str, path: str) -> Optional[bytes]:
        """The file as `commit` holds it, or None when it has none there."""
        proc = gitutil.run(["show", "%s:%s" % (commit, path)], self.repo, ok=(0, 128))
        return proc.stdout if proc.returncode == 0 else None

    def has_check(self, name: str) -> bool:
        """Whether this release registers the check `name`. An older release does not, so nothing is prepared for it."""
        proc = gitutil.run(["grep", "-q", "-F", '"%s":' % name, self.commit, "--", "commit_checks/checks.py"], self.repo, ok=(0, 1))
        return proc.returncode == 0

    def changed(self, old_commit: str, paths: List[str]) -> Optional[List[str]]:
        """Files under `paths` that differ between an older release and this one; None when the older one is unknown."""
        if not SHA.match(old_commit or ""):
            return None
        known = gitutil.run(["cat-file", "-e", old_commit + "^{commit}"], self.repo, ok=(0, 1, 128))
        if known.returncode != 0:
            return None
        out = gitutil.run(["diff", "--name-only", "-z", old_commit, self.commit, "--"] + paths, self.repo).stdout
        return gitutil.split_z(out)


class Pin:
    """What one repository needs. `status` is "current", "update", "local" (a local-path reference) or "manual" (not an exact version): those two are noted, never edited. "blocked" is an update that cannot be made, with `detail` saying why."""

    def __init__(self, status: str, current: str = "", files: Optional[Dict[str, bytes]] = None, notes: Optional[List[str]] = None):
        self.status = status
        self.current = current
        self.files: Dict[str, bytes] = files or {}
        self.notes: List[str] = notes or []
        self.detail = ""  # why a "blocked" pin cannot be applied
        self.body = ""  # text under the commit's subject
        self.reinstall: Optional[str] = None  # the file to install from again after a restore (`PinType.reinstall_commands`)

    def write(self, root: str) -> None:
        for rel, data in sorted(self.files.items()):
            _replace_file(os.path.join(root, rel), data)  # a run of a script that is going on keeps reading the old file

    def linked(self, root: str) -> List[str]:
        """The files this pin edits that are symlinks. A replace would turn a link into a plain file, so such a pin is blocked."""
        return [rel for rel in sorted(self.files) if os.path.islink(os.path.join(root, rel))]

    def install_commands(self) -> List[List[str]]:
        """Commands that make the consumer's installed packages match the edited files, run in the consumer before
        its gate. Empty when the pin has nothing installed (Swift and the other pins)."""
        return []

    def committed(self, root: str, revision: str) -> bool:
        """True when `revision` holds the new pin. Called after the commit; a False makes the consumer blocked."""
        for rel, data in self.files.items():
            proc = gitutil.run(["show", "%s:%s" % (revision, rel)], root, ok=(0, 128))
            if proc.returncode != 0 or proc.stdout != data:
                return False
        return True


class Reading:
    """What one repository holds of one package: every pin form found, and the problems worth showing.

    A form is a dict: kind, file, requirement ({type, version, max} or None), resolved ({file, version,
    revision, branch} or None) and editable (whether `roll-out` can edit every file of it). Keys that start
    with an underscore are for the reader and never reach a report.
    """

    def __init__(self, forms: Optional[List[dict]] = None, problems: Optional[List[str]] = None):
        self.forms: List[dict] = [] if forms is None else forms
        self.problems: List[str] = [] if problems is None else problems

    @property
    def version(self) -> Optional[str]:
        """The one version every form agrees on; None when there is none or the forms differ."""
        seen = set()
        for form in self.forms:
            resolved, req = form.get("resolved"), form.get("requirement")
            version = (resolved or {}).get("version") or (req["version"] if req and req.get("type") == "exact" else None)
            if version:
                seen.add(version)
        return seen.pop() if len(seen) == 1 else None

    def public_forms(self) -> List[dict]:
        return [{k: v for k, v in f.items() if not k.startswith("_")} for f in self.forms]


def form(kind: str, file: str, requirement: Optional[dict] = None, resolved: Optional[dict] = None,
         editable: bool = False, **private) -> dict:
    out = {"kind": kind, "file": file, "requirement": requirement, "resolved": resolved, "editable": editable}
    out.update(private)
    return out


class PinType:
    name = ""

    def subject(self, tag: str) -> str:
        """The commit subject for moving this pin to `tag`."""
        raise NotImplementedError

    def read(self, root: str, entry: Optional[dict] = None) -> Reading:
        """Every form in which `root` pins this package. Edits nothing, reads only what Git tracks.
        `entry` is the repository's list entry (its `files` and `library` keys), when there is one."""
        raise NotImplementedError

    def detect(self, root: str, entry: Optional[dict] = None) -> bool:
        return bool(self.read(root, entry).forms)

    def resolve_target(self, tag: str) -> Target:
        """Return the verified release, or raise CheckError (the command then edits nothing)."""
        raise NotImplementedError

    def clone(self) -> str:
        """The local clone that holds this package's releases."""
        raise NotImplementedError

    def resolve_latest(self) -> Target:
        """The newest release in the local clone, verified on its origin like an explicit tag."""
        return self.resolve_target(latest_tag(self.clone()))

    def inspect(self, root: str, target: Target, entry: Optional[dict] = None) -> Pin:
        raise NotImplementedError

    def reinstall_commands(self, root: str, rel: str) -> List[List[str]]:
        """What installs the release the restored `rel` names, for a pin whose `reinstall` named it."""
        raise CheckError("%s installs nothing from %s" % (self.name, rel))


def _replace_file(path: str, data: bytes) -> None:
    """Put a new file with the same permissions in place of the old one, never writing into the old one."""
    handle, tmp = tempfile.mkstemp(prefix=".commit-checks-", dir=os.path.dirname(path))
    try:
        with os.fdopen(handle, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
        os.replace(tmp, path)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def _wrapped_script(root: str, settings: dict) -> Optional[bytes]:
    """The consumer's verify script with its body in `main()`, or None when there is nothing to change: no tracked
    script, a link, the shape already, or an `allow` entry for the `verify-script` check."""
    path = os.path.join(root, VERIFY_SCRIPT)
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    if gitutil.run(["ls-files", "--error-unmatch", "--", VERIFY_SCRIPT], root, ok=(0, 1)).returncode != 0:
        return None
    for allowed in settings.get("allow", []):
        if allowed.get("rule") == "verify-script" and fnmatch.fnmatchcase(VERIFY_SCRIPT, allowed.get("path", "")):
            return None
    with open(path, "rb") as fh:
        old = fh.read()
    new = wrap_verify_script(old.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")
    return None if new == old else new


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        raise CheckError("cannot read %s: %s" % (os.path.basename(path), exc))


def _swap_value(text: str, key: str, value: str) -> str:
    """Replace the string value of a top-level key without touching the rest of the file's formatting."""
    pattern = re.compile(r'("%s"\s*:\s*)"[^"\\]*"' % re.escape(key))
    if len(pattern.findall(text)) != 1:
        raise CheckError('.commit-checks.json: expected exactly one "%s" entry' % key)
    return pattern.sub(lambda m: m.group(1) + json.dumps(value), text)


def _local_clone(env_var: str, config_key: str, cwd: str, fallback: str = "") -> str:
    candidates = [os.environ.get(env_var, "")]
    proc = gitutil.run(["config", "--global", "--get", config_key], cwd, ok=(0, 1))
    candidates.append(proc.stdout.decode("utf-8", "replace").strip())
    candidates.append(fallback)
    for path in candidates:
        if path and os.path.isdir(path):
            return os.path.realpath(path)
    raise CheckError("no local package clone: set %s or git config --global %s" % (env_var, config_key))


def latest_tag(repo: str) -> str:
    """The newest `vX.Y.Z` tag in a clone, by version and not by date. No such tag raises CheckError."""
    listing = gitutil.run(["tag", "--list", "v*"], repo).stdout.decode("utf-8", "replace").split()
    versions = [(tuple(int(n) for n in t[1:].split(".")), t) for t in listing if TAG.match(t)]
    if not versions:
        raise CheckError("the package clone has no release tag of the form v1.2.3")
    return max(versions)[1]


class ListedPin(PinType):
    """A package whose pin sits in a file the consumer's list entry names (`"files": {"<package>": <path>}`)."""

    def __init__(self, name: str):
        self.name = name
        self.env = name.upper().replace("-", "_") + "_PATH"

    def subject(self, tag: str) -> str:
        return "build: pin %s at %s" % (self.name, tag)

    def clone(self) -> str:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return _local_clone(self.env, self.name + ".path", here)

    def resolve_target(self, tag: str) -> Target:
        repo = self.clone()
        return Target(self.name, tag, _verified_tag(repo, tag), repo)

    def _file(self, entry: Optional[dict]) -> Optional[str]:
        rel = ((entry or {}).get("files") or {}).get(self.name)
        return rel if isinstance(rel, str) and rel else None

    def detect(self, root: str, entry: Optional[dict] = None) -> bool:
        """A list that names a file claims a pin there; `inspect` then says what is wrong with it."""
        return self._file(entry) is not None


def _local_tag(repo: str, tag: str) -> Optional[str]:
    """The commit a tag points at in a clone, else None. Origin is not asked."""
    proc = gitutil.run(["rev-parse", "-q", "--verify", "refs/tags/%s^{commit}" % tag], repo, ok=(0, 1))
    commit = proc.stdout.decode().strip()
    return commit if proc.returncode == 0 and SHA.match(commit) else None


def _verified_tag(repo: str, tag: str) -> str:
    """The commit a release tag points at, once the clone and its origin agree on it. Any doubt raises CheckError."""
    if not TAG.match(tag):
        raise CheckError("a release tag must look like v1.2.3")
    commit = _local_tag(repo, tag)
    if commit is None:
        raise CheckError("tag %s is not in the local package clone" % tag)
    origin = gitutil.run(["remote", "get-url", "origin"], repo, ok=(0, 2, 128))
    url = origin.stdout.decode("utf-8", "replace").strip()
    if origin.returncode != 0 or not url:
        raise CheckError("the package clone has no origin remote to check the tag against")
    listing = gitutil.run(["ls-remote", url, "refs/tags/" + tag, "refs/tags/%s^{}" % tag], repo, timeout=300)
    refs = {}
    for line in listing.stdout.decode("utf-8", "replace").splitlines():
        sha, _sep, ref = line.partition("\t")
        refs[ref.strip()] = sha.strip()
    remote = refs.get("refs/tags/%s^{}" % tag) or refs.get("refs/tags/" + tag)
    if not remote:
        raise CheckError("tag %s is not on the package's remote; push it first" % tag)
    if remote != commit:
        raise CheckError("tag %s points at %s on the remote but at %s locally" % (tag, remote, commit))
    return commit


PARAGRAPH_FILE = "docs/house-style.md"
PARAGRAPH_START = "<!-- house-style-paragraph:start -->"
PARAGRAPH_END = "<!-- house-style-paragraph:end -->"
PARAGRAPH_OPENING = "This project follows a shared house style for wording, punctuation, and headings."
# The paragraph as releases before the one that bundles the house style told consumers to copy it.
PAST_PARAGRAPHS = (
    "This project follows a shared house style for wording, punctuation, and headings. It asks for concrete properties instead of claims of quality, and for facts instead of filler. Parenthetical breaks require a spaced en dash ( – ) instead of an em dash, following Swedish and British typographic standards. Headings use sentence case, as in American technical style guides. [Vale](https://vale.sh) enforces these checks via the [house-style](https://github.com/rubenluthman/house-style) package, and each rule's message gives its reason.",
)


def _marked_paragraph(data: Optional[bytes]) -> Optional[List[str]]:
    """The lines between the paragraph markers of `docs/house-style.md`, or None when the file has no such block."""
    if data is None:
        return None
    lines = data.decode("utf-8", "surrogateescape").splitlines()
    if lines.count(PARAGRAPH_START) != 1 or lines.count(PARAGRAPH_END) != 1:
        return None
    start, end = lines.index(PARAGRAPH_START), lines.index(PARAGRAPH_END)
    return lines[start + 1:end] if end > start + 1 else None


def _split_eol(line: str):
    body = line.rstrip("\r\n")
    return body, line[len(body):]


def _refresh_paragraph(text: str, fresh: List[str], past: List[List[str]]):
    """`text` with its house-style paragraph replaced by the marked block of `fresh`. Returns (new text, reworded):
    every marked block is replaced; an unmarked run of lines equal to a past paragraph is replaced and marked; an
    unmarked line that opens like the paragraph and is neither is left alone, and `reworded` is True for it."""
    lines = text.splitlines(keepends=True)
    out: List[str] = []
    reworded = False
    i = 0
    while i < len(lines):
        body, eol = _split_eol(lines[i])
        eol = eol or "\n"
        if body.strip() == PARAGRAPH_START:
            end = next((j for j in range(i + 1, len(lines)) if _split_eol(lines[j])[0].strip() == PARAGRAPH_END), None)
            if end is not None:
                out.extend(x + eol for x in [PARAGRAPH_START] + fresh + [PARAGRAPH_END])
                i = end + 1
                continue
        matched = next((p for p in past if i + len(p) <= len(lines)
                        and [_split_eol(x)[0] for x in lines[i:i + len(p)]] == p), None)
        if matched is not None:
            out.extend(x + eol for x in [PARAGRAPH_START] + fresh + [PARAGRAPH_END])
            i += len(matched)
            continue
        if body.startswith(PARAGRAPH_OPENING):
            reworded = True
        out.append(lines[i])
        i += 1
    return "".join(out), reworded


class CommitChecksPin(PinType):
    name = "commit-checks"
    SETTINGS = ".commit-checks.json"

    def read(self, root: str, entry: Optional[dict] = None) -> Reading:
        path = os.path.join(root, self.SETTINGS)
        if not os.path.isfile(path):
            return Reading()
        try:
            data = _read_json(path)
        except CheckError:
            return Reading()
        if not (isinstance(data, dict) and "version" in data and "commit" in data):
            return Reading()
        tag, commit = data.get("version"), data.get("commit")
        resolved = {"file": self.SETTINGS, "version": tag if isinstance(tag, str) else None,
                    "revision": commit if isinstance(commit, str) else None, "branch": None}
        req = {"type": "exact", "version": resolved["version"]}
        return Reading([form("settings", self.SETTINGS, req, resolved, True)])

    def subject(self, tag: str) -> str:
        return "ci: load the shared commit checks at " + tag

    def package_repo(self) -> str:
        """The local clone that holds the package: COMMIT_CHECKS_PATH, the global git setting, or this source tree."""
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return _local_clone("COMMIT_CHECKS_PATH", "commit-checks.path", here, here if os.path.exists(os.path.join(here, ".git")) else "")

    def clone(self) -> str:
        return self.package_repo()

    def resolve_target(self, tag: str) -> Target:
        repo = self.package_repo()
        return Target(self.name, tag, _verified_tag(repo, tag), repo)

    # What `_workflow_copy` returns when it has nothing to copy and nothing to say.
    QUIET = ""

    @staticmethod
    def _workflow_copy(root: str, target: Target, old_commit: str, rel: str, dest: str, files: Dict[str, bytes]) -> Optional[str]:
        """Plan the copy of one changed workflow template into `files`. None when it is planned, QUIET when
        the consumer has nothing at `dest` and the old release had the template (it chose not to run that workflow),
        else why it is not."""
        new = target.read_at(target.commit, rel)
        old = target.read_at(old_commit, rel)
        path = os.path.join(root, dest)
        absent = not os.path.lexists(path)
        if new is None:
            return CommitChecksPin.QUIET if absent else "the new release no longer has it"
        if old is None:
            return "the old release has no such template to compare with"
        if absent:
            return CommitChecksPin.QUIET
        why = CommitChecksPin._uneditable(root, dest)
        if why:
            return why
        with open(path, "rb") as fh:
            if fh.read() != old:
                return "%s differs from the old template" % dest
        files[dest] = new
        return None

    @staticmethod
    def _uneditable(root: str, dest: str) -> Optional[str]:
        """Why a file that exists at `dest` cannot be replaced, or None."""
        path = os.path.join(root, dest)
        if os.path.islink(path):
            return "%s is a symlink" % dest
        if not os.path.isfile(path):
            return "%s is not a file" % dest
        if gitutil.run(["ls-files", "--error-unmatch", "--", dest], root, ok=(0, 1)).returncode != 0:
            return "%s is not tracked" % dest
        return None

    @staticmethod
    def _hook_top(root: str, target: Target, old_commit: str, rel: str, dest: str, files: Dict[str, bytes]) -> Optional[str]:
        """Plan into `files` the replacement of a hook's part above the marker, keeping every byte from the marker down.
        None when it is planned, QUIET when the hook already has the new part, else why it is not."""
        new = target.read_at(target.commit, rel)
        old = target.read_at(old_commit, rel)
        path = os.path.join(root, dest)
        if new is None:
            return "the new release no longer has it"
        if old is None:
            return "the old release has no such template to compare with"
        new_at, old_at = marker_at(new), marker_at(old)
        if new_at is None or old_at is None:
            return "a release's template has no %r line" % HOOK_MARKER
        if not os.path.lexists(path):
            return "%s is missing" % dest
        why = CommitChecksPin._uneditable(root, dest)
        if why:
            return why
        with open(path, "rb") as fh:
            have = fh.read()
        at = marker_at(have)
        if at is None:
            return "%s has no %r line" % (dest, HOOK_MARKER)
        if have[:at] == new[:new_at]:
            return CommitChecksPin.QUIET
        if have[:at] != old[:old_at]:
            return "%s differs from the old template above the marker" % dest
        files[dest] = new[:new_at] + have[at:]
        return None

    def inspect(self, root: str, target: Target, entry: Optional[dict] = None) -> Pin:
        settings_path = os.path.join(root, self.SETTINGS)
        data = _read_json(settings_path)
        if not isinstance(data, dict) or not isinstance(data.get("version"), str) or not isinstance(data.get("commit"), str):
            raise CheckError(".commit-checks.json has no version and commit to move")
        old_tag, old_commit = data["version"], data["commit"]
        files: Dict[str, bytes] = {}
        notes: List[str] = []
        if (old_tag, old_commit) != (target.tag, target.commit):
            with open(settings_path, encoding="utf-8", newline="") as fh:
                text = fh.read()
            text = _swap_value(_swap_value(text, "version", target.tag), "commit", target.commit)
            after = json.loads(text)
            if after.get("version") != target.tag or after.get("commit") != target.commit:
                raise CheckError(".commit-checks.json edit did not produce the new pin")
            files[self.SETTINGS] = text.encode("utf-8")
        loader_path = os.path.join(root, LOADER_FILE)
        wanted = target.read(LOADER_TEMPLATE)
        if os.path.isfile(loader_path):
            with open(loader_path, "rb") as fh:
                if fh.read() != wanted:
                    files[LOADER_FILE] = wanted
        else:
            notes.append("%s is missing; not created" % LOADER_FILE)
        changed = target.changed(old_commit, TEMPLATE_PATHS)
        if changed is None:
            notes.append("old release %s is not in the package clone; could not compare templates" % old_tag)
        else:
            by_hand = []
            for rel in changed:
                if rel.startswith(HOOK_TEMPLATES):
                    dest = HOOK_DIR + rel[len(HOOK_TEMPLATES):]
                    why = self._hook_top(root, target, old_commit, rel, dest, files)
                    if why is None:
                        notes.append("updated %s above the marker" % dest)
                    elif why != self.QUIET:
                        notes.append("%s changed since %s; not updated (%s); copy by hand" % (rel, old_tag, why))
                    continue
                if not rel.startswith(WORKFLOW_TEMPLATES):
                    by_hand.append(rel)
                    continue
                dest = WORKFLOW_DIR + rel[len(WORKFLOW_TEMPLATES):]
                why = self._workflow_copy(root, target, old_commit, rel, dest, files)
                if why is None:
                    notes.append("copied %s to %s" % (rel, dest))
                elif why != self.QUIET:
                    notes.append("%s changed since %s; not copied (%s); copy by hand" % (rel, old_tag, why))
            if by_hand:
                notes.append("templates changed since %s; copy by hand: %s" % (old_tag, ", ".join(by_hand)))
        script = _wrapped_script(root, data) if target.has_check("verify-script") else None
        if script is not None:
            files[VERIFY_SCRIPT] = script
            notes.append("wrapped %s in main()" % VERIFY_SCRIPT)
        refreshed = self._paragraphs(root, target, old_commit, files, notes)
        pin = Pin("update" if files else "current", old_tag, files, notes)
        if script is not None:
            pin.body = ("%s now runs its body from main(), so an edit to the file during a run\n"
                        "cannot break that run." % VERIFY_SCRIPT)
        if refreshed:
            pin.body = (pin.body + "\n\n" if pin.body else "") + "Refreshed the house-style paragraph in %s." % ", ".join(refreshed)
        return pin

    @staticmethod
    def _paragraphs(root: str, target: Target, old_commit: str, files: Dict[str, bytes], notes: List[str]) -> List[str]:
        """Plan the refresh of the house-style paragraph in the tracked Markdown files into `files`; returns the files
        refreshed. A release with no paragraph plans nothing."""
        fresh = _marked_paragraph(target.read_at(target.commit, PARAGRAPH_FILE))
        if fresh is None:
            return []
        past = [[p] for p in PAST_PARAGRAPHS] + [fresh]
        earlier = _marked_paragraph(target.read_at(old_commit, PARAGRAPH_FILE)) if SHA.match(old_commit or "") else None
        if earlier is not None and earlier not in past:
            past.append(earlier)
        listing = gitutil.run(["ls-files", "-z", "--", "*.md"], root).stdout
        done: List[str] = []
        for rel in gitutil.split_z(listing):
            path = os.path.join(root, rel)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            with open(path, "rb") as fh:
                old = fh.read()
            text = old.decode("utf-8", "surrogateescape")
            new, reworded = _refresh_paragraph(text, fresh, past)
            data = new.encode("utf-8", "surrogateescape")
            if data != old:
                files[rel] = data
                done.append(rel)
                notes.append("refreshed the house-style paragraph in %s" % rel)
            if reworded:
                notes.append("%s holds a reworded house-style paragraph; copy docs/house-style.md's by hand" % rel)
        return done


PIN_TYPES: Dict[str, PinType] = {p.name: p for p in (CommitChecksPin(),)}


from .pins_judarn import JUDARN_PIN_TYPES  # noqa: E402  (the modules import this one)
from .pins_pip import PIP_PIN_TYPES  # noqa: E402
from .pins_shell import SHELL_PIN_TYPES  # noqa: E402
from .pins_swift import SWIFT_PIN_TYPES  # noqa: E402

PIN_TYPES.update({p.name: p for p in JUDARN_PIN_TYPES + SWIFT_PIN_TYPES + SHELL_PIN_TYPES + PIP_PIN_TYPES})

"""Version, CHANGELOG, tag and commit-message checks."""
from __future__ import annotations

import fnmatch
import json
import re
import sys
from typing import List, Optional, Set, Tuple

from . import changes, gitutil
from .docs import read_index
from .errors import CheckError, Finding

PRESETS = {
    "xcode": r'MARKETING_VERSION\s*=\s*"?([0-9][^;"\s]*)"?\s*;|"MARKETING_VERSION"\s*:\s*"([^"]+)"',
    "pyproject": r'(?m)^version\s*=\s*"([^"]+)"',
    "plist": r"<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>",
}
BUILD_PRESETS = {
    "xcode-build": r'CURRENT_PROJECT_VERSION\s*=\s*"?([0-9][^;"\s]*)"?\s*;|"CURRENT_PROJECT_VERSION"\s*:\s*"([^"]+)"',
    "plist-build": r"<key>CFBundleVersion</key>\s*<string>([^<]+)</string>",
}
HEADING = re.compile(r"^## (?:\[v?(\d+\.\d+\.\d+[^\]\s]*)\]|v?(\d+\.\d+\.\d+[^\s]*))", re.M)
TYPES = "feat|fix|refactor|perf|test|docs|chore|ci|build|style|revert"
CONVENTIONAL = re.compile(r"^(?:%s)(?:\([^()\s]+\))?!?: \S" % TYPES)
EXEMPT_SUBJECT = re.compile(r'^(?:Merge |Revert "|fixup! |squash! )')


def versions_in_text(source, text: str) -> Set[str]:
    """The version values a `release.source` finds in `text`."""
    kind = source.get("type")
    path = source.get("path")
    if kind in ("package-json", "package-lock"):
        try:
            data = json.loads(text)
            found = {str(data["version"])}
            if kind == "package-lock" and isinstance(data.get("packages"), dict) and "" in data["packages"]:
                found.add(str(data["packages"][""]["version"]))
            return found
        except (ValueError, KeyError, TypeError):
            raise CheckError("cannot read the version from " + str(path))
    pattern = source.get("pattern") if kind == "regex" else PRESETS.get(kind or "")
    if not pattern:
        raise CheckError("release.source.type must be package-json, package-lock, xcode, pyproject, plist or regex")
    found = set()
    for m in re.finditer(pattern, text):
        value = next((g for g in m.groups() if g), None)
        if value:
            found.add(value.strip())
    if not found:
        raise CheckError("no version found in " + str(path))
    return found


def check_pattern(source) -> None:
    """Refuse a `regex` source (or build) whose pattern does not compile."""
    if source.get("type") == "regex":
        try:
            re.compile(source.get("pattern") or "")
        except (re.error, TypeError) as exc:
            raise CheckError("bad release pattern for %s: %s" % (source["path"], exc))


def version_sources(conf) -> List[dict]:
    """`release.source` followed by the `release.also` sources. Validates the whole `release` block, so a malformed
    value is a `CheckError` that names the setting, never a traceback."""
    if not isinstance(conf, dict) or not isinstance(conf.get("source"), dict) or "path" not in conf["source"]:
        raise CheckError("this repository has no release.source in .commit-checks.json")
    if not isinstance(conf["source"]["path"], str) or not conf["source"]["path"]:
        raise CheckError("release.source needs a path that is a non-empty string")
    also = conf.get("also", [])
    if not isinstance(also, list):
        raise CheckError("release.also must be a list")
    sources = [conf["source"]] + also
    for s in sources[1:]:
        if not isinstance(s, dict) or not isinstance(s.get("path"), str) or not s["path"]:
            raise CheckError("every release.also entry needs a type and a path")
    for s in sources:
        check_pattern(s)
    build = conf.get("build")
    if build is not None:
        if not isinstance(build, dict) or not isinstance(build.get("path"), str) or not build["path"]:
            raise CheckError("release.build must be an object with a type and a path that is a non-empty string")
        check_pattern(build)
    changelog = conf.get("changelog", "CHANGELOG.md")
    if not isinstance(changelog, str) or not changelog:
        raise CheckError("release.changelog must be a non-empty string path")
    code = conf.get("code", ["*"])
    if not isinstance(code, list) or not all(isinstance(g, str) for g in code):
        raise CheckError("release.code must be a list of strings")
    return sources


def _versions(ctx, source, text: Optional[str] = None, key: str = "release.source") -> Set[str]:
    path = source["path"]
    if path not in set(gitutil.index_paths(ctx.root)):
        raise CheckError("%s file is not tracked: %s" % (key, path))
    if text is None:
        text = read_index(ctx.root, path)
    return versions_in_text(source, text)


def _build_numbers(build, text: str, where: str) -> Set[tuple]:
    """The build number as a tuple of integers: one group splits on dots, several groups give one integer each."""
    kind = build.get("type")
    pattern = build.get("pattern") if kind == "regex" else BUILD_PRESETS.get(kind or "")
    if not pattern:
        raise CheckError("release.build.type must be xcode-build, plist-build or regex")
    try:
        compiled = re.compile(pattern)
    except re.error:
        raise CheckError("release.build.pattern is not a valid regular expression")
    found = set()
    for m in compiled.finditer(text):
        parts = [g.strip() for g in m.groups() if g is not None and g.strip()]
        if len(parts) == 1:
            parts = parts[0].split(".")
        if not parts or not all(p.isascii() and p.isdigit() for p in parts):
            raise CheckError("build number in %s is not made of digits: %r" % (where, m.group(0)[:60]))
        found.add(tuple(int(p) for p in parts))
    if not found:
        raise CheckError("no build number found in " + where)
    return found


def _show_build(numbers: tuple) -> str:
    return "(%s)" % ", ".join(str(n) for n in numbers)


def _check_build(ctx, build, version: str) -> List[Finding]:
    """The build number rises with each release: higher than at the highest release tag."""
    path = build.get("path")
    if not path:
        raise CheckError("release.build needs a path")
    if path not in set(gitutil.index_paths(ctx.root)):
        raise CheckError("release.build file is not tracked: " + path)
    staged = _build_numbers(build, read_index(ctx.root, path), path)
    if len(staged) != 1:
        return [Finding("versions", path, 0, "the build number holds more than one value", "versions")]
    now = next(iter(staged))
    best = None
    for name in gitutil.run(["for-each-ref", "--format=%(refname:short)", "refs/tags"], ctx.root).stdout.decode("utf-8", "replace").split():
        if re.match(r"^v?\d+\.\d+\.\d+$", name):
            ver = _version_tuple(name)
            if best is None or ver > best[0]:
                best = (ver, name)
    if best is None:
        return []
    tag = best[1]
    old = gitutil.run(["show", "%s:%s" % (tag, path)], ctx.root, ok=(0, 128))
    if old.returncode != 0:
        return []
    before = _build_numbers(build, old.stdout.decode("utf-8", "replace"), "%s at %s" % (path, tag))
    if len(before) != 1:
        raise CheckError("the build number holds more than one value in %s at %s" % (path, tag))
    then = next(iter(before))
    if now < then:
        msg = "build number %s is lower than %s at %s" % (_show_build(now), _show_build(then), tag)
    elif now == then and _version_tuple(version) != best[0]:
        msg = "build number %s is not higher than %s at %s; raise it for %s" % (_show_build(now), _show_build(then), tag, version)
    else:
        return []
    return [Finding("versions", path, 0, msg, "versions")]


def _changelog_top(ctx, path: str) -> Optional[str]:
    if path not in set(gitutil.index_paths(ctx.root)):
        return None
    m = HEADING.search(read_index(ctx.root, path))
    return (m.group(1) or m.group(2)) if m else ""


def check_versions(ctx) -> List[Finding]:
    """The CHANGELOG's top release heading and the `release.also` sources match the version source, and no code changes
    sit under a released tag."""
    conf = ctx.settings.data.get("release")
    if not conf:
        return []
    out: List[Finding] = []
    sources = version_sources(conf)
    versions = _versions(ctx, sources[0])
    if len(versions) != 1:
        f = Finding("versions", conf["source"]["path"], 0, "the version source holds more than one value", "versions")
        return [] if ctx.allowed(f) else [f]  # with no single version there is nothing else to compare
    version = next(iter(versions))
    for source in sources[1:]:
        found = _versions(ctx, source, key="release.also")
        if found == versions:
            continue
        what = "holds more than one value" if len(found) != 1 else "holds another version"
        msg = "%s: %s, but %s says %s" % (what, ", ".join(sorted(found)), sources[0]["path"], version)
        out.append(Finding("versions", source["path"], 0, msg, "versions"))
    changelog = conf.get("changelog", "CHANGELOG.md")
    top = _changelog_top(ctx, changelog)
    if top is None:
        out.append(Finding("versions", changelog, 0, "CHANGELOG is missing", "versions"))
    elif top != version:
        out.append(Finding("versions", changelog, 0, "top release heading does not match the version %s" % version, "versions"))
    if conf.get("build"):
        out.extend(_check_build(ctx, conf["build"], version))
    # A version that changed in this commit must not reuse an existing release tag.
    head = gitutil.run(["show", "HEAD:" + conf["source"]["path"]], ctx.root, ok=(0, 128))
    if head.returncode == 0:
        try:
            before = _versions(ctx, conf["source"], head.stdout.decode("utf-8", "replace"))
        except CheckError:
            before = set()
        if before and before != versions:
            for tag in ("v" + version, version):
                if gitutil.run(["rev-parse", "-q", "--verify", "refs/tags/" + tag], ctx.root, ok=(0, 1)).returncode == 0:
                    out.append(Finding("versions", conf["source"]["path"], 0, "version %s is already released as tag %s" % (version, tag), "versions"))
    tagged_here = False
    for tag in ("v" + version, version):
        proc = gitutil.run(["rev-parse", "-q", "--verify", "refs/tags/%s^{commit}" % tag], ctx.root, ok=(0, 1))
        if proc.returncode != 0:
            continue
        tagged_here = True
        tagged = proc.stdout.decode().strip()
        changed = gitutil.split_z(gitutil.run(["diff", "--cached", "--name-only", "-z", "--no-renames", tagged], ctx.root).stdout)
        globs = conf.get("code", ["*"])
        docs = ctx.settings.data.get("docs_only")
        code = [p for p in changed
                if any(fnmatch.fnmatchcase(p, g) or fnmatch.fnmatchcase(p.rsplit("/", 1)[-1], g) for g in globs)
                and not (docs is not None and changes.is_doc(p, docs))]
        if code:
            out.append(Finding("versions", code[0], 0, "code changed under the released tag %s; bump the version" % tag, "versions"))
    if not tagged_here and gitutil.run(["rev-parse", "--is-shallow-repository"], ctx.root).stdout.strip() == b"true":
        sys.stderr.write("NOTICE: this is a shallow clone, which may lack the tag of a released version %s, so a code change under it "
                         "would pass here: run git fetch --tags --unshallow\n" % version)
    return [f for f in out if not ctx.allowed(f)]


def _version_tuple(text: str):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def _untagged_release(ctx, name: str, kind: str) -> List[Finding]:
    """A finding when `name` is a release tag at or above `annotated_tags_from` and `kind` is not an annotated tag."""
    since = ctx.settings.data.get("annotated_tags_from")
    floor = _version_tuple(since) if since else None
    if since and floor is None:
        raise CheckError("annotated_tags_from must look like 1.2.3")
    if floor is not None:
        ver = _version_tuple(name)
        if ver is not None and ver < floor:
            return []
    if re.match(r"^v?\d+\.\d+\.\d+", name) and kind != "tag":
        f = Finding("release-tags", name, 0, "release tag is not annotated; recreate it with git tag -a", "release-tags")
        return [] if ctx.allowed(f) else [f]
    return []


def check_release_tags(ctx) -> List[Finding]:
    """Release tags (vX.Y.Z or X.Y.Z) are annotated."""
    proc = gitutil.run(["for-each-ref", "--format=%(refname:short)%09%(objecttype)", "refs/tags"], ctx.root)
    out: List[Finding] = []
    for row in proc.stdout.decode("utf-8", "replace").splitlines():
        name, _sep, kind = row.partition("\t")
        out.extend(_untagged_release(ctx, name, kind))
    return out


def check_pushed_tags(ctx, refs) -> List[Finding]:
    """Pushed release tags are annotated. `refs` holds (remote ref, local sha) pairs; deletions are left out.
    The remote ref names the tag the push creates, whatever local ref it comes from (`HEAD:refs/tags/v1.0.0`)."""
    out: List[Finding] = []
    for rref, sha in refs:
        if not rref.startswith("refs/tags/"):
            continue
        kind = gitutil.run(["cat-file", "-t", sha], ctx.root).stdout.decode("utf-8", "replace").strip()
        out.extend(_untagged_release(ctx, rref[len("refs/tags/"):], kind))
    return out


def pushed_tag_objects(root: str, refs) -> List[Tuple[str, str, str]]:
    """(tag name, tagger address, message) of every annotated tag in `refs`, a tag of a tag included. A push sends
    these objects beside the commits, and `git log` never shows them. An old tag may name no tagger: address ""."""
    out: List[Tuple[str, str, str]] = []
    for rref, sha in refs:
        while gitutil.run(["cat-file", "-t", sha], root).stdout.strip() == b"tag":
            text = gitutil.run(["cat-file", "tag", sha], root).stdout.decode("utf-8", "surrogateescape")
            head, _blank, message = text.partition("\n\n")
            tagger = re.search(r"^tagger .*<([^<>]*)>", head, re.M)
            out.append((rref.replace("refs/tags/", "", 1), tagger.group(1) if tagger else "", message))
            sha = head.split("\n", 1)[0].split(" ", 1)[1]  # the first line: `object <sha>`
    return out


def check_conventional_commits(ctx) -> List[Finding]:
    if ctx.settings.data.get("conventional_commits") is False:
        return []
    subjects = []
    if ctx.source == "message":
        text = ctx.message or ""
        lines = [l for l in text.splitlines() if not l.startswith("#")]
        subjects = [("commit message", next((l for l in lines if l.strip()), ""))]
    elif ctx.source == "range":
        proc = gitutil.run(["log", "--format=%h%x09%s"] + (ctx.own or ctx.revspec or "").split(), ctx.root)
        for row in proc.stdout.decode("utf-8", "replace").splitlines():
            sha, _s, subject = row.partition("\t")
            subjects.append(("commit " + sha, subject))
    out = []
    limit = ctx.settings.data.get("subject_max")
    for label, subject in subjects:
        if EXEMPT_SUBJECT.match(subject):
            continue
        if isinstance(limit, int) and len(subject) > limit:
            f = Finding("conventional-commits", label, 0, "subject is longer than %d characters" % limit, "conventional-commits")
            if not ctx.allowed(f):
                out.append(f)
            continue
        if CONVENTIONAL.match(subject):
            continue
        f = Finding("conventional-commits", label, 0, "subject must look like type(scope): summary (types: %s)" % TYPES.replace("|", ", "), "conventional-commits")
        if not ctx.allowed(f):
            out.append(f)
    return out

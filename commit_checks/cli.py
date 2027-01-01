"""Command line: python -m commit_checks MODE [args]."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import List, Optional

from . import changes, checks, decisions, gitutil, lastrun, pinreport, privaterepos, release, releasecmd, rollout, settings, testgate, tools
from .errors import CheckError, Finding

USAGE = """usage: commit-checks MODE
  pre-commit            scan what is staged (the pre-commit hook)
  commit-msg FILE       scan a commit message (the commit-msg hook)
  pre-push              scan every pushed commit that no remote has yet, and every pushed annotated tag (the pre-push hook; reads refs on stdin);
                        with a `test` setting, also require the pushed tree to have passed it (see `passed record`);
                        in a public repository whose workflow reads the private-names secret, require that secret;
                        in a public or going-public repository, ask GitHub for the names of the account's private repositories;
                        a push to the default branch says when that branch's last finished CI run on GitHub failed
  verify                scan an exact copy of the staged snapshot, and check the repository set-up
  ci                    verify, for CI; scans COMMIT_CHECKS_RANGE too when set
  scan-archive FILE...  scan a release archive (tar, tgz or zip) before it is published
  history               scan the whole history (every commit, message, author and tag), as for a repository about to go public;
                        a commit in the private-names-published file may keep names, home paths and addresses
  roll-out --list FILE --pin NAME=vX.Y.Z|latest ... [--only NAME ... [--apply [--push]]] [--log-dir DIR] [--approve NAME ...]
                        move every listed consumer to release tags of the shared packages
                        (commit-checks, judarn, markdown-engine, apple-dev-support, model-works, typeface-production);
                        dry run unless --apply
  pins --list FILE --package NAME ... [--json]
                        read which release of each package every listed consumer pins
                        (read-only: no tag, no network, no edits)
  passed record         record the working tree as having passed the repository's `test` command (call it last in a gate that ran the tests)
  open [X.Y.Z] [--owner-agreed] [--dry-run]
                        open the next version (next patch, or the one given): set the version files named in
                        `release` and rename the changelog's Unreleased heading, in one `chore(release): open X.Y.Z` commit
  release [-m SUBJECT] [--wait [MINUTES]] [--owner-agreed] [--dry-run]
                        release the open version: check the tree and origin, run scripts/verify_commit.sh, date the heading,
                        commit, tag (message = subject), push main and the tag in one atomic push, and confirm the remote tag is HEAD;
                        --wait first waits for GitHub's runs on the commit to end, 120 minutes at most unless given
  install-tools         install the pinned betterleaks and Vale from their release archives, checked by SHA-256
                        (into COMMIT_CHECKS_TOOLS_DIR, else ~/.cache/commit-checks/tools); run once per machine
  decisions rename [--apply]
                        move docs/adr/ records to docs/decisions/ and rewrite ADR-NNNN to D-NNN in the tracked files
                        (dry run unless --apply; stages, never commits)
  docs-only [--since BASE [--against TIP]]
                        exit 0 when every changed file is docs (a script may skip its build and tests),
                        1 when code changed or it cannot tell, 2 when it could not run;
                        with --since, judge every commit in BASE..TIP (TIP defaults to HEAD) instead
"""
ZERO = "0" * 40


# The two lines Git writes above the diff in `git commit -v`, after its comment character; it drops all from the first on.
VERBOSE_DIFF = re.compile(r"^\S+ -{24} >8 -{24}\n\S+ Do not modify or remove the line above\.\n", re.M)


def report(findings: List[Finding]) -> None:
    for f in sorted(findings, key=lambda f: (f.check, f.path, f.line)):
        where = f.path + (":%d" % f.line if f.line else "")
        sys.stderr.write("FAIL %s: %s (%s)\n" % (f.check, where, f.detail))
    sys.stderr.write("%d finding(s). Matched text is never printed.\n" % len(findings))


def _log_messages(root: str, revspec: str) -> str:
    proc = gitutil.run(["log", "--format=%H%n%B%n----"] + revspec.split(), root)
    return proc.stdout.decode("utf-8", "surrogateescape")


def _ref_ranges(root: str, stdin_text: str) -> List[str]:
    ranges = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            raise CheckError("unexpected pre-push input")
        _lref, lsha, _rref, rsha = parts
        if lsha == ZERO:
            continue  # a deletion pushes no commits
        # A commit already on any remote was checked, or accepted, when it got there: a fork that merges its
        # upstream must not fail on the upstream's commits. rsha stays in the exclusion because the
        # remote-tracking refs can be stale; a rsha missing here makes git log fail, which is an error.
        ranges.append(lsha + " --not --remotes" if rsha == ZERO else "%s --not %s --remotes" % (lsha, rsha))
    return ranges


def _scan_ranges(root: str, refs: List[tuple], held: List[Optional[str]], usual: List[str]) -> List[str]:
    """What the text and address scans read: the usual ranges, but for the default branch everything it does not hold
    itself yet, because a commit can reach another branch from a machine without the hooks. Commits of another remote,
    such as a fork's upstream, stay out."""
    default = lastrun.default_branches(root, [ref for ref, _sha in refs])
    out = []
    for (ref, sha), old, revspec in zip(refs, held, usual):
        if ref in default:
            here = "refs/remotes/origin/" + ref[len("refs/heads/"):]
            known = gitutil.run(["rev-parse", "-q", "--verify", here], root, ok=(0, 1)).returncode == 0
            revspec = " ".join([sha, "--not"] + [old] * bool(old) + [here] * known + ["--exclude=origin/*", "--remotes"])
        out.append(revspec)
    return out


def _pushed_refs(stdin_text: str) -> List[tuple]:
    refs = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            raise CheckError("unexpected pre-push input")
        if parts[1] != ZERO:
            refs.append((parts[2], parts[1]))  # (remote ref, local sha): the remote ref names the tag the push creates
    return refs


def _docs_only_args(args: List[str]) -> tuple:
    """(base, tip) for `docs-only --since BASE [--against TIP]`; (None, None) for the plain mode."""
    given: dict = {}
    i = 0
    while i < len(args):
        name = args[i]
        if name not in ("--since", "--against"):
            raise CheckError("docs-only: unknown argument: %s" % name)
        if name in given:
            raise CheckError("docs-only: %s given twice" % name)
        if i + 1 >= len(args) or not args[i + 1] or args[i + 1].startswith("-"):
            raise CheckError("docs-only: %s needs a value" % name)
        given[name] = args[i + 1]
        i += 2
    if "--against" in given and "--since" not in given:
        raise CheckError("docs-only: --against needs --since")
    if "--since" not in given:
        return None, None
    return given["--since"], given.get("--against", "HEAD")


def _run(argv: List[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        sys.stdout.write(USAGE)
        return 0 if argv else 2
    mode = argv[0]
    if mode == "roll-out":
        return rollout.main(argv[1:])
    if mode == "install-tools":
        return tools.main(argv[1:])
    if mode == "pins":
        return pinreport.main(argv[1:])
    if mode == "decisions":
        return decisions.main(argv[1:], os.getcwd())
    if mode == "passed":
        return testgate.passed_main(argv[1:], os.getcwd())
    if mode == "open":
        return releasecmd.open_main(argv[1:], os.getcwd())
    if mode == "release":
        return releasecmd.release_main(argv[1:], os.getcwd())
    if mode == "docs-only":
        base, tip = _docs_only_args(argv[1:])
        root = gitutil.toplevel(os.getcwd())
        conf = settings.load(root)
        if base is not None:
            docs, why = changes.classify_range(root, conf.data, base, tip)
        else:
            docs, why = changes.classify(root, conf.data)
        sys.stdout.write(why + "\n")
        return 0 if docs else 1
    if mode not in checks.MODES:
        sys.stderr.write(USAGE)
        return 2
    root = gitutil.toplevel(os.getcwd())
    conf = settings.load(root)
    findings: List[Finding] = []
    if mode == "scan-archive":
        if len(argv) < 2:
            raise CheckError("scan-archive needs at least one file")
        ctx = checks.Context(root, conf, "archive")
        ctx.archives = argv[1:]
        findings = checks.run_mode(mode, ctx)
    elif mode == "history":
        findings = checks.run_mode(mode, checks.Context(root, conf, "history"))
    elif mode == "pre-commit":
        findings = checks.run_mode(mode, checks.Context(root, conf, "staged"))
    elif mode == "commit-msg":
        if len(argv) != 2 or not os.path.isfile(argv[1]):
            raise CheckError("commit-msg needs the message file")
        with open(argv[1], encoding="utf-8", errors="surrogateescape") as fh:
            text = VERBOSE_DIFF.split(fh.read(), maxsplit=1)[0]
        findings = checks.run_mode(mode, checks.Context(root, conf, "message", message=text))
    elif mode == "pre-push":
        stdin_text = sys.stdin.read()
        refs = _pushed_refs(stdin_text)
        ctx = checks.Context(root, conf, "range")
        ctx.pushed = [ref for ref, _sha in refs]
        if refs:  # a push that only deletes starts no CI run
            findings += checks.CHECKS["ci-secret"](ctx)
            if conf.strict:
                for line in privaterepos.refresh(root):
                    sys.stderr.write(line + "\n")
        findings += release.check_pushed_tags(ctx, refs)
        tags = release.pushed_tag_objects(root, refs)
        if tags:
            ctx = checks.Context(root, conf, "tags", message="\n----\n".join(message for _name, _address, message in tags))
            ctx.taggers = [(name, address) for name, address, _message in tags]
            for name in checks.TAGS:
                findings += checks.CHECKS[name](ctx)
        ranges = _ref_ranges(root, stdin_text)
        held = [None if line.split()[3] == ZERO else line.split()[3] for line in stdin_text.splitlines() if line.split()[1] != ZERO]
        for (ref, _sha), revspec, scanned in zip(refs, ranges, _scan_ranges(root, refs, held, ranges)):
            ctx = checks.Context(root, conf, "range", revspec=scanned, message=_log_messages(root, scanned))
            ctx.own = revspec
            ctx.ref = ref.split("/", 2)[-1]
            findings += checks.run_mode(mode, ctx)
        if not findings:
            ctx = checks.Context(root, conf, "range")
            ctx.refs = refs
            findings += checks.CHECKS["release-tested"](ctx)
            for line in ctx.notices:
                sys.stderr.write(line + "\n")
        if not findings:  # the tests are the slowest step: run them only when the cheap checks passed
            pushed = [(ref, sha, old) for (ref, sha), old in zip(refs, held)]
            for revspec, replaces in testgate.ranges(root, conf, pushed, ranges):
                ctx = checks.Context(root, conf, "range", revspec=revspec)
                ctx.replaces = replaces
                findings += checks.CHECKS["test-gate"](ctx)
        if refs and not findings:
            for line in lastrun.notices(root, [ref for ref, _sha in refs]):
                sys.stderr.write(line + "\n")
    elif mode in ("verify", "ci"):
        findings = checks.run_mode(mode, checks.Context(root, conf, "snapshot"))
        revspec = os.environ.get("COMMIT_CHECKS_RANGE", "") if mode == "ci" else ""
        if revspec:
            ctx = checks.Context(root, conf, "range", revspec=revspec, message=_log_messages(root, revspec))
            findings += checks.run_mode("pre-push", ctx)
    if findings:
        report(findings)
        return 1
    sys.stdout.write("commit-checks %s: ok\n" % mode)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    try:
        return _run(sys.argv[1:] if argv is None else argv)
    except CheckError as exc:
        sys.stderr.write("ERROR: %s\n" % exc)
        return 2
    except (subprocess.SubprocessError, OSError) as exc:
        sys.stderr.write("ERROR: %s\n" % exc)
        return 2

"""The scanning engine: betterleaks, run so that no failure looks like a pass.

Rules: the tool must be the pinned binary that `install-tools` installed; it must finish before the timeout; it must
write a report we can parse and that says the scan completed; and the exit code, the report and stderr must agree.
Anything else is an error.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from typing import Dict, List, Optional, Tuple

from . import gitutil, names, rules, tools
from .errors import CheckError, Finding

BETTERLEAKS_VERSION = tools.BETTERLEAKS_VERSION
LEAKS_EXIT = 2
NAMES_FILE = "commit-checks-names-7f3a.txt"  # added to a scan: names no file content holds, one a line
DEFAULT_TIMEOUT = 600
LEAKS_LINE = re.compile(r"^(?:\S+ )?WRN leaks found: \d+$")  # e.g. "11:38AM WRN leaks found: 1"
# --no-renames: a moved file shows every line, so its text is scanned under its new path too.
GIT_DIFF = ["diff", "--cached", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/"]


def timeout_seconds() -> int:
    raw = os.environ.get("COMMIT_CHECKS_TIMEOUT", "")
    try:
        value = int(raw) if raw else DEFAULT_TIMEOUT
    except ValueError:
        raise CheckError("COMMIT_CHECKS_TIMEOUT must be a whole number of seconds")
    if value < 1:
        raise CheckError("COMMIT_CHECKS_TIMEOUT must be at least 1")
    return value


def _read_report(path: str) -> List[dict]:
    if not os.path.isfile(path):
        raise CheckError("betterleaks wrote no report")
    try:
        with open(path, encoding="utf-8") as fh:
            report = json.load(fh)
    except (OSError, ValueError) as exc:
        raise CheckError("betterleaks report is unreadable: %s" % exc)
    if not isinstance(report, dict) or report.get("schema_version") != "1":
        raise CheckError("betterleaks report has an unexpected shape")
    entries, scan = report.get("findings"), report.get("scan")
    if not isinstance(entries, list) or not isinstance(scan, dict):
        raise CheckError("betterleaks report has an unexpected shape")
    if scan.get("state") != "complete":
        raise CheckError("betterleaks did not complete the scan (state %r)" % str(scan.get("state"))[:40])
    if scan.get("betterleaks_version") != BETTERLEAKS_VERSION:
        raise CheckError("betterleaks report is from version %r, not %s" % (str(scan.get("betterleaks_version"))[:40], BETTERLEAKS_VERSION))
    if scan.get("num_findings") != len(entries):
        raise CheckError("betterleaks report counts %r findings but lists %d" % (scan.get("num_findings"), len(entries)))
    return entries


def _probe(exe: str, private_names: Optional[List[str]], timeout: int) -> Tuple[bool, str]:
    """(whether the scanner takes a configuration with these names, what it said), on an empty input."""
    with tempfile.TemporaryDirectory(prefix="commit-checks-probe-") as tmp:
        config = os.path.join(tmp, "config.toml")
        with open(config, "w", encoding="utf-8") as fh:
            fh.write(rules.build_config(private_names, "package"))
        cmd = [exe, "stdin", "--config", config, "-o", os.path.join(tmp, "report.json"), "--log-level", "warn", "--silent",
               "--no-banner", "--no-color"]
        try:
            proc = subprocess.run(cmd, cwd=tmp, input=b"", capture_output=True, timeout=timeout, env=gitutil.clean_env())
        except (OSError, subprocess.TimeoutExpired):
            return False, "it could not be run again to find out why"
        return proc.returncode == 0, proc.stderr.decode("utf-8", "replace").strip()


def _printable(said: str, exe: str, private_names: Optional[List[str]], timeout: int) -> str:
    """What a failed scan said, when it is safe to print. A scanner that cannot read its configuration quotes the
    whole private-names rule, so with names in the configuration its words are shown only once it is known to load.
    A list the scanner refuses is an error that names the lines by number."""
    if not private_names:
        return said
    if _probe(exe, private_names, timeout)[0]:
        return said if rules.PRIVATE_NAME not in said else "its message is left out, because it may quote the private-names list"
    works, without_names = _probe(exe, None, timeout)
    if not works:
        return without_names
    refused = names.entry_numbers([n for n in private_names if not _probe(exe, [n], timeout)[0]])
    which = "entry " + ", ".join(str(n) for n in refused) if refused else "an entry"
    raise CheckError("the scanner cannot read the private-names list: %s is not a regular expression it takes "
                     "(Go's RE2 syntax, which has no lookahead and no backreference)" % which)


def run_betterleaks(kind: str, target: Optional[str], cwd: str, private_names: Optional[List[str]], extra: Optional[List[str]] = None,
                    profile: str = "package", stdin: Optional[bytes] = None) -> List[dict]:
    """Run one scan. kind is 'fs', 'git' or 'stdin'. Returns raw report entries (possibly none)."""
    exe = tools.installed("betterleaks")
    try:
        return _scan(exe, kind, target, cwd, private_names, extra, profile, stdin)
    except CheckError:
        # A scan passes only with the pinned version in its report, so the binary is asked for its version only here,
        # where another version is the better explanation and names the command that replaces it.
        tools.require("betterleaks")
        raise


def _scan(exe: str, kind: str, target: Optional[str], cwd: str, private_names: Optional[List[str]], extra: Optional[List[str]],
          profile: str, stdin: Optional[bytes]) -> List[dict]:
    if kind == "fs" and not os.path.isdir(target or ""):
        raise CheckError("scan target is missing: %s" % target)
    timeout = timeout_seconds()
    in_config = private_names if profile == "package" else None  # the default profile's configuration holds no name
    with tempfile.TemporaryDirectory(prefix="commit-checks-") as tmp:
        config = os.path.join(tmp, "config.toml")
        with open(config, "w", encoding="utf-8") as fh:
            fh.write(rules.build_config(private_names, profile))
        report = os.path.join(tmp, "report.json")
        cmd = [exe, kind, "--config", config, "-o", report, "--exit-code", str(LEAKS_EXIT), "--log-level", "warn",
               "--silent", "--no-banner", "--no-color", "--no-allow-signatures"] + list(extra or []) + ([target] if target else [])
        try:
            proc = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, timeout=timeout, env=gitutil.clean_env())
        except subprocess.TimeoutExpired:
            raise CheckError("betterleaks did not finish within %d seconds" % timeout)
        except OSError as exc:
            raise CheckError("betterleaks could not start: %s" % exc)
        rc = proc.returncode
        err = proc.stderr.decode("utf-8", "replace")
        if rc not in (0, LEAKS_EXIT):
            raise CheckError("betterleaks failed (exit %d): %s" % (rc, _printable(err, exe, in_config, timeout).strip()[-300:]))
        # Skipped blobs, archives and tree budgets show only as a warning here, so any other line is an error.
        for line in err.splitlines():
            if line.strip() and not LEAKS_LINE.match(line.strip()):
                raise CheckError("betterleaks said something unexpected: %s" % _printable(line, exe, in_config, timeout).strip()[:300])
        entries = _read_report(report)
        if rc == 0 and entries:
            raise CheckError("betterleaks reported findings but exited cleanly")
        if rc == LEAKS_EXIT and not entries:
            raise CheckError("betterleaks reported a leak exit code but no findings")
        return entries


def run_both(kind: str, target: Optional[str], cwd: str, private_names: Optional[List[str]], extra: Optional[List[str]] = None,
             stdin: Optional[bytes] = None) -> List[dict]:
    """The default rules, then the package rules (see rules.build_config)."""
    entries = []  # type: List[dict]
    for profile in ("default", "package"):
        entries += run_betterleaks(kind, target, cwd, private_names, extra, profile, stdin)
    return entries


def _dig(entry: dict, section: str, field: str):
    value = entry.get(section)
    return value.get(field) if isinstance(value, dict) else None


def to_findings(entries: List[dict], base: Optional[str]) -> List[Finding]:
    out = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("rule_id"):
            raise CheckError("betterleaks report entry has an unexpected shape")
        path = str(_dig(entry, "location", "path") or "")
        if base and path.startswith(base.rstrip("/") + "/"):
            path = path[len(base.rstrip("/")) + 1:]
        rule = str(entry["rule_id"])
        full = str(_dig(entry, "match", "full") or "")
        text = str(_dig(entry, "match", "value") or full)
        if rules.builtin_allowed(rule, text) or rules.is_plist_key_noise(rule, full):
            continue
        line = _dig(entry, "location", "start_line")
        out.append(Finding(rules.category(rule), path, line if isinstance(line, int) else 0, rule, rule, text,
                           str(_dig(entry, "attributes", "git.sha") or "")))
    return out


def _names_text(named: Dict[str, str]) -> str:
    return "".join(name.replace("\n", " ") + "\n" for name in named)


def _place_names(found: List[Finding], named: Dict[str, str]) -> List[Finding]:
    """The findings, with each one in NAMES_FILE turned into one about the name on that line. Only the private-names
    rules judge a name: a long file name can look like a key."""
    listed = list(named)
    out = [f for f in found if f.path != NAMES_FILE]
    lines = {f.line for f in found if f.path == NAMES_FILE and f.check == "private-names"}
    return out + [Finding("private-names", listed[line - 1], 0, named[listed[line - 1]], "private-names") for line in sorted(lines)]


def scan_dir(directory: str, private_names: Optional[List[str]], named: Dict[str, str]) -> List[Finding]:
    """Scan a folder made for the scan, and `named`: names (of files, tags, branches), each with its finding's message."""
    if named:
        with open(os.path.join(directory, NAMES_FILE), "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(_names_text(named))
    return _place_names(to_findings(run_both("fs", directory, directory, private_names), directory), named)


def scan_staged(root: str, private_names: Optional[List[str]], named: Dict[str, str]) -> List[Finding]:
    diff = gitutil.run(GIT_DIFF, root).stdout  # git's own diff, so a moved line is read as git shows it
    if named:
        added = "".join("+" + line for line in _names_text(named).splitlines(True))
        diff += ("diff --git a/{0} b/{0}\nnew file mode 100644\n--- /dev/null\n+++ b/{0}\n@@ -0,0 +1,{1} @@\n".format(NAMES_FILE, len(named))
                 + added).encode("utf-8", "surrogateescape")
    return _place_names(to_findings(run_both("stdin", None, root, private_names, ["--git-diff"], diff), root), named)


def scan_range(root: str, revspec: str, private_names: Optional[List[str]]) -> List[Finding]:
    ids = gitutil.run(["rev-list"] + revspec.split(), root).stdout
    with tempfile.TemporaryDirectory(prefix="commit-checks-list-") as tmp:
        listing = os.path.join(tmp, "commits")
        with open(listing, "wb") as fh:
            fh.write(ids)
        return to_findings(run_both("git", root, root, private_names, ["--commit-list-file", listing, "--allow-external-objects"]), root)


def scan_text(label: str, text: str, private_names: Optional[List[str]], named: Optional[Dict[str, str]] = None) -> List[Finding]:
    """Scan loose text, such as a commit message, with the same rules, and names as `scan_dir` does."""
    with tempfile.TemporaryDirectory(prefix="commit-checks-text-") as tmp:
        with open(os.path.join(tmp, "text.txt"), "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(text)
        found = scan_dir(tmp, private_names, named or {})
    return [f._replace(path=label) if f.path == "text.txt" else f for f in found]

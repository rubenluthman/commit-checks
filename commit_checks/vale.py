"""House-style check with Vale: pin-and-sync of the shared style package, then a run on tracked prose."""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
from typing import List, Tuple

from . import gitutil
from .errors import CheckError, Finding

LINE = re.compile(r"^(?P<file>.+?):(?P<line>\d+):\d+:(?P<rule>[^:]+):(?P<msg>.*)$")
VALE_VERSION = "3.30.0"  # the oldest release accepted; the workflows install exactly this one
VERSION_LINE = re.compile(r"vale version (\d+)\.(\d+)\.(\d+)")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
GRAMMAR_NOTICE = re.compile(r'^W101 grammar "[^"]+" is not installed')
_versions = {}


def _timeout() -> int:
    from .engine import timeout_seconds
    return timeout_seconds()


def _version(exe: str) -> Tuple[int, ...]:
    if exe not in _versions:
        try:
            proc = subprocess.run([exe, "--version"], capture_output=True, timeout=_timeout(), env=gitutil.clean_env())
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CheckError("vale would not report its version: %s" % exc)
        found = proc.stdout.decode("utf-8", "replace").strip()
        match = VERSION_LINE.fullmatch(found)
        if proc.returncode != 0 or not match:
            raise CheckError("vale would not report its version (exit %d): %r" % (proc.returncode, found[:40]))
        _versions[exe] = tuple(int(n) for n in match.groups())
    return _versions[exe]


def _refuse_warnings(stderr: bytes) -> None:
    """Vale skips a rule it cannot run and only warns, so any warning but the grammar notice is an error."""
    for row in stderr.decode("utf-8", "replace").splitlines():
        text = ANSI.sub("", row).strip()
        if text and not GRAMMAR_NOTICE.match(text):
            raise CheckError("vale warned: %s" % text[:200])


def check_vale(ctx) -> List[Finding]:
    ini = os.path.join(ctx.root, ".vale.ini")
    if not os.path.isfile(ini):
        return []
    conf = ctx.settings.data.get("vale", {})
    globs = conf.get("globs", ["*.md"])
    exclude = conf.get("exclude", [])
    tracked = gitutil.index_paths(ctx.root)
    with open(ini, encoding="utf-8") as fh:
        pin = next((l.strip() for l in fh if l.startswith("Packages")), "")
    if not pin:
        return []  # no shared style package to pin; the repository checks its own styles itself
    exe = shutil.which("vale")
    if not exe:
        if "CONTRIBUTING.md" in tracked and not os.environ.get("CI"):
            sys.stderr.write("NOTICE: vale is not installed: skipping the house style check, which CI runs (brew install vale)\n")
            return []
        raise CheckError("vale is not installed (brew install vale)")
    found = _version(exe)
    if found < tuple(int(n) for n in VALE_VERSION.split(".")):
        old = "vale %s is older than %s" % (".".join(str(n) for n in found), VALE_VERSION)
        if "CONTRIBUTING.md" in tracked and not os.environ.get("CI"):
            sys.stderr.write("NOTICE: %s: skipping the house style check, which CI runs (brew upgrade vale)\n" % old)
            return []
        raise CheckError("%s (brew upgrade vale)" % old)
    styles = os.path.join(ctx.root, ".vale", "styles", "HouseStyle")
    pin_file = os.path.join(styles, ".pin")
    have = ""
    if os.path.isfile(pin_file):
        with open(pin_file, encoding="utf-8") as fh:
            have = fh.read().strip()
    if have != pin or not os.path.isdir(styles):
        try:
            proc = subprocess.run([exe, "sync"], cwd=ctx.root, capture_output=True, timeout=_timeout(), env=gitutil.clean_env())
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CheckError("vale sync failed: %s" % exc)
        if proc.returncode != 0 or not os.path.isdir(styles):
            raise CheckError("vale sync failed: the house-style package needs network access once per pinned release")
        with open(pin_file, "w", encoding="utf-8") as fh:
            fh.write(pin + "\n")
    files = [p for p in tracked
             if any(fnmatch.fnmatchcase(p, g) for g in globs) and not any(fnmatch.fnmatchcase(p, e) for e in exclude)
             and os.path.isfile(os.path.join(ctx.root, p))]
    if not files:
        return []
    out: List[Finding] = []
    for i in range(0, len(files), 200):
        batch = files[i:i + 200]
        try:
            proc = subprocess.run([exe, "--output=line"] + batch, cwd=ctx.root, capture_output=True, timeout=_timeout(), env=gitutil.clean_env())
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CheckError("vale failed: %s" % exc)
        if proc.returncode not in (0, 1):
            raise CheckError("vale failed (exit %d): %s" % (proc.returncode, proc.stderr.decode("utf-8", "replace").strip()[:200]))
        _refuse_warnings(proc.stderr)
        text = proc.stdout.decode("utf-8", "replace")
        for row in text.splitlines():
            m = LINE.match(row)
            if m:
                out.append(Finding("vale", m.group("file"), int(m.group("line")), "%s: %s" % (m.group("rule"), m.group("msg").strip()), "vale"))
        if proc.returncode == 1 and not any(f for f in out):
            raise CheckError("vale reported a problem but no readable alerts")
    return [f for f in out if not ctx.allowed(f)]

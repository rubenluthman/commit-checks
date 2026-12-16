"""House-style check with Vale: the rules bundled in this release, on tracked prose.

The bundled styles folder goes first on Vale's search list (`VALE_STYLES_PATH`), so it wins over a stale copy of
HouseStyle in the repository's own `StylesPath`, which still holds grammars and any other styles. A repository with no
`.vale.ini` gets `styles/default.ini`."""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import sys
from typing import Dict, List, Tuple

from . import gitutil
from .errors import CheckError, Finding

LINE = re.compile(r"^(?P<file>.+?):(?P<line>\d+):\d+:(?P<rule>[^:]+):(?P<msg>.*)$")
VALE_VERSION = "3.30.0"  # the oldest release accepted; the workflows install exactly this one
VERSION_LINE = re.compile(r"vale version (\d+)\.(\d+)\.(\d+)")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
GRAMMAR_NOTICE = re.compile(r'^W101 grammar "[^"]+" is not installed')
STYLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "styles")
DEFAULT_CONFIG = os.path.join(STYLES, "default.ini")  # for a repository with no .vale.ini
STYLES_PATH_LINE = re.compile(r"^[ \t]*StylesPath[ \t]*=[ \t]*(?P<path>[^\r\n]*?)[ \t]*$", re.M)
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


def environment() -> Dict[str, str]:
    """The environment every Vale run gets: the bundled styles first, and no configuration named by the caller."""
    env = gitutil.clean_env()
    env.pop("VALE_CONFIG_PATH", None)
    env["VALE_STYLES_PATH"] = STYLES
    return env


def _drop_old_copy(root: str, styles: str, tracked) -> None:
    """Delete the HouseStyle folder an earlier release downloaded into the repository, so its rules that the bundled set
    no longer has cannot go on running. Only a folder with this check's own `.pin` stamp naming the old package, and
    with no tracked file, is touched."""
    old = os.path.join(styles, "HouseStyle")
    stamp = os.path.join(old, ".pin")
    rel = os.path.relpath(old, root).replace(os.sep, "/")
    if os.path.islink(old) or not os.path.isfile(stamp) or any(p.startswith(rel + "/") for p in tracked):
        return
    with open(stamp, encoding="utf-8", errors="replace") as fh:
        if "house-style/releases/" in fh.read():
            shutil.rmtree(old)


def _sync(exe: str, root: str, ini: str, tracked) -> None:
    """Install what the repository's own configuration names (grammars, other packages); offline when nothing changed."""
    with open(ini, encoding="utf-8") as fh:
        text = fh.read()
    found = STYLES_PATH_LINE.search(text)
    if not found:
        raise CheckError(".vale.ini has no StylesPath; set one (grammars are installed there), e.g. StylesPath = .vale/styles")
    if "house-style/releases/" not in text:
        _drop_old_copy(root, os.path.join(root, found.group("path")), tracked)
    try:
        proc = subprocess.run([exe, "sync", "--if-needed"], cwd=root, capture_output=True, timeout=_timeout(), env=environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError("vale sync failed: %s" % exc)
    if proc.returncode != 0:
        raise CheckError("vale sync failed: installing grammars needs network access once")


def check_vale(ctx) -> List[Finding]:
    conf = ctx.settings.data.get("vale", {})
    globs = conf.get("globs", ["*.md"])
    exclude = conf.get("exclude", [])
    tracked = gitutil.index_paths(ctx.root)
    files = [p for p in tracked
             if any(fnmatch.fnmatchcase(p, g) for g in globs) and not any(fnmatch.fnmatchcase(p, e) for e in exclude)
             and os.path.isfile(os.path.join(ctx.root, p))]
    if not files:
        return []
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
    ini = os.path.join(ctx.root, ".vale.ini")
    command = [exe, "--output=line"]
    if os.path.isfile(ini):
        _sync(exe, ctx.root, ini, tracked)
    else:
        command.append("--config=" + DEFAULT_CONFIG)
    out: List[Finding] = []
    for i in range(0, len(files), 200):
        batch = files[i:i + 200]
        try:
            proc = subprocess.run(command + batch, cwd=ctx.root, capture_output=True, timeout=_timeout(), env=environment())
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

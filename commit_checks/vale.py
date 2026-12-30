"""House-style check with Vale: the rules bundled in this release, on the staged text of tracked prose.

The bundled styles folder goes first on Vale's search list (`VALE_STYLES_PATH`), so it wins over a stale copy of
HouseStyle in the repository's own `StylesPath`, which still holds grammars and any other styles. A repository with no
`.vale.ini` gets `styles/default.ini`. The text and the `.vale.ini` are the staged ones, in a folder of their own; the
styles a repository keeps or installs are read where they are."""
from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import tempfile
from typing import Dict, List

from . import gitutil, tools
from .errors import CheckError, Finding

INI = ".vale.ini"
LINE = re.compile(r"^(?P<file>.+?):(?P<line>\d+):\d+:(?P<rule>[^:]+):(?P<msg>.*)$")
VALE_VERSION = tools.VALE_VERSION  # the one release run: the binary `install-tools` put in the tools folder
ANSI = re.compile(r"\x1b\[[0-9;]*m")
GRAMMAR_NOTICE = re.compile(r'^W101 grammar "[^"]+" is not installed')
STYLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "styles")
DEFAULT_CONFIG = os.path.join(STYLES, "default.ini")  # for a repository with no .vale.ini
STYLES_PATH_LINE = re.compile(r"^[ \t]*StylesPath[ \t]*=[ \t]*(?P<path>[^\r\n]*?)[ \t]*$", re.M)


def _timeout() -> int:
    from .engine import timeout_seconds
    return timeout_seconds()


def _refuse_warnings(stderr: bytes) -> None:
    """Vale skips a rule it cannot run and only warns, so any warning but the grammar notice is an error. Vale's own
    `--no-skip` refuses the same faults, and also a repository that lacks a grammar for one of its code blocks."""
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


def _styles_folder(root: str, value: str) -> str:
    """The folder a StylesPath value names, as Vale reads it: quotes and an inline comment are not part of it."""
    quoted = re.match(r"""(?P<q>[`"'])(?P<path>.*?)(?P=q)""", value)
    path = quoted.group("path") if quoted else re.split(r"\s[#;]", value)[0].strip()
    return os.path.normpath(os.path.join(root, os.path.expanduser(path)))


def _set_up(exe: str, root: str, snap: str) -> None:
    """Make the staged .vale.ini in `snap` work there: its StylesPath stays the repository's own folder, which Git
    ignores and which holds the installed grammars. Installs what is missing; offline when nothing changed."""
    ini = os.path.join(snap, INI)
    if os.path.islink(ini):  # writing through it would change the file it points at
        raise CheckError(".vale.ini is a link; put the file itself there")
    with open(ini, encoding="utf-8") as fh:
        text = fh.read()
    found = STYLES_PATH_LINE.search(text)
    if not found:
        raise CheckError(".vale.ini has no StylesPath; set one (grammars are installed there), e.g. StylesPath = .vale/styles")
    styles = _styles_folder(root, found.group("path"))
    if "`" in styles or "\n" in styles:
        raise CheckError("vale cannot read a StylesPath with a backtick or a line break: %r" % styles)
    with open(ini, "w", encoding="utf-8") as fh:
        fh.write(text[:found.start("path")] + "`" + styles + "`" + text[found.end("path"):])
    os.makedirs(styles, exist_ok=True)
    try:
        proc = subprocess.run([exe, "sync", "--if-needed"], cwd=snap, capture_output=True, timeout=_timeout(), env=environment())
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError("vale sync failed: %s" % exc)
    if proc.returncode != 0:
        raise CheckError("vale sync failed: installing grammars needs network access once")


def check_vale(ctx) -> List[Finding]:
    conf = ctx.settings.data.get("vale", {})
    globs = conf.get("globs", ["*.md"])
    exclude = conf.get("exclude", [])
    tracked = gitutil.index_paths(ctx.root)
    chosen = [p for p in tracked if any(fnmatch.fnmatchcase(p, g) for g in globs) and not any(fnmatch.fnmatchcase(p, e) for e in exclude)]
    if not chosen:
        return []
    if not os.path.isfile(tools.tool_path("vale")) and "CONTRIBUTING.md" in tracked and not os.environ.get("CI"):
        sys.stderr.write("NOTICE: vale is not installed: skipping the house style check, which CI runs (%s)\n"
                         % tools.install_command(ctx.root))
        return []
    exe = tools.require("vale", ctx.root)  # never one on PATH: a newer one passes text that CI then flags
    command = [exe, "--output=line"]
    with tempfile.TemporaryDirectory(prefix="commit-checks-vale-") as snap:
        gitutil.export_paths(ctx.root, chosen + [INI] * (INI in tracked and INI not in chosen), snap)
        if INI in tracked:
            _set_up(exe, ctx.root, snap)
        else:
            command.append("--config=" + DEFAULT_CONFIG)
        files = [p for p in chosen if os.path.isfile(os.path.join(snap, p))]  # not a submodule's folder, nor a link to a file left out
        return [f for f in _alerts(command, files, snap) if not ctx.allowed(f)]


def _alerts(command: List[str], files: List[str], folder: str) -> List[Finding]:
    out: List[Finding] = []
    for i in range(0, len(files), 200):
        batch = files[i:i + 200]
        try:
            proc = subprocess.run(command + batch, cwd=folder, capture_output=True, timeout=_timeout(), env=environment())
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
    return out

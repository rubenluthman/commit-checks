"""Pinned tools: one exact, checksummed release of each scanner, installed where the engine looks for it.

A package manager follows the latest release, which would break every repository's commits at each upstream
release; the engine therefore runs only the binary that `install-tools` put here, never one found on PATH.
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
from typing import Callable, Dict, Optional

from .errors import CheckError

BETTERLEAKS_VERSION = "2.0.3"
_URL = "https://github.com/betterleaks/betterleaks/releases/download/v{v}/betterleaks_{v}_{platform}.tar.gz"
# name -> {version, member, platforms: {platform: SHA-256 of the tarball}}; the hashes match the release's checksums.txt.
TOOLS: Dict[str, dict] = {
    "betterleaks": {
        "version": BETTERLEAKS_VERSION,
        "member": "betterleaks",
        "url": _URL,
        "platforms": {
            "darwin_arm64": "66b4ee570aeb0a8183503c89f39c5f619a526756ddc07ceaf67e7903754b7fce",
            "darwin_x64": "3a6dd8b2ccef0d6afedb5cffa32b5fcdafd19dda249f4df6a7366ab3f3c364a4",
            "linux_x64": "08300905d9c526a19712779ba05084a734ed9fdcc633da72a8ec4a708a6ba2ac",
            "linux_arm64": "8790663ed57553f56aa8b750773c745fc900a5bf88055a224317fea37f096927",
        },
    },
}
FETCH_TIMEOUT = 300


def tools_dir() -> str:
    return os.environ.get("COMMIT_CHECKS_TOOLS_DIR") or os.path.join(os.path.expanduser("~"), ".cache", "commit-checks", "tools")


def tool_path(name: str) -> str:
    spec = TOOLS[name]
    return os.path.join(tools_dir(), name, spec["version"], spec["member"])


def current_platform() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(machine)
    if system not in ("darwin", "linux") or arch is None:
        raise CheckError("no pinned tool build for %s %s" % (platform.system(), platform.machine()))
    return "%s_%s" % (system, arch)


def _curl(url: str, dest: str) -> None:
    try:
        proc = subprocess.run(["curl", "-sSfL", "--proto", "=https", "--max-time", str(FETCH_TIMEOUT), "-o", dest, url],
                              capture_output=True, timeout=FETCH_TIMEOUT + 30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError("download failed: %s" % exc)
    if proc.returncode != 0:
        raise CheckError("download failed (curl exit %d): %s" % (proc.returncode, proc.stderr.decode("utf-8", "replace").strip()[:200]))


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _reports_version(path: str, want: str) -> bool:
    try:
        proc = subprocess.run([path, "version"], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.decode("utf-8", "replace").strip().lstrip("v") == want


def install(name: str, fetch: Optional[Callable[[str, str], None]] = None, plat: Optional[str] = None) -> str:
    """Install one pinned tool. Returns a message; any failure raises CheckError and leaves nothing at the target."""
    if name not in TOOLS:
        raise CheckError("unknown tool: %s" % name)
    spec = TOOLS[name]
    plat = plat or current_platform()
    want_hash = spec["platforms"].get(plat)
    if want_hash is None:
        raise CheckError("no pinned %s build for %s" % (name, plat))
    target = tool_path(name)
    if os.path.isfile(target) and _reports_version(target, spec["version"]):
        return "%s %s is already installed: %s" % (name, spec["version"], target)
    url = spec["url"].format(v=spec["version"], platform=plat)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="commit-checks-tool-") as tmp:
        archive = os.path.join(tmp, "tool.tar.gz")
        (fetch or _curl)(url, archive)
        if not os.path.isfile(archive):
            raise CheckError("download wrote no file: %s" % url)
        if _sha256(archive) != want_hash:
            raise CheckError("%s: the download does not match the pinned SHA-256 (%s)" % (name, url))
        fd, staged = tempfile.mkstemp(prefix=".betterleaks-", dir=os.path.dirname(target))  # unique: installs may race
        os.close(fd)
        try:
            try:
                with tarfile.open(archive) as tf:
                    member = tf.getmember(spec["member"])
                    if not member.isreg():
                        raise CheckError("%s: %s in the archive is not a regular file" % (name, spec["member"]))
                    with tf.extractfile(member) as src, open(staged, "wb") as out:
                        shutil.copyfileobj(src, out)
            except KeyError:
                raise CheckError("%s: the archive has no %s" % (name, spec["member"]))
            except (tarfile.TarError, OSError) as exc:
                raise CheckError("%s: cannot unpack the archive: %s" % (name, exc))
            os.chmod(staged, 0o755)
            if not _reports_version(staged, spec["version"]):
                raise CheckError("%s: the downloaded binary does not report version %s" % (name, spec["version"]))
            os.replace(staged, target)
        finally:
            if os.path.lexists(staged):
                os.remove(staged)
    return "installed %s %s: %s" % (name, spec["version"], target)


def main(argv) -> int:
    if argv:
        raise CheckError("install-tools takes no arguments")
    for name in TOOLS:
        print(install(name))
    return 0

"""npm-installed: installed npm packages must match the version in each tracked package-lock.json."""
from __future__ import annotations

import json
import os
import sys
from typing import List

from . import gitutil
from .errors import CheckError, Finding

LOCKFILE = "package-lock.json"
RULE = "npm-installed"


def _load_lock(full: str, rel: str) -> dict:
    try:
        with open(full, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise CheckError("%s cannot be read as JSON: %s" % (rel, exc))
    packages = data.get("packages") if isinstance(data, dict) else None
    if not isinstance(packages, dict):
        raise CheckError("%s has no packages object (lockfileVersion 1 from npm 6); reinstall with npm 7 or later to rewrite it" % rel)
    return packages


def _installed_version(pkg_json: str):
    """The installed version, or None when the copy is broken."""
    try:
        with open(pkg_json, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    version = data.get("version") if isinstance(data, dict) else None
    return version if isinstance(version, str) and version else None


def check_npm_installed(ctx) -> List[Finding]:
    locks = [p for p in gitutil.index_paths(ctx.root) if p == LOCKFILE or p.endswith("/" + LOCKFILE)]
    out: List[Finding] = []
    for rel in sorted(locks):
        folder = os.path.dirname(rel)
        prefix = folder + "/" if folder else ""
        base = os.path.join(ctx.root, folder) if folder else ctx.root
        packages = _load_lock(os.path.join(ctx.root, rel), rel)
        if not os.path.isdir(os.path.join(base, "node_modules")):
            sys.stderr.write("NOTICE: npm-installed: no node_modules beside %s; nothing installed to compare (CI installs with npm ci)\n" % rel)
            continue
        for key, entry in sorted(packages.items()):
            if key == "" or "node_modules/" not in key or not isinstance(entry, dict) or entry.get("link") is True:
                continue
            want = entry.get("version")
            if not isinstance(want, str) or not want:
                raise CheckError("%s: entry %s has no version" % (rel, key))
            path = prefix + key
            pkg_json = os.path.join(base, key, "package.json")
            if not os.path.isfile(pkg_json):
                if entry.get("optional") is True or entry.get("devOptional") is True:
                    continue
                detail = "%s has %s, not installed; run npm ci" % (rel, want)
            else:
                have = _installed_version(pkg_json)
                if have is None:
                    detail = "%s has %s, installed copy is broken (package.json unreadable or without a version); run npm ci" % (rel, want)
                elif have != want:
                    detail = "%s has %s, installed %s; run npm ci" % (rel, want, have)
                else:
                    continue
            f = Finding(RULE, path, 0, detail, RULE)
            if not ctx.allowed(f):
                out.append(f)
    return out

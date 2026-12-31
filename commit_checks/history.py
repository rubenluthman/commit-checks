"""history: scan the whole history of a repository before it becomes public."""
from __future__ import annotations

import bisect
from typing import List

from . import checks, engine, gitutil, names, privaterepos
from .errors import CheckError, Finding

MESSAGES = "commit messages"
# What a published commit may keep, because only a rewrite of published history takes it out. A secret is not here:
# it is still valid until someone revokes it.
PUBLISHED = ("private-names", "home-paths", "emails")


def _messages(ctx, pn: List[str], named: dict) -> List[Finding]:
    """The findings in every commit's message and addresses, each with its commit, and those in `named`."""
    log = gitutil.run(["log", "--all", "-z", "--format=%H%n%an <%ae>%n%cn <%ce>%n%B%n----"], ctx.root).stdout.decode("utf-8", "surrogateescape")
    commits = [text for text in log.split("\0") if text]
    starts = [1]  # the line each commit's text starts on
    for text in commits:
        starts.append(starts[-1] + text.count("\n") + 1)
    found = engine.scan_text(MESSAGES, "\n".join(commits), pn, named)
    return [f._replace(commit=commits[bisect.bisect_right(starts, f.line) - 1].split("\n", 1)[0]) if f.path == MESSAGES and f.line else f
            for f in found]


def scan_history(ctx) -> List[Finding]:
    """Every commit's changes, file names, message, author and committer address, and every tag's message. The names of
    tags and branches too. Always strict."""
    pn = privaterepos.all_names(ctx.root, ctx.settings)
    published = names.published_commits()
    out: List[Finding] = []
    out += engine.scan_range(ctx.root, "--all", pn)
    tags = gitutil.run(["for-each-ref", "--format=%(refname)%n%(contents)%n%(taggername) %(taggeremail)%n----", "refs/tags"], ctx.root).stdout.decode("utf-8", "surrogateescape")
    refs = gitutil.run(["for-each-ref", "--format=%(refname)", "refs/tags", "refs/heads", "refs/remotes"], ctx.root).stdout
    named = dict.fromkeys(gitutil.range_paths(ctx.root, "--all", published), checks.FILE_NAME)
    named.update(dict.fromkeys(refs.decode("utf-8", "surrogateescape").split(), checks.REF_NAME))
    out += _messages(ctx, pn, named)
    out += engine.scan_text("tag messages", tags, pn)
    out = [f for f in privaterepos.explain(out, ctx.root) if not (f.commit in published and f.check in PUBLISHED)]
    out = [f._replace(detail="%s, commit %s" % (f.detail, f.commit)) if f.commit else f for f in out]
    rows = gitutil.run(["log", "--all", "--format=%h%x09%ae%x09%ce"], ctx.root).stdout.decode("utf-8", "replace").splitlines()
    for row in rows:
        parts = row.split("\t")
        if len(parts) != 3:
            raise CheckError("unexpected git log line")
        if not checks.address_ok(parts[1], ctx) or not checks.address_ok(parts[2], ctx, committer=True):
            out.append(Finding("author-emails", "commit " + parts[0], 0, "address is not the noreply address", "author-emails"))
    tagger = gitutil.run(["for-each-ref", "--format=%(taggeremail)", "refs/tags"], ctx.root).stdout.decode("utf-8", "replace").splitlines()
    for addr in tagger:
        addr = addr.strip("<>")
        if addr and not checks.address_ok(addr, ctx):
            out.append(Finding("author-emails", "tag", 0, "tagger address is not the noreply address", "author-emails"))
            break
    return [f for f in out if not ctx.allowed(f)]

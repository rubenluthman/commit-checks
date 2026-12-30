"""history: scan the whole history of a repository before it becomes public."""
from __future__ import annotations

from typing import List

from . import checks, engine, gitutil, names
from .errors import CheckError, Finding


def scan_history(ctx) -> List[Finding]:
    """Every commit's changes, file names, message, author and committer address, and every tag's message. The names of
    tags and branches too. Always strict."""
    pn = names.for_repository(ctx.settings)
    out: List[Finding] = []
    out += engine.scan_range(ctx.root, "--all", pn)
    log = gitutil.run(["log", "--all", "--format=%H%n%an <%ae>%n%cn <%ce>%n%B%n----"], ctx.root).stdout.decode("utf-8", "surrogateescape")
    tags = gitutil.run(["for-each-ref", "--format=%(refname)%n%(contents)%n%(taggername) %(taggeremail)%n----", "refs/tags"], ctx.root).stdout.decode("utf-8", "surrogateescape")
    refs = gitutil.run(["for-each-ref", "--format=%(refname)", "refs/tags", "refs/heads", "refs/remotes"], ctx.root).stdout
    named = dict.fromkeys(gitutil.range_paths(ctx.root, "--all"), checks.FILE_NAME)
    named.update(dict.fromkeys(refs.decode("utf-8", "surrogateescape").split(), checks.REF_NAME))
    out += engine.scan_text("commit messages", log, pn, named)
    out += engine.scan_text("tag messages", tags, pn)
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

"""A stable name for the scanned project, so an approval belongs to one project (ADR 0017).

`ScanResult.source` is whatever the user typed, often just `.`, so it cannot tell two local
projects apart. The identity is the GitHub repository when there is one, whether it was scanned
from its URL or from a clone, plus the folder inside it for a scan of part of a repository.
Any other folder is named by a digest of its full path: findings files get shared, so the path
itself stays out of them. Such an identity changes when the folder moves.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from vexproof.gitcmd import GitError, run_git

# https (with or without credentials), ssh:// and scp-like remotes; only owner and name are kept
_GITHUB_REMOTE = re.compile(
    r"^(?:https?://(?:[^/@]*@)?|ssh://git@|git@)github\.com(?::22)?[/:]"
    r"(?P<owner>[A-Za-z0-9-]{1,39})/(?P<repo>[A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$",
    re.IGNORECASE,
)


def github_id(url: str) -> str | None:
    match = _GITHUB_REMOTE.match(url.strip())
    if match is None:
        return None
    return f"pkg:github/{match['owner'].lower()}/{match['repo'].lower()}"


def project_id(target: str, repo: Path) -> str:
    """The identity of `target`, which is a GitHub URL or the local folder `repo`."""
    if target.startswith("https://"):
        found = github_id(target)
        if found:
            return found
    folder = repo.resolve()
    try:
        remote = run_git(["config", "--get", "remote.origin.url"], folder)
        inside = run_git(["rev-parse", "--show-prefix"], folder).strip("/")
    except GitError:  # not a repository, or one with no origin
        remote = inside = ""
    found = github_id(remote)
    if found:
        return f"{found}#{inside}" if inside else found
    digest = hashlib.sha256(str(folder).encode()).hexdigest()[:16]
    return f"local:{folder.name}:{digest}"

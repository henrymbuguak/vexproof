"""What every report needs to know about the scan, and how to name the scanned project."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePath
from urllib.parse import quote

from vexproof.domain import Finding, ServiceProfile, Verdict

_GITHUB = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


@dataclass(frozen=True)
class ReportContext:
    source: str
    commit: str | None
    findings: tuple[Finding, ...]
    generated_at: datetime
    tooling: str
    profile: ServiceProfile | None = None
    # finding id -> the approval that covers its clear now (ADR 0017). Empty unless the caller
    # looked them up, so a report that forgets to can only export too few clears, never too many
    approvals: Mapping[str, str] = field(default_factory=dict)
    # finding id -> the draft in which a person rejected its clear, with no newer draft since
    rejections: Mapping[str, str] = field(default_factory=dict)
    # finding id -> why an earlier approval of it no longer counts, for the reader only
    lapsed: Mapping[str, str] = field(default_factory=dict)

    @property
    def product(self) -> str:
        """Package URL of the scanned project: pkg:github/<owner>/<repo>@<commit> when known."""
        return product_purl(self.source, self.commit)


def awaiting_approval(context: ReportContext) -> int:
    """Clears nobody has decided: exported as under_investigation, like the rejected ones."""
    return sum(
        1
        for f in context.findings
        if f.verdict is Verdict.NOT_AFFECTED
        and f.id not in context.approvals
        and f.id not in context.rejections
    )


def product_purl(source: str, commit: str | None) -> str:
    version = f"@{quote(commit, safe='')}" if commit else ""
    match = _GITHUB.match(source)
    if match:
        owner, repo = (quote(part.lower(), safe=".-_") for part in match.groups())
        return f"pkg:github/{owner}/{repo}{version}"
    name = PurePath(source.rstrip("/\\")).name or "project"
    return f"pkg:generic/{quote(name.lower(), safe='.-_')}{version}"


def package_purl(finding: Finding) -> str:
    package = finding.package
    if package.purl:
        return package.purl
    return f"pkg:pypi/{quote(package.name, safe='.-_')}@{quote(package.version, safe='.+!')}"


def short_symbol(qualname: str) -> str:
    """The last two parts of a dotted name: `IcoFile.frame`, `numberformat.format`."""
    return ".".join(qualname.split(".")[-2:])

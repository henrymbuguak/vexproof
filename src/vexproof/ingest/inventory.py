"""The inventory: every package the project installs, each saying how it was found (ADR 0024).

Syft and the exact pins of requirements files name what a project lists. pip installs more:
the dependencies of what is listed, and whatever a deploy file installs by name. When an index
is given, each requirements file that no other file includes is resolved, together with the
deploy files' packages, to what pip would have installed at the end of the commit's day, for the
Python the project states (`python.py`). Each root is resolved on its own, as `pip install -r`
would be, so a development file that pins differently cannot break the production one.

If a root cannot be resolved, or a resolved package's dependencies cannot be read, the inventory
is incomplete in a way nobody can see, and `blockers` says so: no clear may rest on the import
closure then, since a package missing from it could import anything.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

import structlog

from vexproof.domain import Package
from vexproof.domain.models import Found
from vexproof.ingest.python import ProjectPython
from vexproof.ingest.requirements import RequirementsRead
from vexproof.ingest.resolve import Index, Target, resolve

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Inventory:
    packages: tuple[Package, ...]
    blockers: tuple[str, ...] = ()  # why no clear can rest on the closure
    python: str | None = None  # the Python resolved for, and where the project states it
    cutoff: str | None = None  # the end of the commit's day, ISO 8601
    unresolved: Mapping[str, str] = field(default_factory=dict)  # package -> why
    fallbacks: tuple[str, ...] = ()  # packages whose every file postdates the cutoff


def merge(
    listed: Iterable[Package],
    read: RequirementsRead,
    direct: frozenset[str],
    resolved: Iterable[tuple[str, str]] = (),
) -> tuple[Package, ...]:
    """One package per (name, version): Syft's, then requirement pins, then resolved ones."""
    found: dict[tuple[str, str], Package] = {}
    for package in listed:
        found.setdefault((package.name, package.version), package)
    pins = set(read.pins)
    for name, version in sorted(pins | set(resolved)):
        key = (name, version)
        how: Found = "pinned" if key in pins else "resolved"
        if key in found:
            if found[key].found in {None, "syft"}:
                found[key] = found[key].model_copy(update={"found": how})
            continue
        found[key] = Package(
            name=name,
            version=version,
            direct=name in direct,
            purl=f"pkg:pypi/{name}@{version}",
            found=how,
        )
    return tuple(sorted(found.values(), key=lambda p: (p.name, p.version)))


def resolve_roots(
    read: RequirementsRead,
    deploy: Mapping[str, list[str]],
    *,
    index: Index,
    python: ProjectPython,
    cutoff: datetime,
) -> tuple[set[tuple[str, str]], list[str], dict[str, str], list[str]]:
    """(resolved (name, version)s, blockers, unresolved package -> reason, fallbacks)."""
    extra = [r for reqs in deploy.values() for r in reqs]
    roots = dict(read.roots)
    if not roots and extra:
        roots = {"deploy files": []}
    resolved: set[tuple[str, str]] = set()
    blockers: list[str] = []
    unresolved: dict[str, str] = {}
    fallbacks: list[str] = []
    target = Target(python.version)
    for root, lines in sorted(roots.items()):
        result = resolve([*lines, *extra], index=index, target=target, cutoff=cutoff)
        if result.failure is not None:
            blockers.append(
                f"the packages {root} installs could not be resolved ({result.failure}), "
                "so the inventory may be missing some"
            )
            continue
        resolved |= {(str(n), str(r.version)) for n, r in result.packages.items()}
        for package, why in result.unresolved.items():
            unresolved.setdefault(str(package), why)
        fallbacks += [f for f in result.fallbacks if f not in fallbacks]
    for name, reason in sorted(unresolved.items()):
        blockers.append(
            f"the dependencies of {name} could not be read ({reason}), so packages it "
            "installs may be missing from the inventory"
        )
    log.info(
        "inventory_resolved",
        roots=len(roots),
        packages=len(resolved),
        unresolved=len(unresolved),
        python=str(python.version),
        python_source=python.source,
        cutoff=cutoff.isoformat(),
    )
    return resolved, blockers, unresolved, fallbacks

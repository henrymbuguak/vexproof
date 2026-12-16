"""The inventory: every package the project installs, each saying how it was found (ADR 0024).

Syft and the exact pins of requirements files name what a project lists. pip installs more:
the dependencies of what is listed, and whatever a deploy file installs by name. When an index
is given, each requirements file that no other file includes is resolved, together with the
deploy files' packages, to what pip would have installed at the end of the commit's day, for the
Python the project states, or each Python it could have run on (`python.py`). Each root is
resolved on its own, as `pip install -r` would be, so a development file that pins differently
cannot break the production one.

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
    notes: tuple[str, ...] = ()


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


@dataclass(frozen=True, slots=True)
class RootsResolved:
    packages: frozenset[tuple[str, str]]  # (name, version)
    blockers: tuple[str, ...]
    unresolved: Mapping[str, str]  # package -> why its dependencies could not be read
    fallbacks: tuple[str, ...]
    notes: tuple[str, ...]  # versions of Python a root does not install on, so left out


def resolve_roots(
    read: RequirementsRead,
    deploy: Mapping[str, list[str]],
    *,
    index: Index,
    python: ProjectPython,
    cutoff: datetime,
) -> RootsResolved:
    """Every package pip would install for each root, on each of the project's Pythons.

    When the project states its Python, a root that does not resolve blocks every clear. When
    the Python is only inferred from the date, a version the root does not resolve on is one the
    project cannot have run on, so it is left out (and noted); the root blocks only if it
    resolves on none of them.
    """
    extra = [r for reqs in deploy.values() for r in reqs]
    roots = dict(read.roots)
    if not roots and extra:
        roots = {"deploy files": []}
    resolved: set[tuple[str, str]] = set()
    blockers: list[str] = []
    unresolved: dict[str, str] = {}
    fallbacks: list[str] = []
    notes: list[str] = []
    for root, lines in sorted(roots.items()):
        failures: dict[str, str] = {}
        for version in python.versions:
            result = resolve([*lines, *extra], index=index, target=Target(version), cutoff=cutoff)
            if result.failure is not None:
                failures[str(version)] = result.failure
                continue
            resolved |= {(str(n), str(r.version)) for n, r in result.packages.items()}
            for package, why in result.unresolved.items():
                unresolved.setdefault(str(package), why)
            fallbacks += [f for f in result.fallbacks if f not in fallbacks]
        if not failures:
            continue
        if python.stated or len(failures) == len(python.versions):
            why = "; ".join(f"Python {v}: {f}" for v, f in failures.items())
            blockers.append(
                f"the packages {root} installs could not be resolved ({why}), "
                "so the inventory may be missing some"
            )
        else:
            notes.append(
                f"{root} does not resolve on Python {', '.join(failures)}, so the project "
                "cannot have run there; left out"
            )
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
        python=str(python),
        cutoff=cutoff.isoformat(),
    )
    return RootsResolved(
        frozenset(resolved), tuple(blockers), unresolved, tuple(fallbacks), tuple(notes)
    )

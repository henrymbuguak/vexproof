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
from dataclasses import dataclass, field, replace
from datetime import datetime

import structlog
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from vexproof.domain import Package
from vexproof.domain.models import Found
from vexproof.ingest.outside import outside_blocker
from vexproof.ingest.own import OwnRequirements
from vexproof.ingest.python import ProjectPython
from vexproof.ingest.requirements import RequirementsRead
from vexproof.ingest.resolve import Index, Target, resolve

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Inventory:
    packages: tuple[Package, ...]
    blockers: tuple[str, ...] = ()  # why no clear can rest on the closure
    outside: tuple[str, ...] = ()  # packages installed from outside PyPI, so not read (ADR 0032)
    python: str | None = None  # the Python resolved for, and where the project states it
    cutoff: str | None = None  # the end of the commit's day, ISO 8601
    unresolved: Mapping[str, str] = field(default_factory=dict)  # package -> why
    fallbacks: tuple[str, ...] = ()  # packages whose every file postdates the cutoff
    notes: tuple[str, ...] = ()


def not_read(outside: Iterable[str], folders: Mapping[str, str]) -> tuple[str, ...]:
    """Why no clear can rest on the closure when the project installs code that is not on PyPI."""
    names = sorted(set(outside))
    blockers = [outside_blocker(names)] if names else []
    blockers += [
        f"{file} installs the folder {folder}, and what that requires is not read, so the "
        "inventory may be missing some packages"
        for folder, file in sorted(folders.items())
    ]
    return tuple(blockers)


def merge(
    listed: Iterable[Package],
    read: RequirementsRead,
    direct: frozenset[str],
    resolved: Iterable[tuple[str, str]] = (),
    locked: Iterable[tuple[str, str]] = (),
) -> tuple[Package, ...]:
    """One package per (name, version): Syft's, then locked, pinned and resolved ones. Each says
    the most direct way it was found: a lockfile, then an exact pin, then resolution."""
    found: dict[tuple[str, str], Package] = {}
    for package in listed:
        found.setdefault((package.name, package.version), package)
    pins = set(read.pins)
    locks = set(locked)
    for name, version in sorted(pins | locks | set(resolved)):
        key = (name, version)
        how: Found = "locked" if key in locks else "pinned" if key in pins else "resolved"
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


def without_ranges(listed: Iterable[Package]) -> tuple[tuple[Package, ...], tuple[str, ...]]:
    """Syft's packages without those it read from a range: it reports `Django==3.2.*` in a setup
    script as version `3.2.`, which no release has. With a note naming what was dropped."""
    packages = tuple(listed)
    ranges = sorted({p.name for p in packages if p.version.endswith(".")})
    kept = tuple(p for p in packages if not p.version.endswith("."))
    note = f"{', '.join(ranges)}: Syft read a range such as ==1.2.* as a version; left out"
    return kept, (note,) if ranges else ()


@dataclass(frozen=True, slots=True)
class OwnAdded:
    read: RequirementsRead
    deploy: dict[str, list[str]]
    names: frozenset[str]  # packages the project itself declares
    blockers: tuple[str, ...]
    notes: tuple[str, ...]


def add_own(
    read: RequirementsRead,
    deploy: Mapping[str, list[str]],
    declared: Iterable[OwnRequirements],
    *,
    needed: bool,
) -> OwnAdded:
    """Add what the project's own metadata requires to what is resolved.

    With no requirements file the metadata is a root of its own. Beside one, only the packages
    that file does not name are added, to be installed with it: compiled pins stay as they are.
    `needed` says that the project itself is what gets installed, or that nothing else lists its
    packages, so metadata that cannot be read must block.
    """
    roots, rest = dict(read.roots), {f: list(reqs) for f, reqs in deploy.items()}
    names: set[str] = set()
    blockers: list[str] = []
    notes: list[str] = []
    for own in declared:
        if own.unreadable is not None:
            what = f"the packages {own.file} installs could not be read ({own.unreadable})"
            # a setup script that takes its list from a requirements file adds nothing to that file
            if needed and not own.mentions & set(read.files):
                blockers.append(f"{what}, so the inventory may be missing some")
            else:
                notes.append(f"{what}; the project's other files list its packages")
            continue
        names |= own.names
        if not read.roots:
            if own.lines:
                roots[own.file] = list(own.lines)
        elif added := own.without(read.names):
            rest[own.file] = added
        if own.left_out:
            notes.append(
                f"no file read here installs the extras {', '.join(own.left_out)} of {own.file}; "
                "left out"
            )
    return OwnAdded(
        replace(read, roots=roots), rest, frozenset(names), tuple(blockers), tuple(notes)
    )


def not_locked(
    read: RequirementsRead, deploy: Mapping[str, list[str]], names: set[str]
) -> tuple[RequirementsRead, dict[str, list[str]]]:
    """The requirement lines and deploy installs naming a package no lockfile has: what is left
    to resolve when the project locks its packages (ADR 0024)."""

    def keep(line: str) -> bool:
        try:
            return str(canonicalize_name(Requirement(line).name)) not in names
        except InvalidRequirement:
            return True

    roots = {
        root: kept for root, lines in read.roots.items() if (kept := list(filter(keep, lines)))
    }
    rest = {f: kept for f, reqs in deploy.items() if (kept := list(filter(keep, reqs)))}
    return replace(read, roots=roots), rest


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

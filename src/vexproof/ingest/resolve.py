"""Resolve a project's requirements to the full set pip would install, as of a cutoff (ADR 0024).

Requirements files usually pin only what a project names, while pip installs those packages'
dependencies too, so an inventory of pins misses most of what runs. This module resolves the
requirements, pins and ranges alike, the way pip does: with resolvelib (pip's own resolver), the
newest version first, but only among files PyPI had published by the cutoff (the end of the
pinned commit's day), for CPython on Linux at the project's Python version.

Dependencies are read as data (`metadata.py`), never by building a package. A package whose
dependencies cannot be read stays in the result with the reason in `unresolved`: it may install
anything, so the caller must not treat the resolved set as complete.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

import structlog
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import SpecifierSet
from packaging.tags import Tag, compatible_tags, cpython_tags
from packaging.utils import NormalizedName, canonicalize_name
from packaging.version import Version
from resolvelib import AbstractProvider, BaseReporter, ResolutionImpossible, Resolver
from resolvelib.resolvers import ResolutionTooDeep

from vexproof.ingest.metadata import Requires, Unreadable

log = structlog.get_logger(__name__)

GLIBC = (2, 28)  # Debian buster, the base of the python:<minor>-buster images
MAX_ROUNDS = 20_000


@dataclass(frozen=True, slots=True)
class IndexFile:
    """One file of a release, as a package index lists it."""

    filename: str
    url: str
    version: Version
    kind: Literal["wheel", "sdist"]
    tags: frozenset[Tag] = frozenset()  # a wheel's tags; empty for an sdist
    upload_time: datetime | None = None
    requires_python: str | None = None
    yanked: bool = False
    sha256: str | None = None
    has_metadata: bool = False  # the index serves the wheel's METADATA on its own (PEP 658)
    size: int | None = None


class Index(Protocol):
    def files(self, name: NormalizedName) -> Sequence[IndexFile]:
        """Every file of every release of `name`, as listed now; empty if there is no such
        project."""
        ...

    def requires(
        self, name: NormalizedName, file: IndexFile, python: tuple[int, int]
    ) -> Requires | Unreadable:
        """The dependencies of the release `file` belongs to, read from that file; `python`
        decides a setup script's version tests."""
        ...


@dataclass(frozen=True, slots=True)
class Target:
    """Where the packages are installed: CPython `python` (major.minor) on Linux x86_64."""

    python: Version

    @property
    def environment(self) -> dict[str, str]:
        version = f"{self.python.major}.{self.python.minor}"
        return {
            "implementation_name": "cpython",
            "implementation_version": f"{version}.0",
            "os_name": "posix",
            "platform_machine": "x86_64",
            "platform_python_implementation": "CPython",
            "platform_release": "",
            "platform_system": "Linux",
            "platform_version": "",
            "python_full_version": f"{version}.0",
            "python_version": version,
            "sys_platform": "linux",
        }

    @property
    def tags(self) -> frozenset[Tag]:
        version = (self.python.major, self.python.minor)
        platforms = [f"manylinux_{GLIBC[0]}_{m}_x86_64" for m in range(GLIBC[1], 4, -1)]
        platforms += ["manylinux2014_x86_64", "manylinux2010_x86_64", "manylinux1_x86_64"]
        platforms += ["linux_x86_64"]
        tags = set(cpython_tags(version, platforms=platforms))
        tags |= set(compatible_tags(version, f"cp{version[0]}{version[1]}", platforms))
        return frozenset(tags)


@dataclass(frozen=True, slots=True)
class Resolved:
    name: NormalizedName
    version: Version
    source: str  # where its dependencies were read from, or "unreadable"


@dataclass(slots=True)
class Resolution:
    """The installed set, or why there is none."""

    packages: dict[NormalizedName, Resolved] = field(default_factory=dict)
    unresolved: dict[NormalizedName, str] = field(default_factory=dict)  # name -> reason
    failure: str | None = None  # the requirements could not be resolved at all
    fallbacks: list[str] = field(default_factory=list)  # projects whose files all postdate cutoff


# --- requirements and candidates ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Requirement:
    name: NormalizedName
    extras: frozenset[str]
    specifier: SpecifierSet

    @property
    def key(self) -> str:
        return _key(self.name, self.extras)


@dataclass(frozen=True, slots=True)
class _Candidate:
    name: NormalizedName
    extras: frozenset[str]
    version: Version
    file: IndexFile

    @property
    def key(self) -> str:
        return _key(self.name, self.extras)


def _key(name: str, extras: frozenset[str]) -> str:
    return f"{name}[{','.join(sorted(extras))}]" if extras else name


def parse(lines: Iterable[str], environment: Mapping[str, str]) -> list[_Requirement]:
    """Requirement strings whose markers hold in `environment`; invalid lines are skipped."""
    found = []
    for line in lines:
        try:
            req = Requirement(line)
        except InvalidRequirement:
            log.warning("requirement_invalid", requirement=line)
            continue
        if req.url:
            continue
        if req.marker and not req.marker.evaluate({**environment, "extra": ""}):
            continue
        found.append(_requirement(req))
    return found


def _requirement(req: Requirement) -> _Requirement:
    extras = frozenset(str(canonicalize_name(e)) for e in req.extras)
    return _Requirement(canonicalize_name(req.name), extras, req.specifier)


class _Provider(AbstractProvider[_Requirement, _Candidate, str]):
    def __init__(self, index: Index, target: Target, cutoff: datetime) -> None:
        self._index = index
        self._target = target
        self._tags = target.tags
        self._environment = target.environment
        self._cutoff = cutoff
        self._python = (target.python.major, target.python.minor)
        self._files: dict[NormalizedName, dict[Version, list[IndexFile]]] = {}
        self._requires: dict[tuple[NormalizedName, Version], Requires | Unreadable] = {}
        self.fallbacks: list[str] = []

    # resolvelib interface

    def identify(self, requirement_or_candidate: _Requirement | _Candidate) -> str:
        return requirement_or_candidate.key

    def get_preference(
        self,
        identifier: str,
        resolutions: Mapping[str, _Candidate],
        candidates: Mapping[str, Iterator[_Candidate]],
        information: Mapping[str, Iterator[Any]],
        backtrack_causes: Sequence[Any],
    ) -> tuple[bool, bool, str]:
        pinned = any(
            any(s.operator in {"==", "==="} for s in info.requirement.specifier)
            for info in information[identifier]
        )
        causes = {c.requirement.name for c in backtrack_causes}
        return (identifier.split("[", maxsplit=1)[0] not in causes, not pinned, identifier)

    def find_matches(
        self,
        identifier: str,
        requirements: Mapping[str, Iterator[_Requirement]],
        incompatibilities: Mapping[str, Iterator[_Candidate]],
    ) -> list[_Candidate]:
        reqs = list(requirements[identifier])
        if not reqs:
            return []
        name, extras = reqs[0].name, reqs[0].extras
        bad = {c.version for c in incompatibilities[identifier]}
        matches = []
        for version, files in sorted(self._versions(name).items(), reverse=True):
            if version in bad or not all(self._allows(r, version) for r in reqs):
                continue
            # pip installs a yanked release only when a requirement names that exact version
            if files[0].yanked and not any(_names(r.specifier, version) for r in reqs):
                continue
            matches.append(_Candidate(name, extras, version, files[0]))
        return matches

    def is_satisfied_by(self, requirement: _Requirement, candidate: _Candidate) -> bool:
        return self._allows(requirement, candidate.version)

    def get_dependencies(self, candidate: _Candidate) -> list[_Requirement]:
        found = self.requires(candidate.name, candidate.version)
        deps: list[_Requirement] = []
        if candidate.extras:  # the extras' own candidate needs the plain package, same version
            deps.append(
                _Requirement(candidate.name, frozenset(), SpecifierSet(f"=={candidate.version}"))
            )
        if isinstance(found, Unreadable):
            return deps
        for line in found.requirements:
            try:
                req = Requirement(line)
            except InvalidRequirement:
                continue
            if req.url:
                continue
            if req.marker and not self._marker_holds(req, candidate.extras):
                continue
            deps.append(_requirement(req))
        return deps

    # helpers

    def _marker_holds(self, req: Requirement, extras: frozenset[str]) -> bool:
        assert req.marker is not None  # noqa: S101 - checked by the caller
        return any(
            req.marker.evaluate({**self._environment, "extra": extra})
            for extra in (*sorted(extras), "")
        )

    def _allows(self, requirement: _Requirement, version: Version) -> bool:
        # pip takes a prerelease only when a requirement names one (`>=2.0b1`, `==2.0b1`)
        prereleases = bool(requirement.specifier.prereleases)
        return requirement.specifier.contains(version, prereleases=prereleases) or (
            version.is_prerelease and _pins(requirement.specifier, version)
        )

    def requires(self, name: NormalizedName, version: Version) -> Requires | Unreadable:
        key = (name, version)
        if key not in self._requires:
            self._requires[key] = self._read(name, self._versions(name)[version])
        return self._requires[key]

    def _read(self, name: NormalizedName, files: list[IndexFile]) -> Requires | Unreadable:
        reasons = []
        for file in files:
            found = self._index.requires(name, file, self._python)
            if isinstance(found, Requires):
                return found
            reasons.append(f"{file.filename}: {found.reason}")
        return Unreadable("; ".join(reasons) or "no file to read")

    def _versions(self, name: NormalizedName) -> dict[Version, list[IndexFile]]:
        """Installable releases of `name` at the cutoff, each with its files in the order to
        read metadata from: wheels with metadata of their own, other wheels, then sdists."""
        if name in self._files:
            return self._files[name]
        listed = list(self._index.files(name))
        dated = [f for f in listed if f.upload_time is None or f.upload_time <= self._cutoff]
        if listed and not dated:
            # Every file is newer than the cutoff: the project was re-uploaded (or its history
            # removed), so its files are taken as they are, as the benchmark's harness does.
            self.fallbacks.append(name)
            dated = listed
        python = Version(f"{self._target.python.major}.{self._target.python.minor}.0")
        by_version: dict[Version, list[IndexFile]] = {}
        for file in dated:
            if not _python_ok(file.requires_python, python):
                continue
            if file.kind == "wheel" and not (file.tags & self._tags):
                continue
            by_version.setdefault(file.version, []).append(file)
        self._files[name] = {
            v: sorted(
                fs, key=lambda f: (f.yanked, f.kind != "wheel", not f.has_metadata, f.filename)
            )
            for v, fs in by_version.items()
        }
        return self._files[name]


def _pins(specifier: SpecifierSet, version: Version) -> bool:
    return any(s.operator in {"==", "==="} and s.contains(version, True) for s in specifier)


def _names(specifier: SpecifierSet, version: Version) -> bool:
    """A `==` or `===` for this one version, not a range such as `==3.2.*` (PEP 592)."""
    return any(
        s.operator in {"==", "==="} and "*" not in s.version and s.contains(version, True)
        for s in specifier
    )


def _python_ok(requires_python: str | None, python: Version) -> bool:
    if not requires_python:
        return True
    try:
        return SpecifierSet(requires_python).contains(python, prereleases=True)
    except ValueError:
        return True  # pip ignores a Requires-Python it cannot parse


def resolve(
    requirements: Sequence[str],
    *,
    index: Index,
    target: Target,
    cutoff: datetime,
) -> Resolution:
    """The packages pip would install for `requirements` on `target` at `cutoff`."""
    provider = _Provider(index, target, cutoff)
    roots = parse(requirements, target.environment)
    resolution = Resolution()
    try:
        result = Resolver(provider, BaseReporter()).resolve(roots, max_rounds=MAX_ROUNDS)
    except ResolutionImpossible as exc:
        causes = sorted(
            {f"{c.requirement.key}{c.requirement.specifier}" for c in exc.causes}
            | {f"{c.parent.name}=={c.parent.version}" for c in exc.causes if c.parent is not None}
        )
        resolution.failure = "no versions satisfy " + ", ".join(causes[:8])
        resolution.fallbacks = provider.fallbacks
        return resolution
    except ResolutionTooDeep:
        resolution.failure = f"no resolution within {MAX_ROUNDS} rounds"
        return resolution
    for candidate in result.mapping.values():
        if candidate.extras:
            continue  # the plain package is in the mapping too
        found = provider.requires(candidate.name, candidate.version)
        source = found.source if isinstance(found, Requires) else "unreadable"
        resolution.packages[candidate.name] = Resolved(candidate.name, candidate.version, source)
        if isinstance(found, Unreadable):
            resolution.unresolved[candidate.name] = found.reason
    resolution.fallbacks = provider.fallbacks
    log.info(
        "resolve_done",
        packages=len(resolution.packages),
        unresolved=len(resolution.unresolved),
        fallbacks=len(resolution.fallbacks),
    )
    return resolution

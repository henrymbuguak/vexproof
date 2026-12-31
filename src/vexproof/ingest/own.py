"""The project's own dependencies: what `pip install .` would install (ADR 0024).

Many projects list what they need only in their own `setup.py`, `setup.cfg` or `pyproject.toml`,
and a Dockerfile installs the project itself. Those files are read as data, by the readers used for
downloaded packages (`metadata.py`); nothing runs. Extras count when a deploy or requirements file
installs the project with them (`pip install -e ".[mysql]"`).

A project that names its packages in a way that cannot be read, with no lockfile or requirements
file beside it, has an inventory with holes nobody can see, so the caller blocks every clear.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from vexproof.ingest.metadata import MAX_MEMBER_BYTES, Requires, Unreadable, from_project
from vexproof.ingest.outside import outside_name
from vexproof.ingest.requirements import ENVIRONMENT

_DECLARES = ("setup.py", "setup.cfg", "pyproject.toml", "Pipfile")
_TEXT = (".txt", ".in", ".cfg", ".toml", ".py")
_NOT_THE_PROJECT = frozenset(
    {"build", "contrib", "dist", "doc", "docs", "example", "examples", "node_modules", "samples",
     "scripts", "test", "testing", "tests", "tools", "vendor", "venv"}
)  # fmt: skip
_EXTRA = re.compile(r'extra == "([^"]*)"')
_FILE = re.compile(r"[\"']([\w./-]+\.(?:txt|in))[\"']")
_ALWAYS = 'os_name == "posix"'  # holds wherever packages are resolved for


@dataclass(frozen=True, slots=True)
class OwnRequirements:
    file: str  # relative to the repository
    lines: tuple[str, ...] = ()  # an extra nobody installs keeps its marker, so it never holds
    left_out: tuple[str, ...] = ()  # those extras
    unreadable: str | None = None  # why the dependencies are unknown
    mentions: frozenset[str] = frozenset()  # requirements files an unreadable setup.py names

    @property
    def outside(self) -> list[str]:
        """Packages it installs from a URL or a Git address (`outside.py`)."""
        named = (outside_name(line, ENVIRONMENT) for line in self.lines)
        return [name for name in named if name]

    @property
    def names(self) -> frozenset[str]:
        return frozenset(n for line in self.lines if (n := _name(line)) and not _EXTRA.search(line))

    def without(self, names: Collection[str]) -> list[str]:
        """The lines naming a package that is not in `names`."""
        return [line for line in self.lines if _name(line) not in names]


def own_requirements(
    repo: Path, python: tuple[int, int], extras: Collection[str] = (), *, nested: bool = False
) -> tuple[OwnRequirements, ...]:
    """What the project at the repository's root declares. With `nested`, and nothing declared
    there, what each project one folder down does (`src/setup.py`)."""
    root = _read(repo, repo, python, extras)
    if root is not None or not nested:
        return (root,) if root else ()
    folders = sorted(
        p
        for p in repo.iterdir()
        if p.is_dir()
        and not p.is_symlink()
        and not p.name.startswith(".")
        and p.name.lower() not in _NOT_THE_PROJECT
    )
    return tuple(own for f in folders if (own := _read(repo, f, python, extras)) is not None)


def _read(
    repo: Path, folder: Path, python: tuple[int, int], extras: Collection[str]
) -> OwnRequirements | None:
    if not any((folder / name).is_file() for name in _DECLARES):
        return None
    files = {
        p.name: p.read_text(encoding="utf-8", errors="replace")
        for p in sorted(folder.iterdir())
        if (p.name in _DECLARES or p.suffix in _TEXT)
        and p.is_file()
        and not p.is_symlink()
        and p.stat().st_size <= MAX_MEMBER_BYTES
    }
    where = folder.relative_to(repo)
    found = from_project(files, python)
    if isinstance(found, Requires):
        return _own((where / found.source).as_posix(), found, extras)
    if isinstance(found, Unreadable):
        file = next((n for n in _DECLARES if found.reason.startswith(n)), "setup.py")
        mentions = frozenset(
            (where / name).as_posix() for name in _FILE.findall(files.get("setup.py", ""))
        )
        return OwnRequirements(
            (where / file).as_posix(), unreadable=found.reason, mentions=mentions
        )
    for name, tool in (("Pipfile", "Pipenv"), ("pyproject.toml", "Poetry")):
        if name in files and _lists_packages(name, files[name]):
            reason = f"{name} lists packages for {tool}, and there is no lockfile"
            return OwnRequirements((where / name).as_posix(), unreadable=reason)
    return None


def _own(file: str, found: Requires, extras: Collection[str]) -> OwnRequirements:
    wanted = {str(canonicalize_name(e)) for e in extras}
    left_out: set[str] = set()

    def chosen(match: re.Match[str]) -> str:
        if str(canonicalize_name(match[1])) in wanted:
            return _ALWAYS
        left_out.add(match[1])
        return match[0]

    lines = tuple(_EXTRA.sub(chosen, line) for line in found.requirements)
    return OwnRequirements(file, lines, tuple(sorted(left_out)))


def _lists_packages(name: str, text: str) -> bool:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return True
    if name == "Pipfile":
        return bool(data.get("packages"))
    poetry = (data.get("tool") or {}).get("poetry") or {}
    return bool(set(poetry.get("dependencies") or {}) - {"python"})


def _name(line: str) -> str | None:
    try:
        return str(canonicalize_name(Requirement(line).name))
    except InvalidRequirement:
        return None

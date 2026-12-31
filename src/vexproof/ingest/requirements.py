"""Exact pins from a repository's requirements files, following `-r` includes.

Syft reads only files named `*requirements*.txt` and does not follow `-r`, so a project whose
`requirements.txt` says `-r requirements/base.txt` comes back with no packages. This reader
starts from the usual roots (`requirements.txt`, `requirements-*.txt`, `requirements_*.txt` and
every `.txt` under `requirements/`), follows `-r` and `--requirement` includes that stay inside
the repository, and keeps only exact pins (`name==1.2.3`): a range is not an installed version,
so it is counted as unpinned and reported, never guessed.

Not followed: `-c` constraint files (they limit versions, they install nothing). What a line
installs from a URL or a path is not on an index, so it is named and not read (`outside.py`).
Environment markers are evaluated for CPython 3 on Linux.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

from packaging.markers import default_environment
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from vexproof.ingest.outside import folder_in, outside_name

ROOT_GLOBS = (
    "requirements.txt",
    "requirements-*.txt",
    "requirements_*.txt",
    "requirements/**/*.txt",
)
_INCLUDE = ("-r", "--requirement")
ENVIRONMENT: dict[str, str] = {
    **{k: str(v) for k, v in default_environment().items()},
    "sys_platform": "linux",
    "platform_system": "Linux",
    "os_name": "posix",
    "implementation_name": "cpython",
    "platform_python_implementation": "CPython",
    "python_version": f"{sys.version_info[0]}.{sys.version_info[1]}",
}


@dataclass
class RequirementsRead:
    pins: dict[tuple[str, str], str] = field(default_factory=dict)  # (name, version) -> file
    unpinned: dict[str, str] = field(default_factory=dict)  # name -> file
    files: list[str] = field(default_factory=list)  # files read, relative to the repository
    # Each file no other file includes, with every requirement line it installs (its includes'
    # too), markers kept: what `pip install -r <file>` resolves (ADR 0024).
    roots: dict[str, list[str]] = field(default_factory=dict)

    outside: dict[str, str] = field(default_factory=dict)  # package not on an index -> file
    folders: dict[str, str] = field(default_factory=dict)  # folder of the repository -> file

    def not_indexed(self, repo: Path, line: str, file: str) -> bool:
        """Note what `line` installs from a folder of the repository, or from outside an index."""
        folder = folder_in(repo, line)
        if folder:
            self.folders.setdefault(folder, file)
            return True
        name = outside_name(line, ENVIRONMENT)
        if name:
            self.outside.setdefault(name, file)
        return name is not None

    @property
    def names(self) -> frozenset[str]:
        return frozenset({n for n, _ in self.pins} | set(self.unpinned))


def _logical_lines(text: str) -> list[str]:
    """Join backslash continuations and drop comments (pip needs whitespace before `#`)."""
    lines: list[str] = []
    pending = ""
    for raw in text.splitlines():
        line = raw if not raw.lstrip().startswith("#") else ""
        if " #" in line:
            line = line.split(" #", 1)[0]
        if line.rstrip().endswith("\\"):
            pending += line.rstrip()[:-1] + " "
            continue
        lines.append((pending + line).strip())
        pending = ""
    if pending.strip():
        lines.append(pending.strip())
    return [line for line in lines if line]


def _include(line: str) -> str | None:
    for flag in _INCLUDE:
        if line.startswith(flag + " ") or line.startswith(flag + "="):
            return line[len(flag) + 1 :].strip()
        if flag == "-r" and line.startswith("-r") and len(line) > 2:  # noqa: PLR2004
            return line[2:].strip()
    return None


def _pin(requirement: Requirement) -> str | None:
    specs = list(requirement.specifier)
    if len(specs) == 1 and specs[0].operator in {"==", "==="} and "*" not in specs[0].version:
        return specs[0].version
    return None


def read_requirements(repo: Path) -> RequirementsRead:
    root = repo.resolve()
    read = RequirementsRead()
    seen: set[Path] = set()

    included: set[Path] = set()

    def visit(path: Path, lines: list[str], stack: tuple[Path, ...] = ()) -> None:
        path = path.resolve()
        if path in stack or not path.is_file() or not path.is_relative_to(root):
            return
        if stack:
            included.add(path)
        first = path not in seen
        seen.add(path)
        rel = str(path.relative_to(root))
        if first:
            read.files.append(rel)
        for line in _logical_lines(path.read_text(encoding="utf-8", errors="replace")):
            target = _include(line)
            if target is not None:
                visit(path.parent / target, lines, (*stack, path))
                continue
            if read.not_indexed(repo, line, rel):
                continue
            if line.startswith(("-", ".", "/")) or "://" in line:
                continue  # other options, the project itself, another platform's file
            spec = line.split(" --", 1)[0].strip()  # per-requirement options such as --hash
            try:
                requirement = Requirement(spec)
            except InvalidRequirement:
                continue
            lines.append(spec)
            if not first:
                continue
            if requirement.marker and not requirement.marker.evaluate(ENVIRONMENT):
                continue
            name = str(canonicalize_name(requirement.name))
            version = _pin(requirement)
            if version is None:
                read.unpinned.setdefault(name, rel)
            else:
                read.pins.setdefault((name, version), rel)

    every: dict[Path, list[str]] = {}
    for pattern in ROOT_GLOBS:
        for path in sorted(repo.glob(pattern)):
            if path.resolve() not in every:
                every[path.resolve()] = []
                visit(path, every[path.resolve()])
    read.roots = {
        str(path.relative_to(root)): lines
        for path, lines in every.items()
        if path not in included and path.is_relative_to(root)
    }
    # a name pinned in one file and unpinned in another is pinned
    pinned = {n for n, _ in read.pins}
    read.unpinned = {n: f for n, f in read.unpinned.items() if n not in pinned}
    return read

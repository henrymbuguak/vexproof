"""Complete lockfiles: the installed set as the project's own tool wrote it down (ADR 0024).

`Pipfile.lock`, `poetry.lock` and `uv.lock` each list every package their tool installs,
transitively, with its exact version. Where the repository has one, those packages are the
inventory and are not resolved again: the lock is a record, and resolution only reconstructs.

Every locked package counts, whatever its group (default and develop, main and dev) and
whatever its markers: the inventory is what could be installed, and a package outside the
production closure is found so by the closure, not left out here. A package locked from a
source that is not an index (a Git URL, a folder, the project itself) has no PyPI version to
match advisories against, so it is skipped and noted. A lockfile that cannot be parsed is
noted and left out, and the scan resolves as if it were absent.

Only lockfiles at the repository's root are read, as requirements files are.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from packaging.utils import canonicalize_name

LOCKFILES = ("Pipfile.lock", "poetry.lock", "uv.lock")
MAX_LOCK_BYTES = 20_000_000


@dataclass(slots=True)
class Locked:
    packages: dict[tuple[str, str], str] = field(default_factory=dict)  # (name, version) -> file
    files: list[str] = field(default_factory=list)  # lockfiles read
    notes: list[str] = field(default_factory=list)

    @property
    def names(self) -> set[str]:
        return {name for name, _ in self.packages}


def read_lockfiles(repo: Path) -> Locked:
    locked = Locked()
    for name in LOCKFILES:
        path = repo / name
        if not path.is_file() or path.is_symlink():
            continue
        if path.stat().st_size > MAX_LOCK_BYTES:
            locked.notes.append(f"{name} is larger than {MAX_LOCK_BYTES} bytes; not read")
            continue
        try:
            text = path.read_text(encoding="utf-8")
            data = json.loads(text) if name.endswith("Pipfile.lock") else tomllib.loads(text)
            entries = list(_READERS[name](data))
        except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
            locked.notes.append(f"{name} could not be read ({type(exc).__name__}); left out")
            continue
        locked.files.append(name)
        skipped: list[str] = []
        for package, version in entries:
            if version is None:
                skipped.append(package)
                continue
            locked.packages.setdefault((str(canonicalize_name(package)), version), name)
        if skipped:
            locked.notes.append(
                f"{name} locks {', '.join(sorted(set(skipped))[:5])} from outside an index "
                "(a URL, a folder or the project itself); no PyPI version to check"
            )
    return locked


Entry = tuple[str, str | None]


def _pipfile(data: dict[str, Any]) -> Iterator[Entry]:
    for section in ("default", "develop"):
        for name, spec in (data.get(section) or {}).items():
            version = spec.get("version") if isinstance(spec, dict) else None
            if isinstance(version, str) and version.startswith("=="):
                yield name, version[2:].strip()
            else:
                yield name, None  # git, path, file or editable


def _poetry(data: dict[str, Any]) -> Iterator[Entry]:
    for package in data.get("package") or []:
        source = package.get("source") or {}
        indexed = source.get("type") in {None, "legacy"}
        yield package["name"], str(package["version"]) if indexed else None


def _uv(data: dict[str, Any]) -> Iterator[Entry]:
    for package in data.get("package") or []:
        source = package.get("source") or {}
        indexed = "registry" in source
        version = package.get("version")
        if not indexed and ("virtual" in source or "editable" in source):
            continue  # the project itself, or a workspace member
        yield package["name"], str(version) if indexed and version else None


_READERS = {"Pipfile.lock": _pipfile, "poetry.lock": _poetry, "uv.lock": _uv}

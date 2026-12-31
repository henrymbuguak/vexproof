"""Packages installed from outside PyPI: a Git address, a URL, a file (ADR 0032).

`git+https://github.com/someone/tool` installs code that vexproof does not download, so nobody
knows what it imports or requires. OpenContracts installs one such package, and that package
loads pdfminer. Each is named here, so that no clear and no "never loaded" claim is made as if it
were not there. Only names are kept: an address can hold a password.

The project itself (`-e .`) is not one of them. Neither is another folder of the repository: its
code is scanned with the project's, but what it requires is not read, and that is said.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path

from packaging.markers import InvalidMarker, Marker
from packaging.requirements import InvalidRequirement, Requirement

_EDITABLE = re.compile(r"^(?:-e|--editable)[\s=]+")
_EGG = re.compile(r"[#&]egg=([A-Za-z0-9][\w.-]*)")
_VCS = re.compile(r"^(?:git|hg|svn|bzr)\+")
_MARKER = re.compile(r"\s;\s*(.+)$")
_ITSELF = re.compile(r"^\.{1,2}/?(?:\[[^\]]*\])?$")
_ARCHIVE = re.compile(r"(?:\.git|\.zip|\.whl|\.tar\.\w+|\.tgz)$")


def outside_name(line: str, environment: Mapping[str, str]) -> str | None:
    """What to call the package a requirement line installs from outside an index, or None if it
    installs none here: an ordinary requirement, an option, the project, another platform."""
    spec = _EDITABLE.sub("", line.strip()).split(" --", 1)[0].strip()
    if len(spec) > 1 and spec[0] in "\"'" and spec[0] == spec[-1]:
        spec = spec[1:-1]
    if spec.startswith("-"):
        return None
    try:
        requirement = Requirement(spec)
    except InvalidRequirement:
        pass
    else:
        if not requirement.url or not _holds(requirement.marker, environment):
            return None
        return requirement.name
    if marker := _MARKER.search(spec):
        try:
            if not _holds(Marker(marker[1]), environment):
                return None
        except InvalidMarker:
            pass  # unreadable: say it is installed
        spec = spec[: marker.start()]
    return _name_in(spec)


def _name_in(spec: str) -> str | None:
    """The name a URL, a Git address or a path gives, without the address itself."""
    remote = "://" in spec or _VCS.match(spec) is not None
    if not remote and (_ITSELF.match(spec) or not spec.startswith((".", "/", "file:"))):
        return None
    if egg := _EGG.search(spec):
        return egg[1]
    path = re.split(r"[#?]", spec, maxsplit=1)[0].rstrip("/")
    if "://" in path:  # the host can come with a user name and a password: never part of the name
        path = path.split("://", 1)[1].partition("/")[2]
    last = path.rsplit("/", 1)[-1].split("@", 1)[0]
    return _ARCHIVE.sub("", last) or "a package with no name"


def _holds(marker: Marker | None, environment: Mapping[str, str]) -> bool:
    return marker is None or marker.evaluate({**environment, "extra": ""})


def folder_in(repo: Path, line: str) -> str | None:
    """The folder of the repository that `line` installs, if it is one and not the root."""
    spec = _EDITABLE.sub("", line.strip()).split(" ", 1)[0].split("[", 1)[0]
    if not spec.startswith(".") or "://" in spec:
        return None
    root, path = repo.resolve(), (repo / spec).resolve()
    if path == root or not path.is_relative_to(root) or not path.is_dir():
        return None
    return path.relative_to(root).as_posix()


def outside_blocker(names: Iterable[str]) -> str:
    listed = sorted(set(names))
    more = f" and {len(listed) - 5} more" if len(listed) > 5 else ""  # noqa: PLR2004
    return (
        f"the project installs {', '.join(listed[:5])}{more} from outside PyPI, whose code is not "
        "read, so what it loads is unknown"
    )

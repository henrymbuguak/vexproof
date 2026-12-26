"""A distribution's dependencies, read as data: nothing is built and no setup script runs
(ADR 0024).

Read in this order, the first that answers wins:

1. core metadata from a wheel (`METADATA`, or PyPI's separate `.metadata` file for it);
2. an sdist's `PKG-INFO`, when it is core metadata 2.2 or later and `Requires-Dist` is not
   marked `Dynamic`;
3. an sdist's `pyproject.toml` `[project]` table, when `dependencies` is not dynamic; then a
   literal `install_requires` in `setup.cfg`; then a literal `install_requires` in `setup.py`,
   read with `ast`, never executed.

When none answers, the dependencies are unknown, and `Unreadable` says why: a package whose
dependencies are unknown may install anything, so the caller must not treat it as having none.
"""

from __future__ import annotations

import configparser
import io
import tarfile
import tomllib
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from email.parser import HeaderParser
from functools import partial
from pathlib import PurePosixPath

from packaging.version import InvalidVersion, Version

from vexproof.ingest.setup_py import Unreadable as SetupUnreadable
from vexproof.ingest.setup_py import read_setup_py

MAX_MEMBER_BYTES = 2_000_000  # a metadata file or setup script larger than this is not read


@dataclass(frozen=True, slots=True)
class Requires:
    """A distribution's requirement strings (PEP 508), extras' markers included, and where they
    were read from."""

    requirements: tuple[str, ...]
    source: str  # "wheel METADATA", "PKG-INFO", "pyproject.toml", "setup.cfg", "setup.py"


@dataclass(frozen=True, slots=True)
class Unreadable:
    reason: str


def from_core_metadata(text: str) -> Requires:
    """`Requires-Dist` lines of a wheel's METADATA (or PyPI's copy of it)."""
    headers = HeaderParser().parsestr(text)
    return Requires(tuple(headers.get_all("Requires-Dist") or ()), "wheel METADATA")


def from_wheel(data: bytes) -> Requires | Unreadable:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as wheel:
            names = [n for n in wheel.namelist() if _is_dist_info_metadata(n)]
            if len(names) != 1:
                return Unreadable("the wheel has no single .dist-info/METADATA")
            info = wheel.getinfo(names[0])
            if info.file_size > MAX_MEMBER_BYTES:
                return Unreadable("the wheel's METADATA is too large to read")
            text = wheel.read(info).decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, OSError, KeyError) as exc:
        return Unreadable(f"the wheel cannot be read: {exc}")
    return from_core_metadata(text)


def _is_dist_info_metadata(name: str) -> bool:
    parts = PurePosixPath(name).parts
    return len(parts) == 2 and parts[0].endswith(".dist-info") and parts[1] == "METADATA"  # noqa: PLR2004


def from_sdist(
    data: bytes, filename: str, python: tuple[int, int] = (3, 12)
) -> Requires | Unreadable:
    """Read an sdist (`.tar.gz`, `.tar.bz2`, `.zip`) without extracting or running anything;
    `python` decides a setup script's `sys.version_info` tests."""
    try:
        sdist = _read_sdist(data, filename)
    except (tarfile.TarError, zipfile.BadZipFile, OSError, EOFError) as exc:
        return Unreadable(f"the sdist cannot be read: {exc}")
    if sdist is None:
        return Unreadable(f"unsupported sdist format: {filename}")
    files = sdist.top
    reasons: list[str] = []
    readers: tuple[Callable[[dict[str, str]], Requires | Unreadable | None], ...] = (
        _pkg_info,
        _pyproject,
        _setup_cfg,
        lambda f: _setup_py(f, python),
    )
    for reader in readers:
        found = reader(files)
        if isinstance(found, Requires):
            return found
        if found is not None:
            reasons.append(found.reason)
    if "setup.py" in files and not sdist.mentions_requirements and _setuptools_only(files):
        # setuptools installs only what install_requires or extras_require name (or setup.cfg,
        # read above); no code or config file in the sdist names either, so there is nothing.
        return Requires((), "no install_requires in the sdist")
    return Unreadable("; ".join(reasons) or "no PKG-INFO, pyproject.toml, setup.cfg or setup.py")


def from_project(files: dict[str, str], python: tuple[int, int]) -> Requires | Unreadable | None:
    """What a source folder's own `pyproject.toml`, `setup.cfg` or `setup.py` requires, given its
    text files by name; None when none of them says anything about dependencies."""
    reasons: list[str] = []
    for found in (_pyproject(files), _setup_cfg(files), _setup_py(files, python)):
        if isinstance(found, Requires):
            return found
        if found is not None:
            reasons.append(found.reason)
    return Unreadable("; ".join(reasons)) if reasons else None


_TOP_SUFFIXES = (".txt", ".in", ".cfg", ".toml", ".py")
_SCANNED_SUFFIXES = (".py", ".cfg", ".toml", ".json", ".ini", ".yaml", ".yml")
_REQUIREMENT_KEYS = (b"install_requires", b"extras_require")
MAX_SCANNED_BYTES = 30_000_000


@dataclass(frozen=True, slots=True)
class _Sdist:
    top: dict[str, str]  # top-level text files by name
    mentions_requirements: bool  # some code or config file names install_requires/extras_require


def _read_sdist(data: bytes, filename: str) -> _Sdist | None:
    """An sdist's top-level text files (`{root}/PKG-INFO` -> `PKG-INFO`; an sdist with no root
    folder, as uWSGI's, has them at the top), and whether any code or config file in it names
    install_requires or extras_require. Past MAX_SCANNED_BYTES the answer is yes."""
    lower = filename.lower()
    if lower.endswith((".tar.gz", ".tgz", ".tar.bz2", ".tar")):
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            entries = [
                (m.name, m.size, partial(_tar_read, tar, m)) for m in tar.getmembers() if m.isfile()
            ]
            return _collect(entries)
    if lower.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = [
                (i.filename, i.file_size, partial(archive.read, i))
                for i in archive.infolist()
                if not i.is_dir()
            ]
            return _collect(entries)
    return None


def _tar_read(tar: tarfile.TarFile, member: tarfile.TarInfo) -> bytes:
    handle = tar.extractfile(member)
    return handle.read() if handle is not None else b""


def _collect(entries: Sequence[tuple[str, int, Callable[[], bytes]]]) -> _Sdist:
    paths = [PurePosixPath(name.removeprefix("./")).parts for name, _, _ in entries]
    roots = {parts[0] for parts in paths if parts}
    rooted = len(roots) == 1 and all(len(parts) > 1 for parts in paths)
    depth = 2 if rooted else 1
    top: dict[str, str] = {}
    mentions = False
    scanned = 0
    for parts, (_, size, read) in zip(paths, entries, strict=True):
        if not parts or size > MAX_MEMBER_BYTES:
            mentions = mentions or parts[-1].endswith(_SCANNED_SUFFIXES)
            continue
        name = parts[-1]
        at_top = len(parts) == depth and (
            name in {"PKG-INFO", "setup.py", "setup.cfg", "pyproject.toml"}
            or name.endswith(_TOP_SUFFIXES)
        )
        scan = not mentions and name.endswith(_SCANNED_SUFFIXES)
        if not (at_top or scan):
            continue
        content = read()
        if at_top:
            top.setdefault(name, content.decode("utf-8", errors="replace"))
        if scan:
            scanned += len(content)
            mentions = scanned > MAX_SCANNED_BYTES or any(k in content for k in _REQUIREMENT_KEYS)
    return _Sdist(top, mentions)


def _setuptools_only(files: dict[str, str]) -> bool:
    """No pyproject.toml table another build backend reads dependencies from."""
    text = files.get("pyproject.toml")
    if text is None:
        return True
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False
    tools = data.get("tool") or {}
    return "project" not in data and not (
        isinstance(tools, dict) and tools.keys() & {"poetry", "flit", "pdm", "hatch"}
    )


def _pkg_info(files: dict[str, str]) -> Requires | Unreadable | None:
    text = files.get("PKG-INFO")
    if text is None:
        return None
    headers = HeaderParser().parsestr(text)
    try:
        version = Version(headers.get("Metadata-Version") or "0")
    except InvalidVersion:
        return Unreadable("PKG-INFO has an invalid Metadata-Version")
    if version < Version("2.2"):
        # Before 2.2 a missing Requires-Dist does not mean "none": setuptools left it out.
        return Unreadable(f"PKG-INFO is core metadata {version}, before Dynamic (2.2)")
    dynamic = {d.strip().lower() for d in headers.get_all("Dynamic") or ()}
    if "requires-dist" in dynamic:
        return Unreadable("PKG-INFO marks Requires-Dist dynamic")
    return Requires(tuple(headers.get_all("Requires-Dist") or ()), "PKG-INFO")


def _pyproject(files: dict[str, str]) -> Requires | Unreadable | None:  # noqa: PLR0911 - a reason per case
    text = files.get("pyproject.toml")
    if text is None:
        return None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return Unreadable("pyproject.toml does not parse")
    project = data.get("project")
    if not isinstance(project, dict):
        return None  # build settings only: the dependencies are elsewhere
    if "dependencies" in (project.get("dynamic") or []):
        return None  # given by the build backend: setup.cfg or setup.py may hold them
    deps = project.get("dependencies") or []
    extras = project.get("optional-dependencies") or {}
    if not _strings(deps) or not isinstance(extras, dict):
        return Unreadable("pyproject.toml dependencies are not a list of strings")
    found = list(deps)
    for extra, reqs in sorted(extras.items()):
        if not _strings(reqs):
            return Unreadable("pyproject.toml optional-dependencies are not lists of strings")
        found += [_with_extra(r, extra) for r in reqs]
    return Requires(tuple(found), "pyproject.toml")


def _setup_cfg(files: dict[str, str]) -> Requires | Unreadable | None:
    text = files.get("setup.cfg")
    if text is None:
        return None
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text)
    except configparser.Error:
        return Unreadable("setup.cfg does not parse")
    if not parser.has_option("options", "install_requires"):
        return None
    if "setup.py" in files and "install_requires" in files["setup.py"]:
        return None  # setup()'s keyword overrides setup.cfg: read setup.py
    found = _lines(parser.get("options", "install_requires"))
    if parser.has_section("options.extras_require"):
        for extra, value in sorted(parser.items("options.extras_require")):
            found += [_with_extra(r, extra) for r in _lines(value)]
    if any(line.startswith(("file:", "attr:")) for line in found):
        return Unreadable("setup.cfg install_requires refers to a file or attribute")
    return Requires(tuple(found), "setup.cfg")


def _setup_py(files: dict[str, str], python: tuple[int, int]) -> Requires | Unreadable | None:
    text = files.get("setup.py")
    if text is None:
        return None
    try:
        requires, extras = read_setup_py(text, files, python)
    except SetupUnreadable as exc:
        if "setup.cfg" in files and "install_requires" in files["setup.cfg"]:
            return None  # setup.cfg gives them; it could not be read above
        return Unreadable(str(exc))
    found = list(requires)
    for extra, reqs in sorted(extras.items()):
        found += [_with_extra(r, extra) for r in reqs]
    return Requires(tuple(found), "setup.py")


def _lines(value: str) -> list[str]:
    return [s for line in value.splitlines() if (s := line.split("#", 1)[0].strip())]


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _with_extra(requirement: str, extra: str) -> str:
    """`foo>=1; python_version<"3.8"` under extra `bar` -> `foo>=1; (python_version<"3.8")
    and extra == "bar"`, the form wheel METADATA uses. An extras_require key may carry its own
    marker (`"bar:python_version<'3'"`), as setuptools allows."""
    name, _, key_marker = extra.partition(":")
    requirement, _, marker = requirement.partition(";")
    markers = [f'extra == "{name.strip()}"'] if name.strip() else []  # ":marker": no extra
    markers += [f"({m.strip()})" for m in (marker, key_marker) if m.strip()]
    return f"{requirement.strip()}; {' and '.join(markers)}" if markers else requirement.strip()

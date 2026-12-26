"""Which Python a project runs on, and when its commit was made: what the resolver installs for.

The version is the one the project states, first found in this order:

1. `runtime.txt` or `.python-version` (what Heroku and pyenv run);
2. the last stage's `FROM python:X.Y` in a Dockerfile (the repository's root first, then
   `docker/`, `deploy/` and the like);
3. `python_requires` in `setup.py` or `setup.cfg`, `requires-python` in `pyproject.toml`, or
   Poetry's `python` dependency: the lowest version allowed;
4. the lowest Python 3 version a CI configuration tests (`.travis.yml`, GitHub workflows);

and otherwise every one of the last three CPython minor versions released by the commit's day:
a deployment then could have run any of them (often one or two behind the newest), and the
packages pip installs can differ by version (markers, `requires-python`). The inventory is
their union, which can only add alerts, never a clear. Only Python 3 counts.

A version lower than the package metadata allows is passed over: that file is for something else,
such as a site that only builds the documentation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path

from packaging.version import Version

from vexproof.gitcmd import GitError, run_git

# The first release of each CPython 3 minor version.
RELEASES = {
    "3.5": date(2015, 9, 13),
    "3.6": date(2016, 12, 23),
    "3.7": date(2018, 6, 27),
    "3.8": date(2019, 10, 14),
    "3.9": date(2020, 10, 5),
    "3.10": date(2021, 10, 4),
    "3.11": date(2022, 10, 24),
    "3.12": date(2023, 10, 2),
    "3.13": date(2024, 10, 7),
    "3.14": date(2025, 10, 7),
}
_MINOR = re.compile(r"\b(3)\.(\d{1,2})\b")
_DOCKERFILE_DIRS = ("", "docker", "deploy", "deployment", "compose", ".docker")


UNSTATED_WINDOW = 3  # minor versions resolved for when the project states none


@dataclass(frozen=True, slots=True)
class ProjectPython:
    versions: tuple[Version, ...]  # major.minor, oldest first; one unless taken from the date
    source: str  # the file that states it, or "commit date"

    @property
    def stated(self) -> bool:
        return self.source != "commit date"

    def __str__(self) -> str:
        return f"{', '.join(map(str, self.versions))} ({self.source})"


def commit_cutoff(repo: Path, now: datetime | None = None) -> datetime:
    """The end of the day (UTC) the checked-out commit was made; now if it is not a git checkout."""
    try:
        stamp = run_git(["log", "-1", "--format=%cI", "HEAD"], cwd=repo).strip()
        day = datetime.fromisoformat(stamp).astimezone(UTC).date()
    except (GitError, ValueError):
        return now or datetime.now(UTC)
    return datetime.combine(day, time(23, 59, 59), tzinfo=UTC)


def project_python(repo: Path, cutoff: datetime) -> ProjectPython:
    declared = _package_metadata(repo)
    least = min(declared.versions) if declared else None
    for finder in (_runtime, _dockerfile, _package_metadata, _ci):
        found = finder(repo)
        if found is not None and (least is None or min(found.versions) >= least):
            return found
    released = sorted(
        (Version(v) for v, day in RELEASES.items() if day <= cutoff.date()),
    ) or [Version("3.5")]
    return ProjectPython(tuple(released[-UNSTATED_WINDOW:]), "commit date")


def _minor(text: str) -> Version | None:
    match = _MINOR.search(text)
    return Version(f"{match.group(1)}.{match.group(2)}") if match else None


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
    except OSError:
        return None


def _runtime(repo: Path) -> ProjectPython | None:
    for name in ("runtime.txt", ".python-version"):
        text = _read(repo / name)
        version = _minor(text) if text else None
        if version:
            return ProjectPython((version,), name)
    return None


def _dockerfile(repo: Path) -> ProjectPython | None:
    for folder in _DOCKERFILE_DIRS:
        path = repo / folder / "Dockerfile" if folder else repo / "Dockerfile"
        text = _read(path)
        if text is None:
            continue
        stages = re.findall(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)", text, re.M | re.I)
        image = stages[-1].lower() if stages else ""
        name, _, tag = image.partition(":")
        if name.split("/")[-1] == "python":
            # "3.8-slim" states 3.8; "3-alpine3.12" states only a major (3.12 is Alpine's).
            match = re.match(r"(3\.\d{1,2})(?:\D|$)", tag)
            if match:
                return ProjectPython((Version(match.group(1)),), path.relative_to(repo).as_posix())
    return None


def _package_metadata(repo: Path) -> ProjectPython | None:
    patterns = (
        ("setup.py", r"python_requires\s*=\s*['\"]\s*(?:>=|~=|==|>)\s*(3\.\d+)"),
        ("setup.cfg", r"^\s*python_requires\s*=\s*(?:>=|~=|==|>)\s*(3\.\d+)"),
        ("pyproject.toml", r"^\s*requires-python\s*=\s*['\"]\s*(?:>=|~=|==|>)\s*(3\.\d+)"),
        ("pyproject.toml", r"^\s*python\s*=\s*['\"]\s*[\^~>=]*\s*(3\.\d+)"),
    )
    for name, pattern in patterns:
        text = _read(repo / name)
        match = re.search(pattern, text, re.M) if text else None
        if match:
            return ProjectPython((Version(match.group(1)),), name)
    return None


def _ci(repo: Path) -> ProjectPython | None:
    files = [repo / ".travis.yml", *sorted((repo / ".github" / "workflows").glob("*.y*ml"))]
    found: list[tuple[Version, str]] = []
    for path in files:
        text = _read(path)
        if text is None:
            continue
        for value in re.findall(r"python(?:-version)?\s*:\s*\[?([^\]\n]*)", text):
            for major, minor in re.findall(r"(?<![\d.])(3)\.(\d{1,2})(?![\d])", value):
                stated = f"{major}.{minor}"
                if stated in RELEASES:
                    found.append((Version(stated), path.relative_to(repo).as_posix()))
    if not found:
        return None
    version, source = min(found)
    return ProjectPython((version,), source)

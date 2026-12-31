"""Packages a deploy file installs by name: `pip install uwsgi` in a Dockerfile (ADR 0024).

A deployment often installs more than its requirements files list: a server
(`RUN pip install gunicorn`), a tool (`pip install pipenv`). Those packages are installed and
run, so they belong in the inventory. This reads `pip install` commands from Dockerfile `RUN`
instructions, shell scripts and Procfile lines, and keeps the requirement arguments: names
with or without versions. Requirements files (`-r`) are read on their own. A path is often a
wheel built from them, so it is left out; a Git address or URL is named (`outside.py`).
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Iterable
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement

from vexproof.ingest.outside import outside_name
from vexproof.ingest.requirements import ENVIRONMENT

MAX_FILE_BYTES = 2_000_000
_SKIP_DIRS = frozenset(
    {"node_modules", "build", "dist", "site-packages", "__pycache__", "venv", "env",
     "tests", "test", "testing", "docs"}
)  # fmt: skip
# Scripts for tests, linting, CI or development install tools, not the deployment.
_NOT_DEPLOY = re.compile(r"test|lint|(^|[_.-])ci([_.-]|$)|dev|docs|check|format", re.I)
_PIP = re.compile(
    r"(?:^|[;&|(]\s*|\s)(?:\S*/)?(?:pip3?(?:\.\d+)?|python3?(?:\.\d+)?\s+-m\s+pip)\s+install\b"
)
# The project's own folder as an install argument: `.`, `./src`, `".[mysql]"`, `../src/`.
_ITSELF = re.compile(
    r"""(?:^|\s|=)["']?\.{1,2}(?:/[\w./-]*)?(?:\[(?P<extras>[^\]]*)\])?["']?(?=\s|$)"""
)
# Options that take a value, which must not be read as a requirement.
_VALUED = {
    "-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-i", "--index-url",
    "--extra-index-url", "-f", "--find-links", "-t", "--target", "--prefix", "--root",
    "--src", "--platform", "--python-version", "--implementation", "--abi", "--progress-bar",
    "--trusted-host", "--cache-dir", "--log", "--proxy", "--retries", "--timeout",
    "--upgrade-strategy", "--global-option", "--install-option", "--config-settings", "-C",
    "--no-binary", "--only-binary", "--report",
}  # fmt: skip


def deploy_requirements(repo: Path) -> dict[str, list[str]]:
    """{repository-relative file: requirement strings its `pip install` commands name}."""
    found: dict[str, list[str]] = {}
    for path in _deploy_files(repo):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        reqs = [r for command in _commands(path, text) for r in _requirements(command)]
        if reqs:
            found[path.relative_to(repo).as_posix()] = reqs
    return found


def deploy_outside(repo: Path) -> dict[str, str]:
    """{package a `pip install` takes from a Git address or a URL: the file that does}."""
    found: dict[str, str] = {}
    for path in _deploy_files(repo):
        for command in _commands(path, path.read_text(encoding="utf-8", errors="replace")):
            for word in _words(command, editable=True):
                if ("://" in word or word.startswith("git+")) and (
                    name := outside_name(word, ENVIRONMENT)
                ):
                    found.setdefault(name, path.relative_to(repo).as_posix())
    return found


def installs_itself(repo: Path, requirement_files: Iterable[str] = ()) -> tuple[bool, set[str]]:
    """Whether a deploy or requirements file installs the project from its folder, and the extras
    it asks for: `pip install -e ".[mysql]"`."""
    commands = []
    for path in _deploy_files(repo):
        text = path.read_text(encoding="utf-8", errors="replace")
        for command in _commands(path, text):
            commands += [
                re.split(r"&&|\|\||;|\|", command[m.end() :], maxsplit=1)[0]
                for m in _PIP.finditer(command)
            ]
    for name in requirement_files:
        commands += (repo / name).read_text(encoding="utf-8", errors="replace").splitlines()
    found = [m for command in commands for m in _ITSELF.finditer(command.split(" #", 1)[0])]
    extras = {e.strip() for m in found for e in (m["extras"] or "").split(",") if e.strip()}
    return bool(found), extras


def _deploy_files(repo: Path) -> list[Path]:
    files: list[Path] = []
    for current, dirs, names in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for name in sorted(names):
            lower = name.lower()
            path = Path(current, name)
            is_deploy = (
                lower == "dockerfile"
                or lower.startswith("dockerfile.")
                or lower.endswith(".dockerfile")
                or lower == "procfile"
                or (lower.endswith(".sh") and not _NOT_DEPLOY.search(lower))
            )
            if is_deploy and not path.is_symlink() and path.stat().st_size <= MAX_FILE_BYTES:
                files.append(path)
    return files


def _commands(path: Path, text: str) -> list[str]:
    """Shell commands in the file: a Dockerfile's RUN instructions, or every line."""
    joined = re.sub(r"\\\r?\n", " ", text)
    lines = [line.strip() for line in joined.splitlines()]
    if "dockerfile" in path.name.lower():
        return [m.group(1) for line in lines if (m := re.match(r"(?i)RUN\s+(.+)", line))]
    if path.name.lower() == "procfile":
        return [line.split(":", 1)[1] for line in lines if ":" in line]
    return [line for line in lines if not line.startswith("#")]


def _words(command: str, *, editable: bool = False) -> list[str]:
    """What each `pip install` in the command is given to install; `-e`'s value if asked."""
    found: list[str] = []
    for match in _PIP.finditer(command):
        rest = command[match.end() :]
        rest = re.split(r"&&|\|\||;|\|", rest, maxsplit=1)[0]
        try:
            words = shlex.split(rest, comments=True)
        except ValueError:
            continue
        skip = False
        for word in words:
            if skip:
                skip = False
                continue
            if word.startswith("-"):
                skip = word in _VALUED and not (editable and word in {"-e", "--editable"})
                continue
            found.append(word)
    return found


def _requirements(command: str) -> list[str]:
    found: list[str] = []
    for word in _words(command):
        if word.startswith((".", "/", "$", "~")) or "://" in word or word.startswith("git+"):
            continue
        try:
            requirement = Requirement(word)
        except InvalidRequirement:
            continue
        if not requirement.url:
            found.append(word)
    return found

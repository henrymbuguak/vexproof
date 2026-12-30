"""Deploy commands are entry points: the server or worker a project is started with runs too.

A project's own code never imports the server that runs it (`gunicorn app.wsgi` in a Procfile),
yet that server's code handles every production request, so a server bug cleared as "never
loaded" is a wrong clear (found by the benchmark on babybuddy, ADR 0023). This module reads the
files that say how a project is started (Procfile, Dockerfile CMD and ENTRYPOINT, compose
`command:` and `entrypoint:`, systemd `ExecStart=`, supervisor `command=`, and shell scripts,
known by their `.sh` ending or, with no ending, by their first line) and turns every command it
finds into closure seeds: a console script of an installed package seeds the module it runs,
`python -m module` seeds that module, and a bare command named like a package with no script
metadata seeds the whole package.

An installed web server counts as started even when no such file names it: a hosting dashboard, or
an install guide, may hold the command (greaterwms names daphne only in its README).

It only widens the closure, so a word that merely looks like a command can cost a clear but
never cause a wrong one.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from packaging.utils import canonicalize_name

from vexproof.domain import Package
from vexproof.sources.tree import SourceTree
from vexproof.static.project import MAX_FILE_BYTES, SKIP_DIRS, inside_file, is_test_path

_COMPOSE = re.compile(r"^(docker-)?compose[\w.-]*\.ya?ml$", re.I)
_DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")
_SHELL_LINE = re.compile(rb"^#!.*\b(?:ba|da|a|z|k)?sh\b")
# Packages that exist to serve an app. They are installed to be run, seldom to be imported.
_WEB_SERVERS = frozenset(
    {
        "bjoern", "cheroot", "daphne", "granian", "gunicorn", "hypercorn", "meinheld", "mod-wsgi",
        "pyuwsgi", "uvicorn", "uwsgi", "waitress",
    }
)  # fmt: skip
_LINE_KEYS = {
    "dockerfile": re.compile(r"^\s*(?:CMD|ENTRYPOINT)\s+(.+)$", re.I),
    "compose": re.compile(r"^\s*(?:command|entrypoint)\s*:\s*(.+)$"),
    "service": re.compile(r"^\s*ExecStart(?:Pre|Post)?\s*=\s*(.+)$"),
    "supervisor": re.compile(r"^\s*command\s*=\s*(.+)$"),
}


@dataclass(frozen=True)
class DeployCommand:
    file: str  # repository-relative path
    words: tuple[str, ...]


def deploy_files(root: Path) -> list[tuple[PurePosixPath, str]]:
    """(path, kind) for every file that can say how the project is started."""
    found: list[tuple[PurePosixPath, str]] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            kind = _kind(name)
            if kind is None and "." in name:
                continue
            rel = PurePosixPath(Path(current, name).relative_to(root).as_posix())
            path = root.joinpath(*rel.parts)
            if is_test_path(rel) or not inside_file(path, root):
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            if kind is None and is_shell_script(path):
                kind = "shell"
            if kind is not None:
                found.append((rel, kind))
    return found


def is_shell_script(path: Path) -> bool:
    """Whether the first line names a shell: `bin/docker-entrypoint` needs no `.sh` ending."""
    with path.open("rb") as file:
        return bool(_SHELL_LINE.match(file.readline(200)))


def _kind(name: str) -> str | None:
    lower = name.lower()
    kinds = (
        ("procfile", lower == "procfile" or lower.startswith("procfile.")),
        (
            "dockerfile",
            lower == "dockerfile"
            or lower.startswith("dockerfile.")
            or lower.endswith(".dockerfile"),
        ),
        ("compose", bool(_COMPOSE.match(name))),
        ("service", lower.endswith(".service")),
        ("supervisor", lower.startswith("supervisor") and lower.endswith((".conf", ".ini"))),
        ("shell", lower.endswith(".sh")),
    )
    return next((kind for kind, hit in kinds if hit), None)


def deploy_commands(root: Path) -> list[DeployCommand]:
    commands: list[DeployCommand] = []
    for rel, kind in deploy_files(root):
        text = root.joinpath(*rel.parts).read_text(encoding="utf-8", errors="replace")
        for line in text.replace("\\\n", " ").splitlines():
            command = _command(line, kind)
            if command:
                commands.append(DeployCommand(str(rel), tuple(_words(command))))
    return commands


def _command(line: str, kind: str) -> str | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if kind == "procfile":
        return stripped.split(":", 1)[1] if ":" in stripped else None
    if kind == "shell":
        return stripped
    match = _LINE_KEYS[kind].match(line)
    return match.group(1) if match else None


def _words(command: str) -> list[str]:
    text = command.strip()
    if text.startswith("["):  # exec form: ["gunicorn", "app.wsgi"] or a YAML list
        return re.findall(r"[\"']([^\"']+)[\"']", text)
    try:
        return shlex.split(text, comments=True)
    except ValueError:
        return text.split()


Seed = tuple[str, str]  # module, why


def deploy_seeds(root: Path, trees: Mapping[Package, SourceTree]) -> list[Seed]:
    """Modules the project's start commands run, with the file that says so, and the modules an
    installed web server starts with."""
    scripts: dict[str, str] = {}
    whole: dict[str, list[str]] = {}
    for tree in trees.values():
        for name, module in tree.scripts.items():
            scripts.setdefault(name, module)
        if not tree.scripts:
            whole[str(canonicalize_name(tree.dist))] = sorted(tree.top_level)
    seeds: list[Seed] = []
    for command in deploy_commands(root):
        words = command.words
        for i, word in enumerate(words):
            base = word.rsplit("/", 1)[-1]
            reason = f"started by `{' '.join(words[:4])}` in {command.file}"
            if base in scripts:
                seeds.append((scripts[base], reason))
            elif str(canonicalize_name(base)) in whole and _identifier(base):
                seeds += [(top, reason) for top in whole[str(canonicalize_name(base))]]
            option = word.rsplit("=", 1)[-1].split(":", 1)[0]
            if _DOTTED.fullmatch(option) and _names_code(option, trees):
                seeds.append((option, reason))
            if base.startswith("python") and i + 2 < len(words) and words[i + 1] == "-m":
                seeds.append((words[i + 2], reason))
    known = {module for module, _ in seeds}
    for tree in trees.values():
        if str(canonicalize_name(tree.dist)) in _WEB_SERVERS:
            reason = f"{tree.dist} is an installed web server, taken as running"
            starts = set(tree.scripts.values()) or tree.top_level
            seeds += [(module, reason) for module in starts - known]
    return sorted(set(seeds))


def _names_code(word: str, trees: Mapping[Package, SourceTree]) -> bool:
    """Whether a dotted word is a module of an installed package, or a name written in one.

    `redbeat.RedBeatScheduler` in `celery beat -S` is; `coverage.xml` and `manage.py` are files.
    """
    parts = word.split(".")
    for end in range(len(parts), 0, -1):
        module = ".".join(parts[:end])
        for tree in trees.values():
            if module in tree.modules:
                rest = parts[end] if end < len(parts) else None
                return rest is None or bool(
                    re.search(
                        rf"\b(?:class|def|import|as)\s[^\n]*\b{rest}\b", tree.source(module) or ""
                    )
                )
    return False


def deploy_packages(root: Path, trees: Mapping[Package, SourceTree]) -> set[Package]:
    """Installed packages whose modules a start command runs, and installed web servers."""
    seeded = {module.split(".")[0] for module, _ in deploy_seeds(root, trees)}
    return {p for p, tree in trees.items() if tree.top_level & seeded}


def _identifier(word: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z][\w.-]*", word))

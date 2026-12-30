"""Packages that run as programs: `RUN pip install ...` in a Dockerfile, `run:` in a GitHub
workflow (ADR 0027), `subprocess.run("black .")` in the project's own code (ADR 0029).

No import shows such a use, so "never imported by your code" says nothing about it: the package
does run, on the machine that builds, tests or serves the project. Its alert is not cleared. The
closure of the running app is left alone, because a tool started as a program is never loaded into
it; what a deployed app is started with is `deploy.py`'s part.

What runs is the package a command names, and what that package imports or declares that it needs:
pipenv starts virtualenv as a program, which no import shows. Reading too much here
can cost a clear and never cause a wrong one, so any word that names an installed console script
counts, wherever it stands in the command.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from email.parser import Parser
from pathlib import Path, PurePosixPath

import yaml
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from vexproof.domain import Package
from vexproof.sources.tree import SourceTree
from vexproof.static.closure import ModuleIndex, expand
from vexproof.static.deploy import deploy_files, is_shell_script
from vexproof.static.launches import Launches, project_launches
from vexproof.static.project import MAX_FILE_BYTES, inside_file

_CI = (
    ".github/workflows/*.y*ml", ".github/actions/**/action.y*ml", ".gitlab-ci.y*ml",
    ".gitlab/**/*.y*ml", ".circleci/config.y*ml", ".travis.y*ml", "azure-pipelines*.y*ml",
    "bitbucket-pipelines.y*ml", ".drone.y*ml", ".appveyor.y*ml", "appveyor.y*ml",
    "buildspec*.y*ml", ".woodpecker.y*ml", ".woodpecker/*.y*ml",
)  # fmt: skip
_CI_SHELL = (".github/**/*", ".gitlab/**/*", ".circleci/**/*", ".travis/**/*")
# Keys whose text is run by a shell in at least one of those systems.
_RUN_KEYS = frozenset(
    {
        "run", "script", "scripts", "before_script", "after_script", "before_install", "install",
        "before_deploy", "after_deploy", "after_success", "after_failure", "command", "commands",
        "bash", "sh", "pwsh", "powershell", "ps", "cmd", "entrypoint", "build_script",
        "test_script", "deploy_script", "before_build", "after_build", "before_test",
        "after_test", "on_success", "on_failure", "on_finish",
    }
)  # fmt: skip
_RUN = re.compile(r"^\s*(?:ONBUILD\s+)?RUN\s+(.+)$", re.I)
_HEREDOC = re.compile(r"<<-?\s*[\"']?(\w+)[\"']?")
_ENDS_COMMAND = re.compile(r"&&|\|\||[;|&\n]|\$\(")
_BREAKS_WORD = re.compile(r"[\s\"'`(){}\[\],]+")
_VERSIONED = re.compile(r"^(pip|python)\d[\d.]*$")
_ASSIGNS = re.compile(r"^\w+=")
_RUNNERS = frozenset({"run", "exec", "sudo", "env", "time", "then", "do"})


@dataclass(frozen=True)
class RunInBuild:
    """Why a package's alert is not cleared, and whether a command names the package itself."""

    reason: str
    named: bool
    # any installed tool may be the program, so a clear for test-only use does not stand either
    any_tool: bool = False


def run_in_build(root: Path, trees: Mapping[Package, SourceTree]) -> dict[Package, RunInBuild]:
    """The installed packages that the project's build and CI commands, and its own code, run."""
    named: dict[Package, str] = {}
    for file, command in build_commands(root):
        for package, word in _named(command, trees):
            named.setdefault(package, f"`{word}` runs in {file}")
    launches = project_launches(root)
    for started, reason in _started_by_code(launches, trees):
        named.setdefault(started, reason)
    found = {p: RunInBuild(reason, named=True) for p, reason in named.items()}
    index = ModuleIndex(trees)
    for tool in sorted(named, key=lambda p: (p.name, p.version)):
        for package in _needs({tool}, index, trees) - found.keys():
            found[package] = RunInBuild(f"{tool.name} can use it, and {named[tool]}", named=False)
    if launches.unknown:
        shown = ", ".join(launches.unknown[:3])
        reason = f"your code starts a program that vexproof cannot name ({shown})"
        tools = {p for p, tree in trees.items() if tree.scripts}
        for package in tools - named.keys():
            found[package] = RunInBuild(
                f"{reason}, and this package installs `{min(trees[package].scripts)}`",
                named=False,
                any_tool=True,
            )
        for package in _needs(tools, index, trees) - found.keys():
            found[package] = RunInBuild(
                f"{reason}, and an installed command can use this package", named=False
            )
    return found


def _started_by_code(
    launches: Launches, trees: Mapping[Package, SourceTree]
) -> Iterator[tuple[Package, str]]:
    """The packages that a string in the project's code names as a command."""
    names = {n for t in trees.values() for n in (*t.scripts, *t.top_level)}
    names |= {str(canonicalize_name(t.dist)) for t in trees.values()}
    seen: set[str] = set()
    for where, text in launches.texts:
        words = {w.rsplit("/", 1)[-1] for w in _BREAKS_WORD.split(text)}
        words |= {_VERSIONED.sub(r"\1", w) for w in words}
        words |= {w.split(".")[0] for w in words} | {str(canonicalize_name(w)) for w in words if w}
        if text in seen or not words & names:  # most strings name nothing: this keeps it fast
            continue
        seen.add(text)
        for package, word in _named(text, trees):
            yield package, f"your code may run `{word}` ({where})"


def _needs(
    tools: set[Package], index: ModuleIndex, trees: Mapping[Package, SourceTree]
) -> set[Package]:
    by_name: dict[str, set[Package]] = {}
    for package in trees:
        by_name.setdefault(canonicalize_name(package.name), set()).add(package)
    seen: set[Package] = set()
    more = set(tools)
    while more - seen:
        seen = expand(seen | more, index, trees, set())
        names = {n for p in seen if p in trees for n in _declared(trees[p])}
        more = {p for n in names for p in by_name.get(n, set())}
    return seen


def _declared(tree: SourceTree) -> set[str]:
    """The distributions a package's metadata asks for, leaving out its optional extras."""
    names: set[str] = set()
    for pattern in ("*.dist-info/METADATA", "PKG-INFO", "*.egg-info/PKG-INFO"):
        for path in tree.root.glob(pattern):
            headers = Parser().parsestr(
                path.read_text(encoding="utf-8", errors="replace"), headersonly=True
            )
            for line in headers.get_all("Requires-Dist") or ():
                try:
                    wanted = Requirement(line)
                except InvalidRequirement:
                    continue
                if wanted.marker is None or "extra" not in str(wanted.marker):
                    names.add(canonicalize_name(wanted.name))
    return names


def build_commands(root: Path) -> list[tuple[str, str]]:
    """(repository-relative file, shell text) of Dockerfile `RUN` steps and CI jobs."""
    found: list[tuple[str, str]] = []
    for rel, kind in deploy_files(root):
        if kind == "dockerfile":
            found += [(str(rel), c) for c in _run_steps(_read(root, rel))]
    for rel in _matching(root, _CI):
        found += [(str(rel), c) for c in _job_commands(_read(root, rel))]
    found += [
        (str(rel), _read(root, rel))
        for rel in _matching(root, _CI_SHELL)
        if rel.suffix == ".sh" or (not rel.suffix and is_shell_script(root.joinpath(*rel.parts)))
    ]
    return found


def _read(root: Path, rel: PurePosixPath) -> str:
    return root.joinpath(*rel.parts).read_text(encoding="utf-8", errors="replace")


def _matching(root: Path, patterns: tuple[str, ...]) -> list[PurePosixPath]:
    paths = {path for pattern in patterns for path in root.glob(pattern)}
    return sorted(
        PurePosixPath(path.relative_to(root).as_posix())
        for path in paths
        if inside_file(path, root) and path.stat().st_size <= MAX_FILE_BYTES
    )


def _run_steps(text: str) -> list[str]:
    # Docker drops comment lines before it joins continued ones
    kept = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    lines = re.sub(r"\\[ \t]*\n", " ", "\n".join(kept)).splitlines()
    steps: list[str] = []
    at = 0
    while at < len(lines):
        match = _RUN.match(lines[at])
        at += 1
        if match is None:
            continue
        steps.append(match.group(1))
        for end in _HEREDOC.findall(match.group(1)):
            while at < len(lines) and lines[at].strip() != end:
                steps.append(lines[at])
                at += 1
    return steps


def _job_commands(text: str) -> list[str]:
    """The shell text in a CI file. One that is not plain YAML has every line read as a command."""
    try:
        documents = list(yaml.compose_all(text, Loader=yaml.SafeLoader))
    except (yaml.YAMLError, RecursionError):
        return text.splitlines()
    found: list[str] = []
    seen: set[int] = set()  # an alias repeats a node: visited once, a file cannot blow up
    stack: list[tuple[yaml.Node, bool]] = [(d, False) for d in documents if d is not None]
    while stack:
        node, runs = stack.pop()
        if isinstance(node, yaml.ScalarNode):
            if runs:
                found.append(node.value)
            continue
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, yaml.SequenceNode):
            stack += [(item, runs) for item in reversed(node.value)]
        elif isinstance(node, yaml.MappingNode):
            stack += [
                (value, isinstance(key, yaml.ScalarNode) and key.value.lower() in _RUN_KEYS)
                for key, value in reversed(node.value)
            ]
    return found


def _named(command: str, trees: Mapping[Package, SourceTree]) -> Iterator[tuple[Package, str]]:
    """The packages a command runs, each with the word that says so."""
    for part in _ENDS_COMMAND.split(command.replace("\\\n", " ")):
        words = [w for w in _BREAKS_WORD.split(part) if w]
        if words and words[0].startswith("#"):
            continue
        if "install" in words:  # what comes after is installed, not run
            words = words[: words.index("install")]
        for i, word in enumerate(words):
            before = words[i - 1] if i else ""
            if before == "-m":
                yield from (
                    (p, word) for p, t in trees.items() if word.split(".")[0] in t.top_level
                )
                continue
            if "/" in word and "/bin/" not in word and "/Scripts/" not in word:
                continue  # a path such as ~/.cache/pip
            base = word.rsplit("/", 1)[-1]
            base = _VERSIONED.sub(r"\1", base)
            starts = not before or before in _RUNNERS or bool(_ASSIGNS.match(before))
            for package, tree in trees.items():
                if base in tree.scripts or (
                    starts
                    and not tree.scripts
                    and re.fullmatch(r"[A-Za-z][\w.-]*", base)
                    and canonicalize_name(base) == canonicalize_name(tree.dist)
                ):
                    yield package, base

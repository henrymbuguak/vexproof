"""Scan the analysed project's own code: production and test code are kept apart."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from vexproof.sources.tree import module_name
from vexproof.static.imports import ModuleImports, scan_source

SKIP_DIRS = frozenset(
    {
        ".git", ".hg", ".svn", ".venv", "venv", "env", ".env", "node_modules", "build", "dist",
        "site-packages", "__pycache__", ".tox", ".nox", ".eggs", ".mypy_cache", ".pytest_cache",
        ".ruff_cache", ".vexproof-cache",
    }
)  # fmt: skip
_TEST_DIRS = frozenset({"tests", "test", "testing"})
MAX_FILE_BYTES = 2_000_000


def is_test_path(rel: PurePosixPath) -> bool:
    name = rel.name
    return (
        any(part in _TEST_DIRS for part in rel.parts[:-1])
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name in {"conftest.py", "tests.py", "test.py"}  # Django keeps tests in app/tests.py
    )


@dataclass
class ProjectScan:
    production: ModuleImports = field(default_factory=ModuleImports)
    tests: ModuleImports = field(default_factory=ModuleImports)
    local_modules: set[str] = field(default_factory=set)
    files: int = 0
    unparsed_files: list[str] = field(default_factory=list)
    computed_dynamic_imports: list[str] = field(default_factory=list)  # "path:line"
    unread: list[str] = field(
        default_factory=list
    )  # production files that are links out, or broken


def inside_file(path: Path, root: Path) -> bool:
    """A regular file whose real location is inside the repository.

    A cloned repository is data: a symlink may point at nothing (an uncloned submodule) or out of
    the repository, at the machine's own files. Either is skipped; a link inside it is followed.
    """
    try:
        real = path.resolve(strict=True)
    except OSError:
        return False
    return real.is_file() and real.is_relative_to(root.resolve())


def unread_note(files: list[str]) -> str:
    """Why nothing may be cleared when such links were skipped."""
    return (
        "project files are links out of the project or to nothing, so their imports are unknown: "
        + ", ".join(files[:3])
    )


# Copies of settings that a deploy puts in place under their real name (`local_settings.py.example`,
# tubesync's `local_settings.py.container`), and templates of other files, which are not code here.
_COPIED = re.compile(r"\.py\.\w+$")
_TEMPLATES = (".mako", ".jinja", ".jinja2", ".j2", ".pyc", ".orig", ".rej", ".bak")


def python_files(root: Path) -> list[PurePosixPath]:
    found: list[PurePosixPath] = []
    for current, dirs, files in os.walk(root):
        here = Path(current)
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and not (here / d / "pyvenv.cfg").exists()
        )
        found += [
            PurePosixPath(here.relative_to(root).as_posix(), f)
            for f in sorted(files)
            if f.endswith(".py") or (_COPIED.search(f) and not f.endswith(_TEMPLATES))
        ]
    return [PurePosixPath(*p.parts) for p in found]


def code_digest(root: Path) -> str:
    """Changes when any production Python file does: what a scan's line numbers rest on."""
    digest = hashlib.sha256()
    for rel in python_files(root):
        path = root.joinpath(*rel.parts)
        if is_test_path(rel) or not inside_file(path, root):
            continue
        digest.update(f"{rel}\0{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return f"v1:{digest.hexdigest()}"


def import_path(rel: PurePosixPath) -> PurePosixPath:
    return PurePosixPath(*rel.parts[1:]) if rel.parts[0] == "src" and len(rel.parts) > 1 else rel


def project_module(rel: PurePosixPath) -> str | None:
    """The module name of a project file; a file no import can spell gets one from its file name.

    `deploy-worker.py` runs as a script and `settings.dist.py` through django-split-settings'
    `include()`, so each is project code too (`deploy_worker`, `settings_dist`).
    """
    path = import_path(rel)
    if _plain(path) and (name := module_name(str(path))):
        return name
    parts = [*path.parts[:-1], path.name.removesuffix(".py")]
    return ".".join(re.sub(r"\W", "_", part) for part in parts) or None


def project_names(files: Iterable[PurePosixPath]) -> dict[PurePosixPath, tuple[str, bool]]:
    """Each file's module name, and whether an import can load it under that name.

    `configuration.example.py` stands in for a `configuration` module that the repository does
    not have, because a deploy copies it there (netbox). Where both files exist, the longer name
    is a file of its own: DefectDojo's `settings.dist.py` must not hide behind `settings.py`.
    """
    found: dict[PurePosixPath, tuple[str, bool]] = {}
    rest: list[PurePosixPath] = []
    for rel in files:
        path = import_path(rel)
        name = module_name(str(path)) if _plain(path) else None
        if name:
            found[rel] = (name, True)
        else:
            rest.append(rel)
    taken = {name for name, _ in found.values()}
    for rel in rest:
        real = module_name(str(import_path(rel)))
        if real and real not in taken:
            taken.add(real)
            found[rel] = (real, rel.name.endswith(".py"))
        elif own := project_module(rel):
            found[rel] = (own, False)
    return found


def _plain(path: PurePosixPath) -> bool:
    return path.name.endswith(".py") and "." not in path.name.removesuffix(".py")


def scan_project(root: Path) -> ProjectScan:
    scan = ProjectScan()
    for rel in python_files(root):
        path = root.joinpath(*rel.parts)
        if not inside_file(path, root):
            if not is_test_path(rel):
                scan.unread.append(str(rel))
            continue
        if path.stat().st_size > MAX_FILE_BYTES:
            continue
        import_rel = import_path(rel)
        module = module_name(str(import_rel))
        if module and rel.name.endswith(".py"):  # a copy (`redis.py.example`) hides no package
            scan.local_modules.add(module.split(".")[0])
        result = scan_source(
            path.read_text(encoding="utf-8", errors="replace"),
            module,
            is_package=import_rel.name == "__init__.py",
        )
        scan.files += 1
        if not result.parsed:
            scan.unparsed_files.append(str(rel))
        target = scan.tests if is_test_path(rel) else scan.production
        if target is scan.production:
            scan.computed_dynamic_imports += [f"{rel}:{line}" for line in result.dynamic_computed]
        target.merge(result)
    return scan

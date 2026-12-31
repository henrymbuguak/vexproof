"""Which modules can the project's code load? A module-level refinement of the import closure.

Chapter 2 asks whether a *package* is reachable. Here the question is per module: a package can
be in use while the module holding a vulnerable function is never loaded (Pillow's `ImageMath`,
Django's `contrib.gis`). Code in a module that is never loaded never runs.

Over-approximation, on purpose. A module is reached when:
- it is project production code;
- a reached module imports it anywhere, including inside functions and `try` blocks;
- a dotted string in reached code names it (settings, `import_string`, URL configs);
- a framework rule says the framework loads it by a computed name (`frameworks.py`);
- it is the parent package of a reached module;
- a command the project is started with runs it (a Procfile's `gunicorn`, `deploy.py`).

What a build or CI command runs is not loaded by the project's code, so it does not join the
closure. It is kept beside it, and is not cleared (`build.py`).

A clear is refused when something could load modules the closure cannot see: a computed import
that no framework rule covers, a package whose source could not be read, or project code that
imports by computed name. Dotted names in the repository's configuration files join the closure
too, and so does every module of a library that finds modules by listing them (ADR 0022).

Each computed import is recorded with what its name is made of (plain, pattern or opaque) and
whether its module lists packages or directories: facts a reviewer reads before writing a
framework rule that covers it (ADR 0008).
"""

from __future__ import annotations

import json
import os
import re
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, astuple, dataclass, field, replace
from pathlib import Path, PurePosixPath

from packaging.utils import canonicalize_name

from vexproof.domain import Package
from vexproof.sources.tree import SourceTree, plugin_modules, write_whole
from vexproof.static.build import RunInBuild, run_in_build
from vexproof.static.closure import STDLIB
from vexproof.static.deploy import deploy_seeds
from vexproof.static.frameworks import (
    COVERED_DYNAMIC_IMPORTS,
    RULES,
    covered_given,
    covered_module,
)
from vexproof.static.imports import ComputedImport, ModuleImports, scan_source
from vexproof.static.project import (
    MAX_FILE_BYTES,
    SKIP_DIRS,
    inside_file,
    is_test_path,
    project_module,
    project_names,
    python_files,
    unread_note,
)
from vexproof.static.wrappers import Source, Wrapper, follow_wrappers

_CACHE = "vexproof-modules.v6.json"  # v6: functions that import the name they are given
PROJECT = "<project>"


@dataclass(frozen=True)
class ModuleSource:
    name: str
    path: Path
    owner: str  # distribution name, or PROJECT
    rel: str  # path shown to people: inside the package, or inside the project


@dataclass
class ModuleReach:
    modules: dict[str, ModuleSource] = field(default_factory=dict)
    reached: dict[str, str] = field(default_factory=dict)  # module -> why it is reached
    via: dict[str, str] = field(default_factory=dict)  # module -> the module that reached it
    project_modules: set[str] = field(default_factory=set)
    # project files that no import can name (`settings.dist.py`): loaded, but not call-path starts
    project_files: set[str] = field(default_factory=set)
    blockers: list[str] = field(default_factory=list)  # reasons no module may be cleared
    # packages installed from outside PyPI, whose code was not read: they may load any module
    outside: tuple[str, ...] = ()
    # entry-point group -> (module, distribution) of each installed plugin in it
    plugins: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    # packages a build or CI command runs (ADR 0027): kept out of the closure, never cleared
    built: dict[Package, RunInBuild] = field(default_factory=dict)

    def is_reached(self, module: str) -> bool:
        return module in self.reached

    def loaded_packages(self) -> dict[str, str]:
        """Each distribution with a reached module -> the first of them, by canonical name."""
        found: dict[str, str] = {}
        for module in sorted(self.reached):
            found.setdefault(str(canonicalize_name(self.modules[module].owner)), module)
        return found

    def why(self, module: str, limit: int = 6) -> str:
        """How `module` is reached, newest step first, e.g. `a (imported by b) <- b (...)`."""
        steps: list[str] = []
        current: str | None = module
        while current in self.reached and len(steps) < limit:
            steps.append(f"{current} ({self.reached[current]})")
            current = self.via.get(current)
        return " <- ".join(steps)


def _scan_tree(tree: SourceTree) -> tuple[dict[str, ModuleImports], frozenset[Wrapper]]:
    """Each module's imports, and the package's functions that import a name they are given."""
    cache = tree.root / _CACHE
    if cache.is_file():
        data = json.loads(cache.read_text(encoding="utf-8"))
        scans = {
            m: ModuleImports(
                imports=set(v["imports"]),
                dynamic_literals=set(v["dynamic_literals"]),
                dynamic_computed=list(v["dynamic_computed"]),
                string_refs=set(v["string_refs"]),
                parsed=v["parsed"],
                computed=[ComputedImport(**c) for c in v["computed"]],
                discovers=v["discovers"],
                wrapped=[ComputedImport(**c) for c in v["wrapped"]],
            )
            for m, v in data["modules"].items()
        }
        return scans, frozenset(Wrapper(*w) for w in data["wrappers"])
    scans = {}
    sources: dict[str, Source] = {}
    for module, rel in tree.modules.items():
        if not rel:
            continue
        text = (tree.root / rel).read_text(encoding="utf-8", errors="replace")
        sources[module] = Source(text, is_package=rel.endswith("__init__.py"))
        scans[module] = scan_source(text, module, is_package=sources[module].is_package)
    wrappers = follow_wrappers(sources, scans)
    modules = {
        m: {
            "imports": sorted(s.imports),
            "dynamic_literals": sorted(s.dynamic_literals),
            "dynamic_computed": s.dynamic_computed,
            "string_refs": sorted(s.string_refs),
            "parsed": s.parsed,
            "computed": [asdict(c) for c in s.computed],
            "discovers": s.discovers,
            "wrapped": [asdict(c) for c in s.wrapped],
        }
        for m, s in scans.items()
    }
    listed = sorted((astuple(w) for w in wrappers), key=str)
    write_whole(cache, json.dumps({"modules": modules, "wrappers": listed}))
    return scans, wrappers


def _load(
    project_root: Path, trees: Mapping[Package, SourceTree], reach: ModuleReach
) -> tuple[dict[str, ModuleImports], list[str]]:
    """Register every module (packages, then project code) and scan its imports.

    A project file that is a link out of the repository, or to nothing, is not read: its code would
    reach the model and the report. What it imports is then unknown, so it blocks clears.
    """
    scans: dict[str, ModuleImports] = {}
    wrappers: dict[str, frozenset[Wrapper]] = {}  # top-level import name -> its functions
    for tree in trees.values():
        found, importers = _scan_tree(tree)
        if importers:
            wrappers |= dict.fromkeys(tree.top_level, importers)
        for module, scan in found.items():
            rel = tree.modules[module]
            reach.modules[module] = ModuleSource(module, tree.root / rel, tree.dist, rel)
            scans[module] = scan
    computed: list[str] = []
    unread: list[str] = []
    sources: dict[str, Source] = {}
    for prel, (given, importable) in project_names(python_files(project_root)).items():
        test = is_test_path(prel)
        name = given
        if test and (name in reach.modules or name.split(".")[0] in STDLIB):
            continue
        if not importable and name in reach.modules:  # `redis.py.example` hides no package
            name = project_module(prel) or name
        path = project_root.joinpath(*prel.parts)
        if not inside_file(path, project_root):
            if not test:
                unread.append(str(prel))
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        sources[name] = Source(text, is_package=prel.name == "__init__.py")
        scan = scan_source(text, name, is_package=sources[name].is_package)
        reach.modules[name] = ModuleSource(name, path, PROJECT, str(prel))  # project wins
        scans[name] = scan
        if test:  # known, but only reached if production code imports it
            continue
        (reach.project_modules if importable else reach.project_files).add(name)
        computed += [f"{prel}:{line}" for line in scan.dynamic_computed]
    if unread:
        reach.blockers.append(unread_note(unread))
    known = {
        m: frozenset().union(*(wrappers.get(top, frozenset()) for top in _tops(scans[m])))
        for m in sources
    }
    follow_wrappers(sources, {m: scans[m] for m in sources}, known)
    return scans, computed


def _tops(scan: ModuleImports) -> set[str]:
    return {name.split(".")[0] for name in scan.imports}


Seed = tuple[str | None, str]  # a module to add, and why


def _close(
    reach: ModuleReach,
    scans: Mapping[str, ModuleImports],
    seeds: Iterable[Seed] | None = None,
) -> None:
    """Grow `reach.reached` until no import, string or rule adds a module.

    Without `seeds`, growth starts from project code, then the modules named in configuration
    files are added; with them, growth continues from those modules. Breadth-first, so each
    module's recorded reason is a shortest chain from project code: `why()` then explains
    `django.contrib.auth.forms` through the admin your code mounts, not through a test runner
    named in Django's default settings.
    """
    frontier: deque[str] = deque()

    def add(module: str | None, reason: str, via: str | None = None) -> None:
        if module is None or module in reach.reached:
            return
        reach.reached[module] = reason
        if via:
            reach.via[module] = via
        frontier.append(module)
        parts = module.split(".")
        for end in range(len(parts) - 1, 0, -1):
            parent = ".".join(parts[:end])
            if parent in reach.modules and parent not in reach.reached:
                reach.reached[parent] = f"parent package of {module}"
                reach.via[parent] = module
                frontier.append(parent)

    def resolve(name: str) -> str | None:
        parts = name.split(".")
        for end in range(len(parts), 0, -1):
            candidate = ".".join(parts[:end])
            if candidate in reach.modules:
                return candidate
        return None

    if seeds is None:
        for module in sorted(reach.project_modules | reach.project_files):
            add(module, "project code")
    else:
        for name, reason in seeds:
            add(resolve(name) if name else None, reason)
    while frontier:
        while frontier:
            module = frontier.popleft()
            scan = scans[module]
            for name in sorted(scan.imports | scan.dynamic_literals):
                add(resolve(name), f"imported by {module}", module)
            in_project = reach.modules[module].owner == PROJECT
            for name in sorted(scan.string_refs):
                if "." not in name and not in_project:
                    # A bare word in library code ("py" as a Pygments language, "json" as a
                    # format) is not evidence of a module reference. Project code keeps every
                    # string: Django's INSTALLED_APPS lists one-word apps. A library that does
                    # import such a word by name passes it to an import function, which is a
                    # literal import or a computed one, recorded separately.
                    continue
                add(resolve(name), f"named in a string in {module}", module)
            for match in _matching(reach, scan, module):
                add(match, f"matches a name that {module} builds", module)
        for name, reason in _by_rule(reach, scans):
            add(resolve(name), reason)


def _by_rule(reach: ModuleReach, scans: Mapping[str, ModuleImports]) -> list[tuple[str, str]]:
    """What frameworks load by name, and the plugins of every entry-point group the code names."""
    paths = {m: s.path for m, s in reach.modules.items()}
    hits = [(h.module, h.reason) for rule in RULES for h in rule(paths, dict(reach.reached))]
    for group, targets in reach.plugins.items():
        if any(group in scans[m].string_refs for m in reach.reached):
            hits += [(t, f"a plugin of {dist}, found through {group}") for t, dist in targets]
    return hits


def _matching(reach: ModuleReach, scan: ModuleImports, module: str) -> list[str]:
    """Modules of the same distribution whose names fit a partly literal computed import, such as
    `__import__(__name__, fromlist=[locale])` in parsedatetime's `pdt_locales`. A library whose
    computed imports were reviewed has an exact rule instead (Pillow loads `_plugins` only)."""
    wrapped = [c for c in scan.wrapped if "." in c.prefix]  # may name any installed package
    if wrapped:
        found = [m for m in reach.modules if any(c.matches(m) for c in wrapped)]
        return sorted({*found, *_matching(reach, replace(scan, wrapped=[]), module)})
    patterns = [c for c in scan.computed if c.kind == "pattern" and "." in c.prefix]
    owner = reach.modules[module].owner
    if not patterns or owner in COVERED_DYNAMIC_IMPORTS or covered_module(module):
        return []
    return sorted(
        m
        for m, source in reach.modules.items()
        if source.owner == owner and any(c.matches(m) for c in patterns)
    )


def module_reachability(
    project_root: Path,
    trees: Mapping[Package, SourceTree],
    failures: Mapping[Package, str],
    blockers: Sequence[str] = (),
    needs: Mapping[Package, Iterable[str]] | None = None,
    *,
    outside: Sequence[str] = (),
) -> ModuleReach:
    """`blockers`: reasons from outside the closure that no clear can rest on it (an incomplete
    inventory, ADR 0024). `needs`: what each unread package in `failures` says it requires.
    `outside`: packages installed from outside PyPI, which are not read (ADR 0032)."""
    reach = ModuleReach(plugins=plugin_modules(trees.values()), outside=tuple(outside))
    reach.blockers.extend(blockers)
    reach.built = run_in_build(project_root, trees)
    scans, computed_in_project = _load(project_root, trees, reach)
    # Reviewed distributions (Django, Pillow) and modules have their discovery covered by
    # framework rules already: Django's apps, management commands and migrations rules.
    discovering = {
        reach.modules[m].owner
        for m, s in scans.items()
        if s.discovers
        and reach.modules[m].owner not in COVERED_DYNAMIC_IMPORTS | {PROJECT}
        and not covered_module(m)
    }
    _close(reach, scans)
    _close(reach, scans, config_seeds(project_root))  # strict: configuration files only widen it
    _close(reach, scans, deploy_seeds(project_root, trees))  # the server it is started with
    _close(reach, scans, _needed(reach, needs or {}))
    _discovered(reach, scans, discovering)
    computed_in_project += [
        f"{reach.modules[m].rel}:{line}"
        for m in sorted(reach.reached)
        if reach.modules[m].owner == PROJECT
        and m not in reach.project_modules | reach.project_files
        for line in scans[m].dynamic_computed
    ]
    for m in [m for m, source in reach.modules.items() if source.owner == PROJECT]:
        if m not in reach.reached:
            del reach.modules[m]  # test code that nothing in production loads

    paths = {m: s.path for m, s in reach.modules.items()}
    uncovered = sorted(
        (
            (m, c)
            for m in reach.reached
            if reach.modules[m].owner not in COVERED_DYNAMIC_IMPORTS | {PROJECT}
            and not covered_module(m)
            and not covered_given(m, paths, reach.reached)
            for c in _computed(scans[m])
        ),
        key=lambda mc: (mc[0], mc[1].line),
    )
    if uncovered:
        reach.blockers.append(
            "reached code imports modules by computed name that no framework rule covers: "
            + ", ".join(f"{m}:{c.line}" for m, c in uncovered[:3])
        )
    if computed_in_project:
        reach.blockers.append(
            "project code imports modules by computed name: " + ", ".join(computed_in_project[:3])
        )
    if failures:
        names = ", ".join(sorted(p.name for p in failures)[:5])
        reach.blockers.append(f"could not read the source of {names}, so its imports are unknown")
    return reach


def _needed(reach: ModuleReach, needs: Mapping[Package, Iterable[str]]) -> list[Seed]:
    """Every module of the packages that an unread package requires: nothing shows which it loads.

    TensorFlow is too large to download, and importing it loads tensorboard, h5py and protobuf
    modules that no other package names (found on photonix).
    """
    by_name = {
        str(canonicalize_name(name)): package.name for package, ns in needs.items() for name in ns
    }
    return [
        (m, f"{by_name[name]}, whose source could not be read, requires {source.owner}")
        for m, source in sorted(reach.modules.items())
        if (name := str(canonicalize_name(source.owner))) in by_name
    ]


def _discovered(
    reach: ModuleReach, scans: Mapping[str, ModuleImports], discovering: set[str]
) -> None:
    """A reached library that finds modules by listing them can load any module of its own.

    Faker lists the folders of `faker.providers` and imports each by name, so every module of a
    discovering distribution joins the closure once any of its modules is reached, and growth
    goes on from there (what Faker's providers import). This only widens the closure.
    """
    while True:
        owners = {reach.modules[m].owner for m in reach.reached} & discovering
        seeds = sorted(
            m for m, src in reach.modules.items() if src.owner in owners and m not in reach.reached
        )
        if not seeds:
            return
        reasons = {
            m: f"{reach.modules[m].owner} finds its own modules by listing them" for m in seeds
        }
        _close(reach, scans, [(m, reasons[m]) for m in seeds])


def _computed(scan: ModuleImports) -> list[ComputedImport]:
    """A module's computed imports; scans cached without kinds count every one as opaque."""
    if scan.computed or not scan.dynamic_computed:
        return scan.computed
    return [ComputedImport(line, "opaque") for line in scan.dynamic_computed]


_CONFIG_SUFFIXES = (".yaml", ".yml", ".toml", ".ini", ".cfg", ".json")
_CONFIG_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")


def config_seeds(project_root: Path) -> list[Seed]:
    """Dotted names in the repository's configuration files, which can name modules to load."""
    seeds: list[Seed] = []
    for rel in config_files(project_root):
        path = project_root.joinpath(*rel.parts)
        text = path.read_text(encoding="utf-8", errors="replace")
        for name in sorted(set(_CONFIG_NAME.findall(text))):
            seeds.append((name, f"named in {rel}"))
    return seeds


def config_files(root: Path) -> list[PurePosixPath]:
    """Configuration files outside test and skipped folders (ADR 0022, section 3)."""
    found: list[PurePosixPath] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            if not (name.endswith(_CONFIG_SUFFIXES) or name == ".env" or name.startswith(".env.")):
                continue
            rel = PurePosixPath(Path(current, name).relative_to(root).as_posix())
            path = root.joinpath(*rel.parts)
            if is_test_path(rel) or not inside_file(path, root):
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            found.append(rel)
    return found

"""Library functions that import the name they are given (ADR 0032)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.trees import make_tree
from vexproof.domain import Package
from vexproof.static.closure import reachability
from vexproof.static.imports import scan_source
from vexproof.static.levels import level0
from vexproof.static.modules import ModuleReach, module_reachability
from vexproof.static.project import scan_project
from vexproof.static.wrappers import Source, Wrapper, follow_wrappers

EVENTLET = Package(name="eventlet", version="0.24.1")
DNS = Package(name="dnspython", version="1.16.0")

PATCHER = """
def inject(module_name, new_globals, *additional_modules):
    return __import__(module_name, {}, {}, module_name.split('.')[:-1])

def import_patched(module_name, *additional_modules, **kw):
    return inject(module_name, None, *additional_modules)
"""
GREENDNS = """
from eventlet import patcher

def import_patched(module_name):
    modules = {}
    return patcher.import_patched(module_name, **modules)

dns = import_patched('dns')
for pkg in ('query', 'name'):
    setattr(dns, pkg, import_patched('dns.' + pkg))
"""


def _project(tmp_path: Path, text: str) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text(text, encoding="utf-8")
    return root


def _eventlet(tmp_path: Path, project: str) -> tuple[Path, dict[Package, object], ModuleReach]:
    root = _project(tmp_path, project)
    lib = {
        "eventlet/__init__.py": "from eventlet.support import greendns\n",
        "eventlet/patcher.py": PATCHER,
        "eventlet/support/__init__.py": "",
        "eventlet/support/greendns.py": GREENDNS,
    }
    dns = {f"dns/{m}.py": "" for m in ("__init__", "query", "name")} | {"dnsx.py": ""}
    trees = {
        EVENTLET: make_tree(tmp_path, EVENTLET, lib),
        DNS: make_tree(tmp_path, DNS, dns),
    }
    return root, dict(trees), module_reachability(root, trees, {})


def test_eventlet_loads_dnspython_through_its_own_function(tmp_path: Path) -> None:
    # the three wrong clears of the evaluation of v1.0.0-rc.2 (flask-restful-example)
    root, trees, reach = _eventlet(tmp_path, "import eventlet\n")
    assert {"dns", "dns.query", "dns.name"} <= reach.reached.keys()
    assert "eventlet.support.greendns" in reach.why("dns.query")
    assert not reach.is_reached("dnsx")
    again = module_reachability(root, trees, {})  # type: ignore[arg-type]  # from the cache
    assert again.reached == reach.reached

    packages = reachability(scan_project(root), trees, {})  # type: ignore[arg-type]
    assert DNS not in packages.production  # the package closure alone would clear it
    assert level0(DNS, packages, trees, {}).cleared  # type: ignore[arg-type]
    decided = level0(DNS, packages, trees, {}, loaded=reach.loaded_packages())  # type: ignore[arg-type]
    assert not decided.cleared
    assert decided.notes == ("your code can load dns without importing it",)


def test_a_library_that_is_not_reached_loads_nothing(tmp_path: Path) -> None:
    _, _, reach = _eventlet(tmp_path, "import json\n")
    assert not reach.is_reached("dns")
    assert "dnspython" not in reach.loaded_packages()


def test_the_project_can_call_a_librarys_function(tmp_path: Path) -> None:
    root = _project(tmp_path, "from lib import load\nload('dns.name')\n")
    lib = Package(name="lib", version="1")
    trees = {
        lib: make_tree(tmp_path, lib, {"lib.py": "def load(n):\n    return __import__(n)\n"}),
        DNS: make_tree(tmp_path, DNS, {"dns/__init__.py": "", "dns/name.py": ""}),
    }
    assert module_reachability(root, trees, {}).is_reached("dns.name")


def _follow(text: str, *, is_package: bool = False) -> tuple[set[str], frozenset[Wrapper]]:
    scan = scan_source(text, "pkg.mod", is_package=is_package)
    before = set(scan.dynamic_literals)
    found = follow_wrappers({"pkg.mod": Source(text, is_package)}, {"pkg.mod": scan})
    return scan.dynamic_literals - before, found


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("def f(n):\n  import_module(n)\nf('a')", {"a"}),
        ("def f(x, n):\n  import_module(n)\nf(1, 'a')\nf(1, n='b')\nf('c')", {"a", "b"}),
        ("def f(*, n):\n  import_module(n)\nf(n='a')", {"a"}),
        ("async def f(n):\n  import_module(n)\nf('.sib')", {"pkg.sib"}),
        ("def f(n):\n  import_module('x.' + n)\nf('a')", set()),  # a pattern already
        ("def f(n):\n  print(n)\nf('a')", set()),
        # methods and constructors: `self` is not in the call
        ("class C:\n  def f(self, n):\n    import_module(n)\nC().f('a')", {"a"}),
        ("class C:\n  def __init__(self, n):\n    import_module(n)\nC('a')", {"a"}),
        (
            "class Lazy:\n  def __init__(self, n):\n    self._n = n\n"
            "  def load(self):\n    return import_module(self._n)\nnp = Lazy('numpy')",
            {"numpy"},
        ),
        # through two functions, whichever is written first
        ("def g(n):\n  return f(n)\ndef f(n):\n  import_module(n)\ng('a')", {"a"}),
    ],
)
def test_names_passed_to_functions_that_import_them(text: str, named: set[str]) -> None:
    assert _follow(text)[0] == named


def test_functions_that_call_each_other_end(tmp_path: Path) -> None:
    text = "def f(n):\n  import_module(n)\n  g(n)\ndef g(n):\n  f(n)\ng('a')"
    named, found = _follow(text)
    assert named == {"a"}
    assert {w.name for w in found} == {"f", "g"}


def test_code_that_does_not_parse_is_left_alone() -> None:
    scan = scan_source("import os\n", "m")
    scan.computed.extend(scan_source("import_module(x)", "m").computed)
    assert follow_wrappers({"m": Source("print 'python 2'")}, {"m": scan}) == frozenset()

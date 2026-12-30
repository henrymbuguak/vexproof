"""What loads modules without an import statement that names them (ADR 0031)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path, PurePosixPath

import pytest

from tests.trees import make_tree
from vexproof.domain import Package
from vexproof.sources.tree import SourceTree
from vexproof.static.modules import module_reachability
from vexproof.static.project import project_module, python_files, scan_project

LIB = Package(name="lib", version="1")
OTHER = Package(name="other", version="1")
GONE = Package(name="huge", version="1")


def _project(root: Path, files: Mapping[str, str]) -> Path:
    for rel, text in files.items():
        path = root / "project" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root / "project"


def _plugin(tree: SourceTree, text: str) -> SourceTree:
    folder = tree.root / f"{tree.dist}-1.dist-info"
    folder.mkdir()
    (folder / "entry_points.txt").write_text(text, encoding="utf-8")
    return tree


@pytest.mark.parametrize(
    ("path", "module"),
    [
        ("app/settings.py", "app.settings"),
        ("src/app/__init__.py", "app"),
        ("app/migrations/0001_initial.py", "app.migrations.0001_initial"),
        ("app/settings.dist.py", "app.settings_dist"),
        ("app/local_settings.py.example", "app.local_settings_py_example"),
        ("bin/run-worker.py", "bin.run_worker"),
        ("my-app/main.py", "my_app.main"),
    ],
)
def test_every_project_file_has_a_module_name(path: str, module: str) -> None:
    assert project_module(PurePosixPath(path)) == module


def test_files_that_no_import_can_name_are_project_code(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "app/settings.py": "include('settings.dist.py')\n",
            "app/settings.dist.py": "INSTALLED_APPS = ['lib.one']\n",
            "app/local.py.container": "APPS = ['lib.two']\n",
            "bin/run-worker.py": "import lib.three\n",
            "app/page.py.jinja": "import lib.four\n",
        },
    )
    files = {f"lib/{n}.py": "" for n in ("__init__", "one", "two", "three", "four")}
    reach = module_reachability(root, {LIB: make_tree(tmp_path, LIB, files)}, {})
    assert {"app.settings", "lib.one", "lib.two", "lib.three"} <= reach.reached.keys()
    assert reach.project_modules == {"app.settings"}  # the others start no call path
    assert reach.project_files == {"app.settings_dist", "app.local", "bin.run_worker"}
    assert not reach.is_reached("lib.four")  # a template of someone else's file
    assert PurePosixPath("app/page.py.jinja") not in python_files(root)


def test_an_example_file_stands_in_for_a_module_the_repository_lacks(tmp_path: Path) -> None:
    files = {
        "app/configuration.example.py": "import lib\n",
        "app/configuration.testing.py": "import other\n",
    }
    trees = {p: make_tree(tmp_path, p, {f"{p.name}/__init__.py": ""}) for p in (LIB, OTHER)}
    reach = module_reachability(_project(tmp_path, files), trees, {})
    assert reach.project_modules == {"app.configuration"}
    assert reach.project_files == {"app.configuration_testing"}
    assert {"lib", "other"} <= reach.reached.keys()


def test_an_example_file_never_hides_an_installed_package(tmp_path: Path) -> None:
    root = _project(tmp_path, {"lib.py.example": "X = 1\n", "app.py": "import lib\n"})
    reach = module_reachability(root, {LIB: make_tree(tmp_path, LIB, {"lib/__init__.py": ""})}, {})
    assert reach.modules["lib"].owner == "lib"
    assert reach.is_reached("lib")
    assert scan_project(root).local_modules == {"app"}


def test_test_code_counts_only_where_production_code_imports_it(tmp_path: Path) -> None:
    trees = {
        LIB: make_tree(tmp_path, LIB, {"lib/__init__.py": ""}),
        OTHER: make_tree(tmp_path, OTHER, {"other/__init__.py": ""}),
    }
    files = {
        "shop/sampledata.py": "from shop.tests.factories import make\n",
        "shop/tests/__init__.py": "",
        "shop/tests/factories.py": "import lib\n__import__(name)\n",
        "shop/tests/test_views.py": "import other\n__import__(name)\n",
    }
    reach = module_reachability(_project(tmp_path, files), trees, {})
    assert reach.is_reached("lib")
    assert not reach.is_reached("other")
    assert "shop.tests.test_views" not in reach.modules
    # a computed import counts in the test file that is loaded, and not in the other
    assert reach.blockers == [
        "project code imports modules by computed name: shop/tests/factories.py:2"
    ]


def test_an_unread_package_loads_what_it_requires(tmp_path: Path) -> None:
    trees = {
        LIB: make_tree(tmp_path, LIB, {"lib/__init__.py": "", "lib/deep.py": ""}),
        OTHER: make_tree(tmp_path, OTHER, {"other/__init__.py": ""}),
    }
    root = _project(tmp_path, {"app.py": "import huge\n"})
    reach = module_reachability(root, trees, {GONE: "too large"}, needs={GONE: ["Lib"]})
    assert reach.reached["lib.deep"] == "huge, whose source could not be read, requires lib"
    assert not reach.is_reached("other")


def test_plugins_are_loaded_once_the_code_names_their_group(tmp_path: Path) -> None:
    files = {"lib/__init__.py": "", "lib/backend.py": "", "lib/idle.py": ""}
    tree = make_tree(
        tmp_path, LIB, files, plugin_groups=frozenset({"queue.backends", "unused.group"})
    )
    _plugin(tree, "[queue.backends]\ndb = lib.backend:Db [extra]\n\n[unused.group]\nx = lib.idle\n")
    host = make_tree(tmp_path, OTHER, {"other/__init__.py": "GROUP = 'queue.backends'\n"})
    trees = {LIB: tree, OTHER: host}
    reach = module_reachability(_project(tmp_path, {"app.py": "import other\n"}), trees, {})
    assert reach.reached["lib.backend"] == "a plugin of lib, found through queue.backends"
    assert not reach.is_reached("lib.idle")
    reach = module_reachability(_project(tmp_path / "2", {"app.py": "import json\n"}), trees, {})
    assert not reach.is_reached("lib.backend")


def test_plugins_of_a_test_runner_are_not_the_app(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, LIB, {"lib/__init__.py": ""}, plugin_groups=frozenset({"pytest11"}))
    _plugin(tree, "[pytest11]\nlib = lib\n")
    root = _project(tmp_path, {"app.py": "GROUP = 'pytest11'\n"})
    assert not module_reachability(root, {LIB: tree}, {}).is_reached("lib")


def test_entry_points_that_cannot_be_read_name_nothing(tmp_path: Path) -> None:
    tree = make_tree(tmp_path, LIB, {"lib/__init__.py": ""}, plugin_groups=frozenset({"g"}))
    _plugin(tree, "no section here\n")
    reach = module_reachability(_project(tmp_path, {"app.py": "X = 'g'\n"}), {LIB: tree}, {})
    assert not reach.is_reached("lib")


def test_a_start_command_can_name_a_class(tmp_path: Path) -> None:
    files = {
        "lib/__init__.py": "",
        "lib/sched.py": "class Beat: ...\n",
        "lib/log.py": "",
        "lib/no.py": "",
    }
    commands = "worker: run -S lib.sched.Beat --logger=lib.log:Logger lib.no.xml manage.py\n"
    root = _project(tmp_path, {"app.py": "", "Procfile": commands})
    reach = module_reachability(root, {LIB: make_tree(tmp_path, LIB, files)}, {})
    assert {"lib.sched", "lib.log"} <= reach.reached.keys()
    assert not reach.is_reached("lib.no")


def test_a_third_party_database_backend_is_loaded_whole(tmp_path: Path) -> None:
    django = Package(name="Django", version="3.0")
    files = {
        "lib/__init__.py": "",
        "lib/mysql/__init__.py": "",
        "lib/mysql/base.py": "class DatabaseWrapper: ...\n",
        "lib/mysql/client.py": "",
        "lib/cache/__init__.py": "",
        "lib/cache/base.py": "class Cache: ...\n",
    }
    trees = {
        LIB: make_tree(tmp_path, LIB, files),
        django: make_tree(tmp_path, django, {"django/__init__.py": ""}),
    }
    root = _project(tmp_path, {"s.py": "import django\nE = 'lib.mysql'\nC = 'lib.cache'\n"})
    reach = module_reachability(root, trees, {})
    assert {"lib.mysql.base", "lib.mysql.client"} <= reach.reached.keys()
    assert not reach.is_reached("lib.cache.base")


def test_a_partly_literal_name_loads_every_module_it_fits(tmp_path: Path) -> None:
    files = {
        "lib/__init__.py": "def load(n):\n    return __import__(f'lib.locales.{n}')\n",
        "lib/locales/__init__.py": "",
        "lib/locales/de.py": "",
        "lib/extra.py": "",
    }
    root = _project(tmp_path, {"app.py": "import lib\n"})
    reach = module_reachability(root, {LIB: make_tree(tmp_path, LIB, files)}, {})
    assert reach.is_reached("lib.locales.de")
    assert not reach.is_reached("lib.extra")


def test_a_reviewed_library_keeps_its_exact_rule(tmp_path: Path) -> None:
    pillow = Package(name="pillow", version="9.0")
    image = "import importlib\ndef init(p):\n    importlib.import_module(f'PIL.{p}')\n"
    files = {"PIL/__init__.py": "_plugins = ['IcoPlugin']\n", "PIL/Image.py": image}
    files |= {"PIL/IcoPlugin.py": "", "PIL/ImageMath.py": ""}
    root = _project(tmp_path, {"app.py": "import PIL.Image\n"})
    reach = module_reachability(root, {pillow: make_tree(tmp_path, pillow, files)}, {})
    assert reach.is_reached("PIL.IcoPlugin")
    assert not reach.is_reached("PIL.ImageMath")

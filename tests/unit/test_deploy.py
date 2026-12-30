"""Deploy commands as entry points: the server a project is started with is in the closure."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.trees import make_tree
from vexproof.domain import Package
from vexproof.sources.tree import SourceTree, _scripts
from vexproof.static.closure import reachability
from vexproof.static.deploy import deploy_commands, deploy_packages, deploy_seeds
from vexproof.static.modules import module_reachability
from vexproof.static.project import scan_project

GUNICORN = Package(name="gunicorn", version="20.1.0")
CELERY = Package(name="celery", version="5.0.0")
HUEY = Package(name="huey", version="2.0.0")  # no script metadata


def _trees(tmp_path: Path) -> dict[Package, SourceTree]:
    return {
        GUNICORN: make_tree(
            tmp_path / "trees",
            GUNICORN,
            {
                "gunicorn/__init__.py": "",
                "gunicorn/app/__init__.py": "",
                "gunicorn/app/wsgiapp.py": "from gunicorn import config\n",
                "gunicorn/config.py": "",
                "gunicorn/http/message.py": "",
            },
            scripts={"gunicorn": "gunicorn.app.wsgiapp"},
        ),
        CELERY: make_tree(
            tmp_path / "trees", CELERY, {"celery/__init__.py": "", "celery/__main__.py": ""}
        ),
        HUEY: make_tree(tmp_path / "trees", HUEY, {"huey/__init__.py": ""}),
    }


def _project(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "project"
    for rel, text in {"app/__init__.py": "", "app/wsgi.py": "", **files}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def _started(root: Path, tmp_path: Path) -> set[str]:
    """What the project's files start, leaving out servers that count for being installed."""
    seeds = deploy_seeds(root, _trees(tmp_path))
    return {module for module, why in seeds if why.startswith("started by")}


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("Procfile", "release: python manage.py migrate\nweb: gunicorn app.wsgi --log-file -\n"),
        ("Dockerfile", 'FROM python:3.9\nRUN pip install gunicorn\nCMD ["gunicorn", "app.wsgi"]\n'),
        ("docker/docker-compose.yml", "services:\n  web:\n    command: gunicorn app.wsgi -b :80\n"),
        ("contrib/app.service", "[Service]\nExecStart=/venv/bin/gunicorn --config c.py app.wsgi\n"),
        ("deploy/start.sh", "#!/bin/sh\nset -e\nexec gunicorn \\\n  app.wsgi\n"),
        ("bin/docker-entrypoint", "#!/usr/bin/env bash\nexec gunicorn app.wsgi\n"),
    ],
)
def test_a_start_command_seeds_its_server(tmp_path: Path, rel: str, text: str) -> None:
    root = _project(tmp_path, {rel: text})
    trees = _trees(tmp_path)
    seeds = deploy_seeds(root, trees)
    assert [m for m, _ in seeds] == ["gunicorn.app.wsgiapp"]
    assert rel in seeds[0][1]
    assert deploy_packages(root, trees) == {GUNICORN}
    reach = module_reachability(root, trees, {})
    assert reach.is_reached("gunicorn.config")
    assert "started by" in reach.why("gunicorn.config")
    assert not reach.is_reached("gunicorn.http.message")  # still per module
    packages = reachability(scan_project(root), trees, {}, deploy_packages(root, trees))
    assert GUNICORN in packages.production


def test_python_m_and_packages_without_script_metadata(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "Procfile": "worker: python -m celery worker\nweb: huey-serve app.wsgi:app\n",
            "supervisord.conf": "[program:x]\ncommand=huey app.tasks\n",
        },
    )
    seeds = _started(root, tmp_path)
    assert seeds == {"celery", "huey"}  # -m celery; a bare package name, no script metadata


def test_nothing_from_comments_tests_or_other_files(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "Procfile": "# web: gunicorn app.wsgi\n",
            "tests/run.sh": "gunicorn app.wsgi\n",
            "README.md": "Run it with gunicorn app.wsgi\n",
            "Dockerfile": 'RUN gunicorn --version\nCMD ["python", "manage.py", "runserver"]\n',
            "broken.sh": "echo 'unterminated\n",
            "NOTES": "gunicorn app.wsgi\n",  # no first line that names a shell
            "bin/tool": "#!/usr/bin/env python\nX = 'gunicorn app.wsgi'\n",
            "tests/start": "#!/bin/sh\ngunicorn app.wsgi\n",
        },
    )
    assert _started(root, tmp_path) == set()
    assert [c.file for c in deploy_commands(root)].count("Procfile") == 0


def test_console_scripts_from_entry_points() -> None:
    text = (
        "[console_scripts]\ngunicorn = gunicorn.app.wsgiapp:run\n\n[paste.server_runner]\nx = y:z\n"
    )
    assert _scripts(text) == {"gunicorn": "gunicorn.app.wsgiapp"}
    assert _scripts(None) == {}
    assert _scripts("[broken") == {}


def test_scripts_survive_the_tree_cache(tmp_path: Path) -> None:
    tree = _trees(tmp_path)[GUNICORN]
    tree.save()
    assert SourceTree.load(tree.root).scripts == {"gunicorn": "gunicorn.app.wsgiapp"}


def test_an_installed_web_server_counts_as_running(tmp_path: Path) -> None:
    """greaterwms names daphne only in its README, and its whole stack was "never loaded"."""
    waitress = Package(name="waitress", version="2.0.0")
    trees = _trees(tmp_path)
    trees[waitress] = make_tree(tmp_path / "trees", waitress, {"waitress/__init__.py": ""})
    root = _project(tmp_path, {"README.md": "Run it with gunicorn app.wsgi\n"})
    seeds = dict(deploy_seeds(root, trees))
    # celery is no web server; waitress has no script metadata, so all of it counts
    assert set(seeds) == {"gunicorn.app.wsgiapp", "waitress"}
    assert seeds["waitress"] == "waitress is an installed web server, taken as running"
    assert deploy_packages(root, trees) == {GUNICORN, waitress}
    assert module_reachability(root, trees, {}).is_reached("gunicorn.config")


def test_a_start_command_says_more_than_being_installed(tmp_path: Path) -> None:
    root = _project(tmp_path, {"Procfile": "web: gunicorn app.wsgi\n"})
    reasons = [why for module, why in deploy_seeds(root, _trees(tmp_path)) if "gunicorn" in module]
    assert reasons == ["started by `gunicorn app.wsgi` in Procfile"]

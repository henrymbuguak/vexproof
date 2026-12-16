"""The inventory is the installed set: project Python, deploy installs, resolution, blockers."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from packaging.version import Version

from tests.unit.test_resolve import FakeIndex
from vexproof.domain import Package
from vexproof.ingest.deploy_installs import deploy_requirements
from vexproof.ingest.inventory import merge, resolve_roots
from vexproof.ingest.metadata import Unreadable
from vexproof.ingest.python import ProjectPython, commit_cutoff, project_python
from vexproof.ingest.requirements import read_requirements
from vexproof.static.closure import reachability
from vexproof.static.project import ProjectScan

CUTOFF = datetime(2021, 5, 26, 23, 59, 59, tzinfo=UTC)
PY38 = ProjectPython((Version("3.8"),), "runtime.txt")
UNSTATED = ProjectPython((Version("3.7"), Version("3.8"), Version("3.9")), "commit date")


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


# --- the project's Python ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("files", "expected", "source"),
    [
        ({"runtime.txt": "python-3.8.9\n"}, "3.8", "runtime.txt"),
        ({".python-version": "3.7.4\n"}, "3.7", ".python-version"),
        (
            {"docker/Dockerfile": "FROM node:14 AS assets\nFROM python:3.9-slim\n"},
            "3.9",
            "docker/Dockerfile",
        ),
        (
            {"Dockerfile": "FROM python:3-alpine3.12\n", "setup.cfg": ""},
            "3.8 3.9 3.10",
            "commit date",
        ),
        (
            {"setup.py": "setup(python_requires='>=3.6, <4')\n", "runtime.txt": "no version"},
            "3.6",
            "setup.py",
        ),
        ({"pyproject.toml": '[project]\nrequires-python = ">=3.7"\n'}, "3.7", "pyproject.toml"),
        (
            {"pyproject.toml": '[tool.poetry.dependencies]\npython = "^3.8"\n'},
            "3.8",
            "pyproject.toml",
        ),
        ({".travis.yml": "language: python\npython: 3.5\n"}, "3.5", ".travis.yml"),
        (
            {".github/workflows/ci.yml": "matrix:\n  python-version: [3.8, 3.6, '3.7']\n"},
            "3.6",
            ".github/workflows/ci.yml",
        ),
        ({}, "3.8 3.9 3.10", "commit date"),  # 3.10 was released 2021-10-04
    ],
)
def test_the_python_a_project_states(
    tmp_path: Path, files: dict[str, str], expected: str, source: str
) -> None:
    write(tmp_path, files)
    found = project_python(tmp_path, datetime(2022, 1, 1, tzinfo=UTC))
    assert found.versions == tuple(Version(v) for v in expected.split())
    assert found.source == source


def test_without_a_stated_version_the_last_three_releases_by_the_commit_date(
    tmp_path: Path,
) -> None:
    def versions(day: datetime) -> list[str]:
        return [str(v) for v in project_python(tmp_path, day).versions]

    assert versions(datetime(2020, 12, 3, tzinfo=UTC)) == ["3.7", "3.8", "3.9"]
    assert versions(datetime(2017, 12, 30, tzinfo=UTC)) == ["3.5", "3.6"]
    assert versions(datetime(2010, 1, 1, tzinfo=UTC)) == ["3.5"]
    assert str(project_python(tmp_path, datetime(2017, 12, 30, tzinfo=UTC))) == (
        "3.5, 3.6 (commit date)"
    )


def test_the_cutoff_is_the_end_of_the_commits_day_in_utc(tmp_path: Path) -> None:
    env = {
        "GIT_AUTHOR_DATE": "2021-05-26T09:48:23+03:00",
        "GIT_COMMITTER_DATE": "2021-05-27T01:30:00+03:00",  # 26 May, 22:30 UTC
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "HOME": str(tmp_path),
    }
    write(tmp_path, {"a.txt": "a"})
    for args in (["init", "-q"], ["add", "a.txt"], ["commit", "-q", "-m", "a"]):
        subprocess.run(["git", *args], cwd=tmp_path, env=env, check=True)  # noqa: S603, S607
    assert commit_cutoff(tmp_path) == datetime(2021, 5, 26, 23, 59, 59, tzinfo=UTC)
    now = datetime(2030, 1, 1, tzinfo=UTC)
    assert commit_cutoff(tmp_path / "not-a-repo-dir-x", now) == now


# --- deploy files ------------------------------------------------------------------------------


def test_packages_deploy_files_install_by_name(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "docker/Dockerfile": "FROM python:3.9\n"
            "RUN pip install --no-cache-dir -r /tmp/r.txt && \\\n    pip install uwsgi\n",
            "Dockerfile": "RUN python -m pip install --upgrade pipenv 'gunicorn==20.1.0' -e . "
            "--index-url https://example/simple ./local.whl git+https://x/y.git\n",
            "Procfile": "release: pip install whitenoise\nweb: gunicorn app.wsgi\n",
            "deploy.sh": "#!/bin/sh\n# pip install commented\n"
            "pip3 install celery[redis]; echo done\n",
            "scripts/run_tests.sh": "pip install pytest\n",
            "tests/Dockerfile": "RUN pip install selenium\n",
        },
    )
    assert deploy_requirements(tmp_path) == {
        "Dockerfile": ["pipenv", "gunicorn==20.1.0"],
        "Procfile": ["whitenoise"],
        "deploy.sh": ["celery[redis]"],
        "docker/Dockerfile": ["uwsgi"],
    }


# --- requirements roots ------------------------------------------------------------------------


def test_each_requirements_file_no_other_includes_is_a_root(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "requirements.txt": "-r requirements/base.txt\ngunicorn\n",
            "requirements/base.txt": "Django>=2.2,<3\nrequests  # http\n"
            'backports.zoneinfo; python_version < "3.9"\n-e .\n',
            "requirements/dev.txt": "-r base.txt\npytest==6.2.4\n",
        },
    )
    read = read_requirements(tmp_path)
    assert read.roots == {
        "requirements.txt": [
            "Django>=2.2,<3",
            "requests",
            'backports.zoneinfo; python_version < "3.9"',
            "gunicorn",
        ],
        "requirements/dev.txt": [
            "Django>=2.2,<3",
            "requests",
            'backports.zoneinfo; python_version < "3.9"',
            "pytest==6.2.4",
        ],
    }


# --- resolution into the inventory -------------------------------------------------------------


def _index() -> FakeIndex:
    index = FakeIndex()
    index.add("requests", "2.25.1", ["urllib3<1.27", "certifi"])
    index.add("urllib3", "1.26.4")
    index.add("certifi", "2020.12.5")
    index.add("uwsgi", "2.0.19.1", kind="sdist")
    index.add("pytest", "6.2.4", ["py"])
    index.add("py", "1.10.0")
    return index


def test_roots_and_deploy_installs_resolve_to_the_installed_set(tmp_path: Path) -> None:
    write(tmp_path, {"requirements.txt": "requests==2.25.1\n", "dev-requirements.txt": ""})
    read = read_requirements(tmp_path)
    result = resolve_roots(
        read, {"Dockerfile": ["uwsgi"]}, index=_index(), python=PY38, cutoff=CUTOFF
    )
    assert result.packages == {
        ("requests", "2.25.1"),
        ("urllib3", "1.26.4"),
        ("certifi", "2020.12.5"),
        ("uwsgi", "2.0.19.1"),
    }
    assert result.blockers == ()
    assert result.unresolved == {}
    packages = merge((), read, frozenset({"requests"}), result.packages)
    found = {p.name: (p.found, p.direct) for p in packages}
    assert found["requests"] == ("pinned", True)
    assert found["urllib3"] == ("resolved", False)


def test_a_root_that_cannot_be_resolved_blocks_clears(tmp_path: Path) -> None:
    write(tmp_path, {"requirements.txt": "requests==9.9\n"})
    result = resolve_roots(
        read_requirements(tmp_path), {}, index=_index(), python=PY38, cutoff=CUTOFF
    )
    assert result.packages == set()
    assert len(result.blockers) == 1
    assert "requirements.txt installs could not be resolved" in result.blockers[0]


def test_a_package_whose_dependencies_cannot_be_read_blocks_clears(tmp_path: Path) -> None:
    index = _index()
    index.add(
        "mystery", "1.0", Unreadable("setup.py install_requires cannot be read"), kind="sdist"
    )
    write(tmp_path, {"requirements.txt": "mystery\n"})
    result = resolve_roots(read_requirements(tmp_path), {}, index=index, python=PY38, cutoff=CUTOFF)
    assert result.unresolved == {
        "mystery": "mystery-1.0.tar.gz: setup.py install_requires cannot be read"
    }
    assert "dependencies of mystery could not be read" in result.blockers[0]


def test_deploy_installs_alone_are_resolved(tmp_path: Path) -> None:
    result = resolve_roots(
        read_requirements(tmp_path),
        {"Dockerfile": ["uwsgi"]},
        index=_index(),
        python=PY38,
        cutoff=CUTOFF,
    )
    assert result.packages == {("uwsgi", "2.0.19.1")}


def _versioned_index() -> FakeIndex:
    index = _index()
    index.add("backports-zoneinfo", "0.2.1")
    index.add("modern", "1.0", requires_python=">=3.8")
    return index


def test_without_a_stated_python_the_inventory_is_the_union_over_versions(
    tmp_path: Path,
) -> None:
    write(
        tmp_path,
        {"requirements.txt": 'requests==2.25.1\nbackports.zoneinfo; python_version < "3.9"\n'},
    )
    result = resolve_roots(
        read_requirements(tmp_path), {}, index=_versioned_index(), python=UNSTATED, cutoff=CUTOFF
    )
    assert ("backports-zoneinfo", "0.2.1") in result.packages  # only on 3.7 and 3.8
    assert ("requests", "2.25.1") in result.packages
    assert result.blockers == ()
    assert result.notes == ()


def test_an_inferred_python_the_root_cannot_install_on_is_left_out(tmp_path: Path) -> None:
    write(tmp_path, {"requirements.txt": "modern==1.0\n"})
    result = resolve_roots(
        read_requirements(tmp_path), {}, index=_versioned_index(), python=UNSTATED, cutoff=CUTOFF
    )
    assert result.packages == {("modern", "1.0")}
    assert result.blockers == ()
    assert result.notes == (
        "requirements.txt does not resolve on Python 3.7, so the project cannot have run "
        "there; left out",
    )


def test_a_root_no_inferred_python_installs_blocks_clears(tmp_path: Path) -> None:
    write(tmp_path, {"requirements.txt": "requests==9.9\n"})
    result = resolve_roots(
        read_requirements(tmp_path), {}, index=_index(), python=UNSTATED, cutoff=CUTOFF
    )
    assert len(result.blockers) == 1
    assert "Python 3.7: " in result.blockers[0]
    assert "Python 3.9: " in result.blockers[0]


def test_a_stated_python_the_root_cannot_install_on_blocks_clears(tmp_path: Path) -> None:
    write(tmp_path, {"requirements.txt": "modern==1.0\n"})
    stated = ProjectPython((Version("3.7"),), "runtime.txt")
    result = resolve_roots(
        read_requirements(tmp_path), {}, index=_versioned_index(), python=stated, cutoff=CUTOFF
    )
    assert result.packages == set()
    assert "requirements.txt installs could not be resolved" in result.blockers[0]


def test_syft_packages_keep_their_place_and_learn_how_they_were_found(tmp_path: Path) -> None:
    write(tmp_path, {"requirements.txt": "six==1.16.0\n"})
    syft = (
        Package(name="six", version="1.16.0", found="syft"),
        Package(name="lockonly", version="1.0", found="syft"),
    )
    merged = {p.name: p.found for p in merge(syft, read_requirements(tmp_path), frozenset())}
    assert merged == {"six": "pinned", "lockonly": "syft"}


def test_inventory_blockers_stop_package_clears() -> None:
    reach = reachability(ProjectScan(), {}, {}, blockers=["the inventory is incomplete"])
    assert reach.blockers == ["the inventory is incomplete"]

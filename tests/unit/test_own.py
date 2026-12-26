"""The project's own setup.py, setup.cfg or pyproject.toml as a source of the inventory."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from packaging.version import Version

from tests.unit.test_inventory import write
from tests.unit.test_resolve import FakeIndex
from vexproof.domain import Package
from vexproof.ingest.deploy_installs import deploy_requirements, installs_itself
from vexproof.ingest.inventory import add_own, resolve_roots, without_ranges
from vexproof.ingest.own import own_requirements
from vexproof.ingest.python import ProjectPython, project_python
from vexproof.ingest.requirements import read_requirements

CUTOFF = datetime(2022, 5, 31, 23, 59, 59, tzinfo=UTC)
PY39 = ProjectPython((Version("3.9"),), "Dockerfile")
SETUP = (
    "from setuptools import setup\n"
    "setup(name='shop', install_requires=['Django==3.2.*', 'babel'],\n"
    "      extras_require={'mysql': ['mysqlclient'], 'dev': ['flake8==4.0.*']})\n"
)


def test_a_project_that_lists_its_packages_only_in_its_own_setup_script(tmp_path: Path) -> None:
    """As pretix does: src/setup.py, installed by the Dockerfile with one of its extras."""
    repo = write(
        tmp_path,
        {
            "src/setup.py": SETUP,
            "docs/setup.py": "from setuptools import setup\nsetup(install_requires=['sphinx'])\n",
            "Dockerfile": "FROM python:3.9\n"
            'RUN pip install -U pip && cd src && pip install -e ".[mysql]" gunicorn\n',
        },
    )
    index = FakeIndex()
    for name, version in (
        ("Django", "3.2.13"),
        ("Django", "4.0.4"),
        ("babel", "2.10.1"),
        ("mysqlclient", "2.1.0"),
        ("flake8", "4.0.1"),
        ("gunicorn", "20.1.0"),
        ("pip", "22.1.2"),
    ):
        index.add(name, version)
    itself, extras = installs_itself(repo)
    assert (itself, extras) == (True, {"mysql"})
    read, deploy = read_requirements(repo), deploy_requirements(repo)
    own = add_own(read, deploy, own_requirements(repo, (3, 9), extras, nested=True), needed=True)
    assert own.names == {"django", "babel", "mysqlclient"}
    roots = resolve_roots(own.read, own.deploy, index=index, python=PY39, cutoff=CUTOFF)
    assert dict(roots.packages) == {
        "django": "3.2.13",
        "babel": "2.10.1",
        "mysqlclient": "2.1.0",
        "gunicorn": "20.1.0",
        "pip": "22.1.2",
    }
    assert roots.blockers == own.blockers == ()
    assert own.notes == ("no file read here installs the extras dev of src/setup.py; left out",)


def test_beside_a_requirements_file_only_what_it_does_not_name_is_added(tmp_path: Path) -> None:
    repo = write(tmp_path, {"setup.py": SETUP, "requirements.txt": "django==3.2.9\n"})
    read = read_requirements(repo)
    own = add_own(read, {}, own_requirements(repo, (3, 9)), needed=False)
    assert own.read.roots == {"requirements.txt": ["django==3.2.9"]}
    kept = [line for line in own.deploy["setup.py"] if "extra" not in line]
    assert kept == ["babel"]


@pytest.mark.parametrize(
    ("files", "why"),
    [
        (
            {"setup.py": "from setuptools import setup\nsetup(install_requires=find())\n"},
            "setup.py",
        ),
        (
            {"pyproject.toml": '[tool.poetry.dependencies]\npython = "^3.9"\nflask = "^2"\n'},
            "Poetry",
        ),
        ({"Pipfile": '[packages]\nflask = "*"\n'}, "Pipenv"),
    ],
)
def test_packages_that_cannot_be_read_block_every_clear(
    tmp_path: Path, files: dict[str, str], why: str
) -> None:
    repo = write(tmp_path, files)
    declared = own_requirements(repo, (3, 9))
    read = read_requirements(repo)
    [blocker] = add_own(read, {}, declared, needed=True).blockers
    assert why in blocker
    assert "may be missing some" in blocker
    beside_a_lockfile = add_own(read, {}, declared, needed=False)
    assert beside_a_lockfile.blockers == ()
    assert why in beside_a_lockfile.notes[0]


def test_metadata_files_that_declare_nothing_are_not_a_source(tmp_path: Path) -> None:
    repo = write(
        tmp_path,
        {
            "setup.cfg": "[flake8]\nmax-line-length = 100\n",
            "pyproject.toml": "[tool.black]\nline-length = 100\n",
        },
    )
    assert own_requirements(repo, (3, 9), nested=True) == ()


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("pip install .", (True, set())),
        ("pip install -e ./src[a,b]", (True, {"a", "b"})),
        ("pip install --editable='.[a]' && [ -f x ]", (True, {"a"})),
        ("pip install shop && cp . /app", (False, set())),
    ],
)
def test_a_deploy_file_that_installs_the_project(
    tmp_path: Path, command: str, expected: tuple[bool, set[str]]
) -> None:
    assert installs_itself(write(tmp_path, {"Dockerfile": f"RUN {command}\n"})) == expected


def test_a_requirements_file_that_installs_the_project(tmp_path: Path) -> None:
    repo = write(tmp_path, {"requirements.txt": "-e .[a]  # the app\nflask\n"})
    assert installs_itself(repo, ["requirements.txt"]) == (True, {"a"})


def test_a_range_that_syft_reports_as_a_version_is_dropped_and_noted() -> None:
    real = Package(name="markdown", version="3.3.4")
    kept, notes = without_ranges([real, Package(name="Django", version="3.2.")])
    assert kept == (real,)
    assert notes == ("django: Syft read a range such as ==1.2.* as a version; left out",)
    assert without_ranges([real]) == ((real,), ())


def test_a_python_the_package_metadata_rules_out_is_passed_over(tmp_path: Path) -> None:
    """As mealie does: runtime.txt says 3.8 for the site that builds its documentation."""
    repo = write(
        tmp_path,
        {"runtime.txt": "3.8", "pyproject.toml": '[tool.poetry.dependencies]\npython = "^3.10"\n'},
    )
    assert str(project_python(repo, CUTOFF)) == "3.10 (pyproject.toml)"


def test_a_setup_script_that_reads_the_requirements_file_adds_nothing_to_it(
    tmp_path: Path,
) -> None:
    """As searxng does, in a way the reader cannot follow, and its scripts install the project."""
    script = (
        "from setuptools import setup\nfrom shop import lines\n"
        "setup(install_requires=lines('requirements.txt'))\n"
    )
    repo = write(tmp_path, {"setup.py": script, "requirements.txt": "flask==2.1.2\n"})
    read = read_requirements(repo)
    own = add_own(read, {}, own_requirements(repo, (3, 9)), needed=True)
    assert own.blockers == ()
    assert "setup.py" in own.notes[0]

"""Packages installed from outside PyPI are named, and nothing is claimed past them (ADR 0032)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vexproof.domain import (
    NEVER_LOADED,
    Advisory,
    Candidate,
    Evidence,
    Finding,
    Level,
    Package,
)
from vexproof.evidence.clear import clear_by_module
from vexproof.ingest.deploy_installs import deploy_outside, deploy_requirements
from vexproof.ingest.inventory import not_read
from vexproof.ingest.lockfiles import read_lockfiles
from vexproof.ingest.outside import outside_name
from vexproof.ingest.own import own_requirements
from vexproof.ingest.requirements import ENVIRONMENT, read_requirements
from vexproof.pipeline import collect_inventory
from vexproof.static.modules import ModuleReach


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("git+https://github.com/JSv4/PDF-Preprocessors@v1.0.5", "PDF-Preprocessors"),
        ("git+https://user:secret@example.com/me/tool.git@main#egg=tool-kit[x]==1.0", "tool-kit"),
        ("git+ssh://git@github.com/me/tool.git", "tool"),
        ("-e git+https://github.com/me/tool.git#egg=other", "other"),
        ("silme @ https://github.com/mozilla/silme/archive/v0.11.2.zip --hash=sha256:0", "silme"),
        ("https://example.com/files/tool-1.0-py3-none-any.whl", "tool-1.0-py3-none-any"),
        ("https://user:secret@example.com", "a package with no name"),
        ("https://user:secret@example.com/", "a package with no name"),
        ("'git+https://github.com/me/tool'", "tool"),
        ("../sibling", "sibling"),
        ("/opt/wheels/tool.tar.gz", "tool"),
        ("https://example.com/GDAL.whl ; sys_platform == 'win32'", None),
        ("tool @ https://example.com/a.whl ; sys_platform == 'win32'", None),
        ("https://example.com/tool.whl ; sys_platform == 'linux'", "tool"),
        ("-e .", None),
        ("-e .[dev]", None),
        (".", None),
        ("django==3.2", None),
        ("--index-url https://pypi.example.com/simple", None),
        ("-f https://download.example.com/whl.html", None),
    ],
)
def test_what_a_requirement_line_installs_from_outside_pypi(line: str, name: str | None) -> None:
    assert outside_name(line, ENVIRONMENT) == name


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def test_requirements_files_and_deploy_files_say_what_they_install(tmp_path: Path) -> None:
    repo = _write(
        tmp_path,
        {
            "requirements.txt": "-e .\n./libs/ours\ndjango==3.2\ngit+https://x.org/me/tool\n",
            "libs/ours/setup.py": "",
            "Dockerfile": (
                "RUN pip install -e git+https://x.org/me/worker.git gunicorn\n"
                "RUN pip install /wheels/*.whl . $EXTRA\n"
            ),
        },
    )
    read = read_requirements(repo)
    assert set(read.pins) == {("django", "3.2")}
    assert read.outside == {"tool": "requirements.txt"}
    assert read.folders == {"libs/ours": "requirements.txt"}
    assert deploy_outside(repo) == {"worker": "Dockerfile"}
    assert deploy_requirements(repo) == {"Dockerfile": ["gunicorn"]}
    outside, folder = not_read(read.outside, read.folders)
    assert "installs tool from outside PyPI" in outside
    assert "libs/ours" in folder
    assert not_read((), {}) == ()


def test_lockfiles_and_setup_scripts_name_them_too(tmp_path: Path) -> None:
    repo = _write(
        tmp_path,
        {
            "Pipfile.lock": json.dumps(
                {"default": {"a": {"git": "x", "ref": "1"}, "me": {"path": ".", "editable": True}}}
            ),
            "poetry.lock": (
                '[[package]]\nname = "b"\nversion = "1"\nsource = {type = "git", url = "x"}\n'
                '[[package]]\nname = "ours"\nversion = "1"\nsource = {type = "directory"}\n'
            ),
            "uv.lock": '[[package]]\nname = "c"\nversion = "1"\nsource = {git = "x"}\n',
            "setup.py": "from setuptools import setup\n"
            "setup(install_requires=['d @ git+https://x.org/d.git', 'e'])\n",
        },
    )
    assert read_lockfiles(repo).outside.keys() == {"a", "b", "c"}
    [own] = own_requirements(repo, (3, 12))
    assert own.outside == ["d"]


def test_the_inventory_says_so_and_blocks(tmp_path: Path) -> None:
    repo = _write(tmp_path, {"requirements.txt": "git+https://u:secret@x.org/me/tool\n"})
    inventory = collect_inventory(repo, None, lambda _: {"bomFormat": "CycloneDX"})
    assert inventory.outside == ("tool",)
    assert "tool" in inventory.blockers[0]
    assert "secret" not in inventory.blockers[0]


def test_never_loaded_is_not_claimed_beside_code_nobody_read() -> None:
    # OpenContracts: pdfminer was called never loaded, and a package from Git loads it
    finding = Finding(
        id="GHSA-x:pdfminer-six@1",
        package=Package(name="pdfminer-six", version="1"),
        advisory=Advisory(id="GHSA-x"),
        evidence=Evidence(
            level=Level.L1_SYMBOL,
            candidates=(
                Candidate(
                    qualname="pdfminer.cmapdb.load", module="pdfminer.cmapdb", file="c.py",
                    changed_lines=1,
                ),
            ),
        ),
    )  # fmt: skip
    blocked = clear_by_module(finding, ModuleReach(blockers=["unknown"]))
    assert blocked.probably_not_loaded is not None
    held = clear_by_module(finding, ModuleReach(blockers=["unknown"], outside=("tool",)))
    assert held.verdict is None
    assert held.probably_not_loaded is None
    assert held.evidence is not None
    assert "installs tool from outside PyPI" in held.evidence.notes[-1]
    assert NEVER_LOADED not in held.evidence.notes[-1]

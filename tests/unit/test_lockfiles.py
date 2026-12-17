"""Complete lockfiles are the inventory, not resolved again (ADR 0024)."""

from __future__ import annotations

import json
from pathlib import Path

from tests.unit.test_inventory import CUTOFF, PY38, _index, write
from vexproof.ingest.inventory import merge, not_locked, resolve_roots
from vexproof.ingest.lockfiles import read_lockfiles
from vexproof.ingest.requirements import read_requirements
from vexproof.pipeline import collect_inventory

PIPFILE_LOCK = {
    "_meta": {"hash": {"sha256": "x"}},
    "default": {
        "Django": {"hashes": [], "index": "pypi", "version": "==3.2.4"},
        "sqlparse": {"version": "==0.4.1", "markers": "python_version >= '3.5'"},
        "mylib": {"git": "https://example.org/mylib.git", "ref": "abc"},
    },
    "develop": {"pytest": {"version": "==6.2.4"}},
}

POETRY_LOCK = """
[[package]]
name = "requests"
version = "2.25.1"
category = "main"

[[package]]
name = "urllib3"
version = "1.26.4"
category = "main"

[[package]]
name = "internal"
version = "0.1.0"
[package.source]
type = "git"
url = "https://example.org/internal.git"
reference = "main"

[[package]]
name = "Mirror-Pkg"
version = "1.0"
[package.source]
type = "legacy"
url = "https://mirror.example.org/simple"
reference = "mirror"
"""

UV_LOCK = """
version = 1
requires-python = ">=3.8"

[[package]]
name = "myapp"
version = "0.1.0"
source = { editable = "." }

[[package]]
name = "certifi"
version = "2020.12.5"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "vendored"
version = "2.0"
source = { path = "vendor/vendored-2.0.tar.gz" }
"""


def test_pipfile_lock_both_sections_and_no_index_sources_noted(tmp_path: Path) -> None:
    write(tmp_path, {"Pipfile.lock": json.dumps(PIPFILE_LOCK)})
    locked = read_lockfiles(tmp_path)
    assert locked.packages == {
        ("django", "3.2.4"): "Pipfile.lock",
        ("sqlparse", "0.4.1"): "Pipfile.lock",
        ("pytest", "6.2.4"): "Pipfile.lock",
    }
    assert locked.files == ["Pipfile.lock"]
    assert len(locked.notes) == 1
    assert "mylib" in locked.notes[0]


def test_poetry_lock_index_packages_only(tmp_path: Path) -> None:
    write(tmp_path, {"poetry.lock": POETRY_LOCK})
    locked = read_lockfiles(tmp_path)
    assert set(locked.packages) == {
        ("requests", "2.25.1"),
        ("urllib3", "1.26.4"),
        ("mirror-pkg", "1.0"),
    }
    assert "internal" in locked.notes[0]


def test_uv_lock_skips_the_project_itself(tmp_path: Path) -> None:
    write(tmp_path, {"uv.lock": UV_LOCK})
    locked = read_lockfiles(tmp_path)
    assert set(locked.packages) == {("certifi", "2020.12.5")}
    assert len(locked.notes) == 1
    assert "vendored" in locked.notes[0]
    assert "myapp" not in locked.notes[0]


def test_an_unreadable_lockfile_is_noted_and_left_out(tmp_path: Path) -> None:
    write(tmp_path, {"Pipfile.lock": "{not json", "poetry.lock": "[[package]]\nname = 1\n"})
    locked = read_lockfiles(tmp_path)
    assert locked.packages == {}
    assert locked.files == []
    assert [n.split()[0] for n in locked.notes] == ["Pipfile.lock", "poetry.lock"]


def test_no_lockfile(tmp_path: Path) -> None:
    locked = read_lockfiles(tmp_path)
    assert (locked.packages, locked.files, locked.notes) == ({}, [], [])


def test_only_what_the_lock_does_not_name_is_resolved(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "poetry.lock": POETRY_LOCK,
            "requirements.txt": "requests==2.25.1\nurllib3\n",
            "requirements-extra.txt": "certifi\nrequests\n",
        },
    )
    read = read_requirements(tmp_path)
    locked = read_lockfiles(tmp_path)
    rest, deploy = not_locked(
        read, {"Dockerfile": ["uwsgi", "requests"], "Procfile": ["urllib3"]}, locked.names
    )
    assert rest.roots == {"requirements-extra.txt": ["certifi"]}
    assert deploy == {"Dockerfile": ["uwsgi"]}
    result = resolve_roots(rest, deploy, index=_index(), python=PY38, cutoff=CUTOFF)
    assert result.packages == {("certifi", "2020.12.5"), ("uwsgi", "2.0.19.1")}
    packages = merge((), read, frozenset({"requests"}), result.packages, locked.packages)
    found = {p.name: p.found for p in packages}
    assert found == {
        "requests": "locked",  # pinned too, but the lock is the record
        "urllib3": "locked",
        "mirror-pkg": "locked",
        "certifi": "resolved",
        "uwsgi": "resolved",
    }


def test_scans_take_locked_packages_without_an_index(tmp_path: Path) -> None:
    write(tmp_path, {"uv.lock": UV_LOCK, "requirements.txt": "certifi==2020.12.5\n"})
    syft = {
        "bomFormat": "CycloneDX",
        "components": [
            {"type": "library", "name": "certifi", "version": "2020.12.5",
             "purl": "pkg:pypi/certifi@2020.12.5"},
        ]
    }  # fmt: skip
    inventory = collect_inventory(tmp_path, None, lambda _: syft)
    assert [(p.name, p.found) for p in inventory.packages] == [("certifi", "locked")]
    assert "vendored" in inventory.notes[0]

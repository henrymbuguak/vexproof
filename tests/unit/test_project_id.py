"""The identity approvals belong to."""

from __future__ import annotations

from pathlib import Path

import pytest

from vexproof.gitcmd import run_git
from vexproof.ingest.project import github_id, project_id


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/Acme/Shop",
        "https://github.com/acme/shop.git",
        "https://github.com/acme/shop/",
        "https://user:secret@github.com/acme/shop.git",
        "git@github.com:Acme/Shop.git",
        "ssh://git@github.com/acme/shop.git",
    ],
)
def test_every_spelling_of_a_github_repository_is_one_project(url: str) -> None:
    assert github_id(url) == "pkg:github/acme/shop"


@pytest.mark.parametrize(
    "url",
    [
        "",
        ".",
        "https://gitlab.com/acme/shop",
        "https://github.com.evil.test/acme/shop",
        "https://evil.test/github.com/acme/shop",
        "https://evil.test/@github.com/acme/shop",
        "https://github.com/acme",
    ],
)
def test_nothing_else_is_taken_for_one(url: str) -> None:
    assert github_id(url) is None


def _repo(path: Path, remote: str | None) -> Path:
    path.mkdir(parents=True)
    run_git(["init", "-q"], path)
    if remote:
        run_git(["remote", "add", "origin", remote], path)
    return path


def test_a_clone_and_its_url_are_the_same_project(tmp_path: Path) -> None:
    clone = _repo(tmp_path / "work", "git@github.com:acme/shop.git")
    url = "https://github.com/acme/shop"
    assert project_id(".", clone) == project_id(url, tmp_path) == "pkg:github/acme/shop"


def test_two_folders_of_one_repository_are_two_projects(tmp_path: Path) -> None:
    clone = _repo(tmp_path / "mono", "https://github.com/acme/mono.git")
    for name in ("api", "web"):
        (clone / "services" / name).mkdir(parents=True)
    assert project_id(".", clone / "services" / "api") == "pkg:github/acme/mono#services/api"
    assert project_id(".", clone / "services" / "web") == "pkg:github/acme/mono#services/web"


@pytest.mark.parametrize("remote", [None, "https://gitlab.com/acme/shop.git"])
def test_other_folders_are_told_apart_without_giving_their_path(
    tmp_path: Path, remote: str | None
) -> None:
    one, two = _repo(tmp_path / "a" / "shop", remote), _repo(tmp_path / "b" / "shop", remote)
    first, second = project_id(".", one), project_id(".", two)
    assert first != second
    assert first.startswith("local:shop:")
    assert str(tmp_path) not in first
    assert project_id(str(one), one / "." / "") == first

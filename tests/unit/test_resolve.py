"""The resolver picks what pip would install as of a cutoff, reading dependencies as data."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import pytest
from packaging.tags import Tag
from packaging.utils import NormalizedName, canonicalize_name
from packaging.version import Version

from vexproof.ingest.metadata import Requires, Unreadable
from vexproof.ingest.resolve import IndexFile, Target, resolve

CUTOFF = datetime(2021, 5, 26, 23, 59, 59, tzinfo=UTC)
BEFORE = datetime(2020, 1, 1, tzinfo=UTC)
AFTER = datetime(2022, 1, 1, tzinfo=UTC)
PY38 = Target(Version("3.8"))
ANY = frozenset({Tag("py3", "none", "any")})


class FakeIndex:
    """{name: {version: (requirements or an Unreadable, upload time, options)}}."""

    def __init__(self) -> None:
        self.releases: dict[str, list[tuple[IndexFile, Requires | Unreadable]]] = {}
        self.read: list[str] = []

    def add(
        self,
        name: str,
        version: str,
        requires: Sequence[str] | Unreadable = (),
        *,
        uploaded: datetime = BEFORE,
        kind: str = "wheel",
        tags: frozenset[Tag] = ANY,
        requires_python: str | None = None,
        yanked: bool = False,
    ) -> None:
        file = IndexFile(
            filename=f"{name}-{version}.{'whl' if kind == 'wheel' else 'tar.gz'}",
            url=f"https://files.example/{name}-{version}",
            version=Version(version),
            kind="wheel" if kind == "wheel" else "sdist",
            tags=tags if kind == "wheel" else frozenset(),
            upload_time=uploaded,
            requires_python=requires_python,
            yanked=yanked,
        )
        found = requires if isinstance(requires, Unreadable) else Requires(tuple(requires), "test")
        self.releases.setdefault(str(canonicalize_name(name)), []).append((file, found))

    def files(self, name: NormalizedName) -> list[IndexFile]:
        return [f for f, _ in self.releases.get(name, [])]

    def requires(
        self, name: NormalizedName, file: IndexFile, python: tuple[int, int]
    ) -> Requires | Unreadable:
        self.read.append(file.filename)
        return next(r for f, r in self.releases[name] if f == file)


def installed(index: FakeIndex, *reqs: str, target: Target = PY38) -> dict[str, str]:
    result = resolve(list(reqs), index=index, target=target, cutoff=CUTOFF)
    assert result.failure is None, result.failure
    return {name: str(r.version) for name, r in result.packages.items()}


def test_dependencies_of_pins_are_installed_at_their_newest_version_before_the_cutoff() -> None:
    index = FakeIndex()
    index.add("requests", "2.25.1", ["urllib3<1.27,>=1.21.1", "idna<3,>=2.5", "certifi>=2017.4.17"])
    index.add("urllib3", "1.26.4")
    index.add("urllib3", "1.26.5", uploaded=AFTER)  # released after the commit
    index.add("urllib3", "2.0.0")  # excluded by requests' range
    index.add("idna", "2.10")
    index.add("idna", "3.1")
    index.add("certifi", "2020.12.5")
    assert installed(index, "requests==2.25.1") == {
        "requests": "2.25.1",
        "urllib3": "1.26.4",
        "idna": "2.10",
        "certifi": "2020.12.5",
    }


def test_markers_are_evaluated_for_the_projects_python_on_linux() -> None:
    index = FakeIndex()
    index.add(
        "app-dep",
        "1.0",
        [
            'backport; python_version < "3.7"',
            'linux-only; sys_platform == "linux"',
            'windows-only; sys_platform == "win32"',
        ],
    )
    for name in ("backport", "linux-only", "windows-only"):
        index.add(name, "1.0")
    assert set(installed(index, "app-dep")) == {"app-dep", "linux-only"}
    assert "backport" in installed(index, "app-dep", target=Target(Version("3.6")))


def test_extras_install_their_dependencies_and_the_plain_package_once() -> None:
    index = FakeIndex()
    index.add("celery", "5.0.5", ["kombu", 'redis>=3.2.0; extra == "redis"'])
    index.add("kombu", "5.0.2")
    index.add("redis", "3.5.3")
    assert installed(index, "celery[redis]==5.0.5") == {
        "celery": "5.0.5",
        "kombu": "5.0.2",
        "redis": "3.5.3",
    }
    assert "redis" not in installed(index, "celery==5.0.5")


def test_files_for_other_pythons_platforms_or_yanked_are_not_candidates() -> None:
    index = FakeIndex()
    index.add("lib", "1.0")
    index.add("lib", "2.0", requires_python=">=3.9")
    index.add("lib", "3.0", tags=frozenset({Tag("cp38", "cp38", "win_amd64")}))
    index.add("lib", "4.0", yanked=True)
    assert installed(index, "lib") == {"lib": "1.0"}


def test_a_yanked_release_is_installed_only_when_its_exact_version_is_named() -> None:
    index = FakeIndex()
    index.add("grpcio", "1.44.0")
    index.add("grpcio", "1.45.0", yanked=True)
    index.add("client", "1.0", ["grpcio>=1.40"])
    assert installed(index, "grpcio==1.45.0", "client")["grpcio"] == "1.45.0"
    assert installed(index, "grpcio==1.*")["grpcio"] == "1.44.0"
    assert installed(index, "client")["grpcio"] == "1.44.0"


def test_a_manylinux_wheel_for_the_projects_python_is_a_candidate() -> None:
    index = FakeIndex()
    index.add("native", "1.0", tags=frozenset({Tag("cp38", "cp38", "manylinux2014_x86_64")}))
    index.add("native", "2.0", tags=frozenset({Tag("cp39", "cp39", "manylinux2014_x86_64")}))
    assert installed(index, "native") == {"native": "1.0"}


def test_an_sdist_only_release_is_a_candidate() -> None:
    index = FakeIndex()
    index.add("cron-descriptor", "1.2.24", kind="sdist")
    assert installed(index, "cron-descriptor==1.2.24") == {"cron-descriptor": "1.2.24"}


def test_prereleases_only_when_asked_for() -> None:
    index = FakeIndex()
    index.add("lib", "1.0")
    index.add("lib", "2.0b1")
    assert installed(index, "lib") == {"lib": "1.0"}
    assert installed(index, "lib==2.0b1") == {"lib": "2.0b1"}


def test_conflicting_ranges_backtrack_as_pip_does() -> None:
    index = FakeIndex()
    index.add("a", "2.0", ["shared>=2"])
    index.add("a", "1.0", ["shared<2"])
    index.add("b", "1.0", ["shared<2"])
    index.add("shared", "1.5")
    index.add("shared", "2.5")
    assert installed(index, "a", "b") == {"a": "1.0", "b": "1.0", "shared": "1.5"}


def test_a_package_whose_dependencies_cannot_be_read_is_kept_and_reported() -> None:
    index = FakeIndex()
    index.add("app", "1.0", ["mystery"])
    index.add(
        "mystery", "0.3", Unreadable("setup.py install_requires is not a literal"), kind="sdist"
    )
    result = resolve(["app"], index=index, target=PY38, cutoff=CUTOFF)
    assert set(result.packages) == {"app", "mystery"}
    assert result.packages[canonicalize_name("mystery")].source == "unreadable"
    assert "not a literal" in result.unresolved[canonicalize_name("mystery")]


def test_requirements_nothing_satisfies_fail_the_resolution_with_the_cause() -> None:
    index = FakeIndex()
    index.add("lib", "1.0")
    result = resolve(["lib>=2"], index=index, target=PY38, cutoff=CUTOFF)
    assert result.failure is not None
    assert "lib>=2" in result.failure
    assert result.packages == {}


def test_a_project_whose_files_all_postdate_the_cutoff_is_taken_as_re_uploaded() -> None:
    index = FakeIndex()
    index.add("reuploaded", "1.0", uploaded=AFTER)
    result = resolve(["reuploaded==1.0"], index=index, target=PY38, cutoff=CUTOFF)
    assert result.fallbacks == ["reuploaded"]
    assert canonicalize_name("reuploaded") in result.packages


def test_metadata_is_read_once_per_release() -> None:
    index = FakeIndex()
    index.add("a", "1.0", ["c"])
    index.add("b", "1.0", ["c"])
    index.add("c", "1.0")
    installed(index, "a", "b")
    assert index.read.count("c-1.0.whl") == 1


@pytest.mark.parametrize(
    ("line", "kept"),
    [("not a requirement !!", False), ("pkg @ https://example/pkg.whl", False), ("pkg", True)],
)
def test_invalid_and_url_requirements_are_skipped(line: str, kept: bool) -> None:
    index = FakeIndex()
    index.add("pkg", "1.0")
    assert ("pkg" in installed(index, line)) is kept

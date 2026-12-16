"""PyPI's JSON Simple API as the resolver's index: files listed, metadata read and cached."""

from __future__ import annotations

import hashlib
import io
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from packaging.utils import canonicalize_name
from packaging.version import Version

from tests.wheels import make_wheel
from vexproof.errors import IntelError
from vexproof.ingest.metadata import Requires, Unreadable
from vexproof.ingest.resolve import IndexFile
from vexproof.intel.http import JsonHttp
from vexproof.sources.pypi_index import SIMPLE_JSON, PyPIIndex

PYPI = "https://pypi.test"
NAME = canonicalize_name("examplelib")
PY38 = (3, 8)


def page(*files: dict[str, object]) -> dict[str, object]:
    return {"meta": {"api-version": "1.1"}, "name": "examplelib", "files": list(files)}


def entry(filename: str, fields: dict[str, object] | None = None) -> dict[str, object]:
    data = b""
    return {
        "filename": filename,
        "url": f"https://files.test/{filename}",
        "hashes": {"sha256": hashlib.sha256(data).hexdigest()},
        "upload-time": "2021-05-01T10:00:00.000000Z",
        "size": len(data),
        **(fields or {}),
    }


def index(tmp_path: Path, http: JsonHttp, client: httpx.Client, **kw: int) -> PyPIIndex:
    return PyPIIndex(http, client, tmp_path / "files", base_url=PYPI, **kw)


def test_files_are_listed_with_version_kind_tags_and_upload_time(
    tmp_path: Path, http: JsonHttp
) -> None:
    wheel_fields: dict[str, object] = {"core-metadata": {"sha256": "x"}, "requires-python": ">=3.6"}
    with respx.mock as router, httpx.Client() as client:
        route = router.get(f"{PYPI}/simple/examplelib/").respond(
            json=page(
                entry("examplelib-1.0-py3-none-any.whl", wheel_fields),
                entry("examplelib-1.0.tar.gz", {"yanked": "broken"}),
                entry("examplelib-0.9.win32.exe"),  # never installed by pip
                entry("ExampleLib-0.1.tar.bz2"),  # an old format
            )
        )
        files = index(tmp_path, http, client).files(NAME)
    assert route.calls.last.request.headers["accept"] == SIMPLE_JSON
    wheel, sdist, odd = files
    assert (wheel.version, wheel.kind, wheel.has_metadata) == (Version("1.0"), "wheel", True)
    assert wheel.requires_python == ">=3.6"
    assert wheel.upload_time == datetime(2021, 5, 1, 10, 0, tzinfo=UTC)
    assert any(t.interpreter == "py3" for t in wheel.tags)
    assert (sdist.kind, sdist.yanked) == ("sdist", True)
    assert odd.version == Version("0.1")


def test_an_unknown_project_has_no_files_and_other_errors_are_raised(
    tmp_path: Path, http: JsonHttp
) -> None:
    with respx.mock as router, httpx.Client() as client:
        router.get(f"{PYPI}/simple/missing/").respond(404)
        router.get(f"{PYPI}/simple/broken/").respond(403)
        pypi = index(tmp_path, http, client)
        assert pypi.files(canonicalize_name("missing")) == []
        with pytest.raises(IntelError):
            pypi.files(canonicalize_name("broken"))


def test_a_wheels_own_metadata_file_is_read_and_cached(tmp_path: Path, http: JsonHttp) -> None:
    metadata = b"Metadata-Version: 2.1\nName: examplelib\nVersion: 1.0\nRequires-Dist: six\n"
    file = IndexFile(
        filename="examplelib-1.0-py3-none-any.whl",
        url="https://files.test/examplelib-1.0-py3-none-any.whl",
        version=Version("1.0"),
        kind="wheel",
        has_metadata=True,
    )
    with respx.mock as router, httpx.Client() as client:
        route = router.get(f"{file.url}.metadata").respond(content=metadata)
        pypi = index(tmp_path, http, client)
        first = pypi.requires(NAME, file, PY38)
        second = pypi.requires(NAME, file, PY38)
    assert first == second == Requires(("six",), "wheel METADATA")
    assert route.call_count == 1


def test_a_wheel_without_its_own_metadata_is_downloaded_and_checked(
    tmp_path: Path, http: JsonHttp
) -> None:
    data = make_wheel(tmp_path / "w.whl", "examplelib", "1.0", {"examplelib/__init__.py": ""})
    good = IndexFile(
        filename="examplelib-1.0-py3-none-any.whl",
        url="https://files.test/good.whl",
        version=Version("1.0"),
        kind="wheel",
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )
    tampered = IndexFile(
        filename="examplelib-1.0-py3-none-any.whl",
        url="https://files.test/bad.whl",
        version=Version("1.0"),
        kind="wheel",
        sha256="00" * 32,
        size=len(data),
    )
    with respx.mock as router, httpx.Client() as client:
        router.get(good.url).respond(content=data)
        router.get(tampered.url).respond(content=data)
        pypi = index(tmp_path, http, client)
        assert pypi.requires(NAME, good, PY38) == Requires((), "wheel METADATA")
        refused = pypi.requires(NAME, tampered, PY38)
    assert isinstance(refused, Unreadable)
    assert "SHA-256 mismatch" in refused.reason


def test_an_sdist_is_read_for_the_target_python_and_size_is_limited(
    tmp_path: Path, http: JsonHttp
) -> None:
    setup = (
        b"import sys\nfrom setuptools import setup\nreqs = ['a']\n"
        b"if sys.version_info < (3, 7):\n    reqs.append('dataclasses')\n"
        b"setup(install_requires=reqs)\n"
    )
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        info = tarfile.TarInfo("examplelib-1.0/setup.py")
        info.size = len(setup)
        archive.addfile(info, io.BytesIO(setup))
    data = buffer.getvalue()
    file = IndexFile(
        filename="examplelib-1.0.tar.gz",
        url="https://files.test/examplelib-1.0.tar.gz",
        version=Version("1.0"),
        kind="sdist",
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )
    with respx.mock as router, httpx.Client() as client:
        router.get(file.url).respond(content=data)
        pypi = index(tmp_path, http, client)
        assert pypi.requires(NAME, file, (3, 6)) == Requires(("a", "dataclasses"), "setup.py")
        assert pypi.requires(NAME, file, PY38) == Requires(("a",), "setup.py")
        small = index(tmp_path / "other", http, client, max_bytes=10)
        too_big = small.requires(NAME, file, PY38)
    assert isinstance(too_big, Unreadable)
    assert "download limit" in too_big.reason


def test_a_failed_download_is_unreadable_not_an_error(tmp_path: Path, http: JsonHttp) -> None:
    file = IndexFile(
        filename="examplelib-1.0.tar.gz",
        url="https://files.test/gone.tar.gz",
        version=Version("1.0"),
        kind="sdist",
    )
    with respx.mock as router, httpx.Client() as client:
        router.get(file.url).respond(404)
        found = index(tmp_path, http, client).requires(NAME, file, PY38)
    assert isinstance(found, Unreadable)
    assert "could not be fetched" in found.reason

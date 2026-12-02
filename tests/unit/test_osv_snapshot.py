"""The pinned OSV snapshot: version matching offline, and the pin's hash guarding the zip."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from vexproof.domain import Package
from vexproof.errors import IntelError
from vexproof.intel.osv_snapshot import OSVSnapshot, SnapshotPin, load_snapshot, snapshot_zip

RECORDS: list[dict[str, Any]] = [
    {  # a range, with a GIT range that must not widen it (OSV's API matches GIT ranges too)
        "id": "PYSEC-1",
        "affected": [
            {
                "package": {"name": "Cert_Ifi", "ecosystem": "PyPI"},
                "ranges": [
                    {"type": "GIT", "events": [{"introduced": "0"}, {"fixed": "abc123"}]},
                    {
                        "type": "ECOSYSTEM",
                        "events": [{"introduced": "2021.5.30"}, {"fixed": "2024.7.4"}],
                    },
                ],
            }
        ],
    },
    {  # an explicit version list only, and last_affected
        "id": "GHSA-2",
        "affected": [
            {"package": {"name": "pillow", "ecosystem": "PyPI"}, "versions": ["4.3.0"]},
            {
                "package": {"name": "pillow", "ecosystem": "PyPI"},
                "ranges": [
                    {
                        "type": "ECOSYSTEM",
                        "events": [{"introduced": "9.0"}, {"last_affected": "9.1"}],
                    }
                ],
            },
        ],
    },
    {  # same name in another ecosystem
        "id": "GHSA-3",
        "affected": [
            {
                "package": {"name": "pillow", "ecosystem": "npm"},
                "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}],
            }
        ],
    },
]


def _pkg(name: str, version: str) -> Package:
    return Package(name=name, version=version, direct=True, purl=f"pkg:pypi/{name}@{version}")


def _zip(records: list[dict[str, Any]] = RECORDS) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for record in records:
            archive.writestr(f"{record['id']}.json", json.dumps(record))
    return buffer.getvalue()


def _pin(tmp_path: Path, data: bytes, **extra: object) -> Path:
    fields = {
        "date": "2026-12-02",
        "url": "https://osv.example/all.zip",
        "sha256": hashlib.sha256(data).hexdigest(),
        "advisories": len(RECORDS),
        **extra,
    }
    path = tmp_path / "osv-snapshot.yaml"
    path.write_text("".join(f"{k}: {v}\n" for k, v in fields.items()))
    return path


def test_matches_versions_like_the_rest_of_the_pipeline() -> None:
    snapshot = OSVSnapshot({r["id"]: r for r in RECORDS})
    found = snapshot.advisory_ids(
        [
            _pkg("certifi", "2019.3.9"),  # before the ECOSYSTEM range: the GIT range is ignored
            _pkg("cert-ifi", "2022.1.1"),  # names compare canonically
            _pkg("pillow", "4.3.0"),
            _pkg("pillow", "9.1"),
            _pkg("pillow", "9.2"),
            _pkg("pillow", "not-a-version"),
            _pkg("unknown", "1.0"),
        ]
    )
    assert list(found.values()) == [(), ("PYSEC-1",), ("GHSA-2",), ("GHSA-2",), (), (), ()]
    assert snapshot.record("GHSA-3")["id"] == "GHSA-3"
    with pytest.raises(IntelError, match="not in the OSV snapshot"):
        snapshot.record("GHSA-none")


def test_pin_is_checked(tmp_path: Path) -> None:
    pin = SnapshotPin.load(_pin(tmp_path, b"x"))
    assert pin.label.startswith("OSV PyPI snapshot 2026-12-02 (sha256 ")
    assert pin.archive is None
    with pytest.raises(IntelError, match="64 hex"):
        SnapshotPin.load(_pin(tmp_path, b"x", sha256="abc"))
    with pytest.raises(IntelError, match="cannot read"):
        SnapshotPin.load(tmp_path / "missing.yaml")


def _client(routes: dict[str, bytes], seen: list[str]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        body = routes.get(str(request.url))
        return httpx.Response(200, content=body) if body is not None else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_downloads_archive_first_then_url_and_keeps_it(tmp_path: Path) -> None:
    data = _zip()
    pin = SnapshotPin.load(_pin(tmp_path, data, archive="https://archive.example/osv.zip"))
    seen: list[str] = []
    client = _client({"https://osv.example/all.zip": data}, seen)
    path = snapshot_zip(pin, tmp_path / "cache", client)
    assert seen == ["https://archive.example/osv.zip", "https://osv.example/all.zip"]
    assert path == tmp_path / "cache" / "osv" / f"{pin.sha256}.zip"
    assert snapshot_zip(pin, tmp_path / "cache", _client({}, seen)) == path  # cached, no fetch
    assert len(seen) == 2
    path.write_bytes(b"damaged")
    assert snapshot_zip(pin, tmp_path / "cache", client).read_bytes() == data


def test_a_changed_download_is_refused(tmp_path: Path) -> None:
    pin = SnapshotPin.load(_pin(tmp_path, _zip()))
    client = _client({"https://osv.example/all.zip": _zip(RECORDS[:1])}, [])
    with pytest.raises(IntelError, match="the file has changed"):
        snapshot_zip(pin, tmp_path / "cache", client)
    assert not list((tmp_path / "cache" / "osv").iterdir())  # no partial file left


def test_record_count_must_match_the_pin(tmp_path: Path) -> None:
    data = _zip()
    pin_file = _pin(tmp_path, data, advisories=99)
    cache = tmp_path / "cache" / "osv"
    cache.mkdir(parents=True)
    (cache / f"{hashlib.sha256(data).hexdigest()}.zip").write_bytes(data)
    with pytest.raises(IntelError, match="has 3 records, the pin says 99"):
        load_snapshot(pin_file, tmp_path / "cache")

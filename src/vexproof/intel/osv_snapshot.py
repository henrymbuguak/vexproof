"""A fixed OSV snapshot: OSV's PyPI export, pinned by its SHA-256 and read offline.

The live OSV API changes every day, so a scan made next month can see advisories a scan made
today did not, and a benchmark figure could not be reproduced. A snapshot is one download of
OSV's PyPI export (`all.zip`, one JSON record per advisory), named by a small pin file:

    date: 2026-12-02
    url: https://osv-vulnerabilities.storage.googleapis.com/PyPI/all.zip  # where it came from
    archive: null      # a permanent copy, when one is published; downloaded from here first
    sha256: <of the zip>
    advisories: <number of records in it>

The zip is kept as `<cache>/osv/<sha256>.zip` and checked against the pin every time it is
opened. `OSVSnapshot` answers the same two questions as the API client (which advisories affect a
package version, and the record of one advisory), matching versions with the same code that
decides disputes (`fixed.is_affected`), so the rest of the pipeline does not change.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import yaml
from packaging.utils import canonicalize_name

from vexproof.domain import Package
from vexproof.errors import IntelError
from vexproof.intel.fixed import is_affected

_CHUNK = 1 << 20


@dataclass(frozen=True, slots=True)
class SnapshotPin:
    date: str
    url: str
    sha256: str
    advisories: int
    archive: str | None = None

    @classmethod
    def load(cls, path: Path) -> SnapshotPin:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            pin = cls(
                date=str(data["date"]),
                url=str(data["url"]),
                sha256=str(data["sha256"]).lower(),
                advisories=int(data["advisories"]),
                archive=str(data["archive"]) if data.get("archive") else None,
            )
        except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
            raise IntelError(f"cannot read the OSV snapshot pin {path}: {exc}") from exc
        if len(pin.sha256) != 64:  # noqa: PLR2004 - hex SHA-256
            raise IntelError(f"{path}: sha256 must be 64 hex characters")
        return pin

    @property
    def label(self) -> str:
        return f"OSV PyPI snapshot {self.date} (sha256 {self.sha256[:12]})"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_zip(pin: SnapshotPin, cache_dir: Path, client: httpx.Client | None = None) -> Path:
    """The pinned zip in the cache, downloaded (archive first, then url) if it is not there."""
    folder = cache_dir / "osv"
    path = folder / f"{pin.sha256}.zip"
    if path.is_file():
        if _sha256(path) == pin.sha256:
            return path
        path.unlink()  # damaged; fetch it again
    folder.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".part")
    seen: list[str] = []
    http = client or httpx.Client(timeout=120, follow_redirects=True)
    try:
        for url in (pin.archive, pin.url):
            if not url:
                continue
            try:
                with http.stream("GET", url) as response:
                    response.raise_for_status()
                    with partial.open("wb") as out:
                        for chunk in response.iter_bytes(_CHUNK):
                            out.write(chunk)
            except httpx.HTTPError as exc:
                seen.append(f"{url}: {exc}")
                continue
            got = _sha256(partial)
            if got == pin.sha256:
                partial.replace(path)
                return path
            seen.append(f"{url}: sha256 {got[:12]}, not {pin.sha256[:12]} (the file has changed)")
    finally:
        if client is None:
            http.close()
        partial.unlink(missing_ok=True)
    raise IntelError(
        f"the pinned OSV snapshot of {pin.date} is not in {folder} and could not be fetched: "
        + "; ".join(seen or ["no url"])
        + f". Put the original zip at {path}."
    )


class OSVSnapshot:
    """The OSV client's two lookups, answered from one export instead of the live API."""

    def __init__(self, records: Mapping[str, Mapping[str, Any]]) -> None:
        self._records = dict(records)
        self._by_name: dict[str, list[str]] = defaultdict(list)
        for advisory_id, record in sorted(self._records.items()):
            names = {
                canonicalize_name(str((a.get("package") or {}).get("name", "")))
                for a in record.get("affected") or []
                if (a.get("package") or {}).get("ecosystem") == "PyPI"
            }
            for name in names:
                self._by_name[name].append(advisory_id)

    @classmethod
    def open(cls, path: Path, pin: SnapshotPin | None = None) -> OSVSnapshot:
        try:
            with zipfile.ZipFile(path) as archive:
                records = {}
                for name in archive.namelist():
                    if name.endswith(".json"):
                        record = json.loads(archive.read(name))
                        records[str(record["id"])] = record
        except (OSError, zipfile.BadZipFile, ValueError, KeyError) as exc:
            raise IntelError(f"cannot read the OSV snapshot {path}: {exc}") from exc
        if pin is not None and len(records) != pin.advisories:
            raise IntelError(
                f"the OSV snapshot {path} has {len(records)} records, the pin says {pin.advisories}"
            )
        return cls(records)

    def advisory_ids(self, packages: Sequence[Package]) -> dict[Package, tuple[str, ...]]:
        """Map each package to the ids of the snapshot's records that affect its version."""
        return {
            package: tuple(
                advisory_id
                for advisory_id in self._by_name.get(canonicalize_name(package.name), ())
                if is_affected(self._records[advisory_id], package.name, package.version)
            )
            for package in packages
        }

    def record(self, advisory_id: str) -> Mapping[str, Any]:
        try:
            return self._records[advisory_id]
        except KeyError:
            raise IntelError(f"{advisory_id} is not in the OSV snapshot") from None


def load_snapshot(pin_file: Path, cache_dir: Path) -> tuple[SnapshotPin, OSVSnapshot]:
    pin = SnapshotPin.load(pin_file)
    return pin, OSVSnapshot.open(snapshot_zip(pin, cache_dir), pin)

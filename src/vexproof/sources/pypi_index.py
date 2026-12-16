"""PyPI as the resolver's package index: release files from the JSON Simple API (PEP 691), and
each release's dependencies read from its files (`ingest.metadata`) without building anything.

What a file says is cached for good: a wheel's METADATA, PyPI's copy of it (PEP 658), or an
sdist, each kept under its SHA-256 and checked against it. Project pages are cached like other
HTTP responses; `page_ttl_s=None` (for a cutoff in the past) accepts any age, since a page read
after the cutoff lists every file the cutoff can see.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import stamina
from packaging.utils import (
    InvalidSdistFilename,
    InvalidWheelFilename,
    NormalizedName,
    canonicalize_name,
    parse_sdist_filename,
    parse_wheel_filename,
)
from packaging.version import InvalidVersion, Version

from vexproof.errors import VexproofError
from vexproof.ingest.metadata import (
    Requires,
    Unreadable,
    from_core_metadata,
    from_sdist,
    from_wheel,
)
from vexproof.ingest.resolve import IndexFile
from vexproof.intel.http import HOUR, JsonHttp

SIMPLE_JSON = "application/vnd.pypi.simple.v1+json"
_SDIST_SUFFIXES = (".tar.gz", ".zip", ".tar.bz2", ".tgz", ".tar")


class PyPIIndex:
    def __init__(
        self,
        http: JsonHttp,
        client: httpx.Client,
        files_dir: Path,
        *,
        base_url: str = "https://pypi.org",
        max_bytes: int = 50_000_000,
        page_ttl_s: float | None = HOUR,
    ) -> None:
        self._http = http
        self._client = client
        self._dir = files_dir
        self._base = base_url.rstrip("/")
        self._max = max_bytes
        self._ttl = page_ttl_s

    def files(self, name: NormalizedName) -> list[IndexFile]:
        url = f"{self._base}/simple/{name}/"
        try:
            page = self._http.request("GET", url, ttl_s=self._ttl, headers={"Accept": SIMPLE_JSON})
        except VexproofError as exc:
            cause = exc.__cause__
            if isinstance(cause, httpx.HTTPStatusError) and cause.response.status_code == 404:  # noqa: PLR2004
                return []  # no such project: the resolver reports what required it
            raise
        listed = page.get("files") if isinstance(page, dict) else None
        found = [_file(name, f) for f in listed or [] if isinstance(f, dict)]
        return [f for f in found if f is not None]

    def requires(
        self, name: NormalizedName, file: IndexFile, python: tuple[int, int]
    ) -> Requires | Unreadable:
        try:
            if file.kind == "wheel" and file.has_metadata:
                data = self._fetch(file.url + ".metadata", None, f"{file.filename}.metadata")
                return from_core_metadata(data.decode("utf-8", errors="replace"))
            if file.size is not None and file.size > self._max:
                return Unreadable(f"{file.filename} is larger than the download limit")
            data = self._fetch(file.url, file.sha256, file.filename)
        except (VexproofError, httpx.HTTPError, OSError) as exc:
            return Unreadable(f"{file.filename} could not be fetched: {exc}")
        if file.kind == "wheel":
            return from_wheel(data)
        return from_sdist(data, file.filename, python)

    def _fetch(self, url: str, sha256: str | None, label: str) -> bytes:
        """The file at `url`, from the cache when it holds it; checked against `sha256`."""
        key = sha256 or hashlib.sha256(url.encode()).hexdigest()
        cached = self._dir / key[:2] / key
        if cached.is_file():
            return cached.read_bytes()
        data = self._download(url, label)
        if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
            raise VexproofError(f"SHA-256 mismatch for {label}")
        cached.parent.mkdir(parents=True, exist_ok=True)
        partial = cached.with_name(f"{key}.{os.getpid()}.part")
        partial.write_bytes(data)
        partial.replace(cached)
        return data

    @stamina.retry(on=httpx.TransportError, attempts=3, timeout=120.0)
    def _download(self, url: str, label: str) -> bytes:
        chunks: list[bytes] = []
        received = 0
        with self._client.stream("GET", url) as response:
            if response.status_code != httpx.codes.OK:
                raise VexproofError(f"download of {label} failed: {response.status_code}")
            for chunk in response.iter_bytes():
                received += len(chunk)
                if received > self._max:
                    raise VexproofError(f"{label} exceeded the download size limit")
                chunks.append(chunk)
        return b"".join(chunks)


def _file(name: NormalizedName, entry: dict[str, Any]) -> IndexFile | None:
    filename = str(entry.get("filename") or "")
    url = str(entry.get("url") or "")
    if not filename or not url:
        return None
    parsed = _parse(name, filename)
    if parsed is None:
        return None
    version, kind, tags = parsed
    hashes = entry.get("hashes") or {}
    metadata = entry.get("core-metadata", entry.get("data-dist-info-metadata", False))
    uploaded = entry.get("upload-time")
    size = entry.get("size")
    return IndexFile(
        filename=filename,
        url=url,
        version=version,
        kind=kind,
        tags=tags,
        upload_time=datetime.fromisoformat(uploaded) if isinstance(uploaded, str) else None,
        requires_python=entry.get("requires-python") or None,
        yanked=bool(entry.get("yanked")),
        sha256=str(hashes["sha256"]).lower()
        if isinstance(hashes, dict) and "sha256" in hashes
        else None,
        has_metadata=bool(metadata),
        size=int(size) if isinstance(size, int) else None,
    )


def _parse(name: NormalizedName, filename: str) -> tuple[Version, Any, frozenset[Any]] | None:  # noqa: PLR0911
    """(version, kind, tags) from a file name; None for a file pip would not install."""
    if filename.endswith(".whl"):
        try:
            _, version, _, tags = parse_wheel_filename(filename)
        except (InvalidWheelFilename, InvalidVersion):
            return None
        return version, "wheel", tags
    lower = filename.lower()
    suffix = next((s for s in _SDIST_SUFFIXES if lower.endswith(s)), None)
    if suffix is None:
        return None  # eggs, installers, other archives
    try:
        if suffix in {".tar.gz", ".zip"}:
            _, version = parse_sdist_filename(filename)
            return version, "sdist", frozenset()
    except (InvalidSdistFilename, InvalidVersion):
        pass
    # An old or oddly named sdist: the name is the longest prefix that normalizes to it.
    stem = filename[: -len(suffix)]
    for i in range(len(stem) - 1, 0, -1):
        if stem[i] == "-" and canonicalize_name(stem[:i]) == name:
            try:
                return Version(stem[i + 1 :]), "sdist", frozenset()
            except InvalidVersion:
                return None
    return None

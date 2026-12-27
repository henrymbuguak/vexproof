"""Asking again for a scan that has not finished does not start a second one."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from vexproof.domain import ServiceProfile
from vexproof.jobs import Job, JobStore

SHOP = "https://github.com/acme/shop"


def test_the_same_request_joins_the_scan_until_it_finishes(tmp_path: Path) -> None:
    release = threading.Event()
    ran: list[str] = []
    profile = ServiceProfile(
        service="shop", internet_facing=True, handles_personal_data=False, criticality="high"
    )

    def runner(job: Job, progress: Callable[[str], None]) -> dict[str, Any]:
        ran.append(job.id)
        release.wait(10)
        return {}

    store = JobStore(tmp_path, runner, limit=10)

    def ask(*_: object) -> str:
        job = store.submit(SHOP, "abc1234", None, use_model=False)
        assert job is not None
        return job.id

    with ThreadPoolExecutor(8) as pool:  # retries that arrive together
        ids = set(pool.map(ask, range(16)))
    assert len(ids) == 1
    others = [
        store.submit("https://github.com/acme/other", "abc1234", None, use_model=False),
        store.submit(SHOP, "def5678", None, use_model=False),
        store.submit(SHOP, "abc1234", None, use_model=True),
        store.submit(SHOP, "abc1234", profile, use_model=False),
    ]
    assert len({job.id for job in others if job} | ids) == 5
    release.set()
    done = threading.Event()
    store.background(done.set)  # runs after every scan above
    assert done.wait(10)
    assert len(ran) == 5
    assert ask() not in ids  # a finished scan is not handed back: the advisories may have changed
    store.shutdown()

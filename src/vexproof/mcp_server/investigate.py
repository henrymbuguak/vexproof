"""Investigations of single alerts: queued behind the scans, one result file each.

They share the scans' worker, so one model run spends at a time. A result is written beside the
scan's findings.json, which is never opened for writing here.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from vexproof.config import Settings
from vexproof.domain import Finding
from vexproof.errors import VexproofError
from vexproof.jobs import JobStore, State
from vexproof.mcp_server.spend import SpendLimit
from vexproof.service import Investigation, open_case, run_investigation

log = structlog.get_logger(__name__)
Work = Callable[[Mapping[str, Any], Finding], Investigation]
MAX_WAITING = 3


@dataclass
class Progress:
    state: State = "queued"
    error: str | None = None
    result: dict[str, Any] | None = None


def default_work(settings: Settings, spend: SpendLimit) -> Work:
    def work(document: Mapping[str, Any], finding: Finding) -> Investigation:
        case = open_case(settings, document, finding, settings.cache_dir / "repos")
        with spend.hold() as held:  # only now: a case that cannot be opened spends nothing
            capped = settings.model_copy(
                update={"model_max_tokens": min(held.tokens, settings.model_max_tokens)}
            )
            done = run_investigation(capped, case)
            held.settle(done.usage)
        return done

    return work


class Investigations:
    def __init__(self, store: JobStore, work: Work) -> None:
        self._store = store
        self._work = work
        self._lock = threading.Lock()
        self._runs: dict[tuple[str, str], Progress] = {}

    def _path(self, scan_id: str, alert_id: str) -> Path:
        name = hashlib.sha256(alert_id.encode()).hexdigest()[:16]
        return self._store.path(scan_id).parent / "investigations" / f"{name}.json"

    def find(self, scan_id: str, alert_id: str) -> Progress | None:
        """This process's run, or the result an earlier one saved."""
        with self._lock:
            return self._find(scan_id, alert_id)

    def _find(self, scan_id: str, alert_id: str) -> Progress | None:
        run = self._runs.get((scan_id, alert_id))
        if run is not None:
            return run
        try:
            saved = json.loads(self._path(scan_id, alert_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return Progress("done", result=saved)

    def start(self, scan_id: str, document: Mapping[str, Any], finding: Finding) -> Progress:
        """Queue one, unless it is already waiting or running."""
        with self._lock:
            found = self._find(scan_id, finding.id)
            if found is not None and found.state in {"queued", "running"}:
                return found
            waiting = sum(r.state in {"queued", "running"} for r in self._runs.values())
            if waiting >= MAX_WAITING:
                raise VexproofError(
                    "three investigations are already waiting; try again when one finishes"
                )
            run = self._runs[scan_id, finding.id] = Progress()
        self._store.background(lambda: self._run(run, scan_id, document, finding))
        return run

    def _run(
        self, run: Progress, scan_id: str, document: Mapping[str, Any], finding: Finding
    ) -> None:
        run.state = "running"
        try:
            done = self._work(document, finding)
            result = {
                "alert_id": finding.id,
                "finding": done.finding.model_dump(mode="json"),
                "traces": [t.to_json() for t in done.traces],
                "usage": done.usage,
            }
            path = self._path(scan_id, finding.id)
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix(".partial")
            partial.write_text(json.dumps(result), encoding="utf-8")
            partial.replace(path)
            run.result = result
            run.state = "done"
        except Exception as exc:
            log.warning("investigation_failed", scan=scan_id, alert=finding.id, error=str(exc))
            run.error = str(exc) or type(exc).__name__
            run.state = "failed"

"""Scans started from the web app or an MCP client: queued, run one at a
time, results kept on disk."""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import structlog
from pydantic import ValidationError

from vexproof.domain import ServiceProfile

JOB_ID = re.compile(r"[0-9a-f]{12}")
log = structlog.get_logger(__name__)

State = Literal["queued", "running", "done", "failed"]
# What the person sees for each stage, in order. A stage with nothing to do is skipped.
STAGE_LABELS = {
    "checkout": "Fetch the repository at that commit",
    "ingest": "List the dependencies",
    "intel": "Look up advisories, KEV and EPSS",
    "analyze": "Read the fixes and the installed code",
    "select": "The model picks the vulnerable functions",
    "prove": "Clear or prove each alert",
}
# Runs a scan: (job, progress callback) -> findings.json document
Runner = Callable[["Job", Callable[[str], None]], dict[str, Any]]


@dataclass
class Job:
    id: str
    target: str
    commit: str
    profile: ServiceProfile | None = None
    use_model: bool | None = None  # None: when one is configured
    state: State = "queued"
    stage: str | None = None
    started: dict[str, float] = field(default_factory=dict)
    finished_at: float | None = None
    error: str | None = None

    def stage_rows(self) -> list[dict[str, str]]:
        """Each stage with its state ("done", "running", "waiting" or "skipped")."""
        order = list(STAGE_LABELS)
        current = order.index(self.stage) if self.stage in order else -1
        rows = []
        for i, (key, label) in enumerate(STAGE_LABELS.items()):
            if self.state == "done" or i < current:
                status = "done" if key in self.started else "skipped"
            elif i == current:
                status = "failed" if self.state == "failed" else "running"
            else:
                status = "waiting"
            rows.append({"key": key, "label": label, "status": status})
        return rows

    def status(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "state": self.state,
            "stage": self.stage,
            "stages": self.stage_rows(),
            "error": self.error,
        }


class JobStore:
    """At most `limit` scans waiting; one runs at a time, so a laptop stays usable."""

    def __init__(self, root: Path, runner: Runner, limit: int = 3) -> None:
        self._root = root
        self._runner = runner
        self._limit = limit
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vexproof-scan")

    def path(self, job_id: str) -> Path:
        return self._root / job_id / "findings.json"

    def document(self, job_id: str) -> dict[str, Any]:
        """A finished scan's findings.json document."""
        found: dict[str, Any] = json.loads(self.path(job_id).read_text(encoding="utf-8"))
        return found

    def get(self, job_id: str) -> Job | None:
        """A scan started by this process, or one that finished before it started."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                job = self._finished_earlier(job_id)
                if job is not None:
                    self._jobs[job_id] = job
            return job

    def _finished_earlier(self, job_id: str) -> Job | None:
        if not JOB_ID.fullmatch(job_id):  # it names a folder, and it comes from the address bar
            return None
        try:
            document = self.document(job_id)
        except (OSError, ValueError):
            return None
        profile = None
        try:
            saved = self._profile_path(job_id).read_text(encoding="utf-8")
            profile = ServiceProfile.model_validate_json(saved)
        except (OSError, ValidationError):  # none was given, or the scan is older than this file
            pass
        return Job(
            id=job_id,
            target=str(document.get("source") or ""),
            commit=str(document.get("commit") or ""),
            profile=profile,
            state="done",
        )

    def _profile_path(self, job_id: str) -> Path:
        return self._root / job_id / "profile.json"

    def pending(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.state in {"queued", "running"})

    def unfinished(
        self, target: str, commit: str, profile: ServiceProfile | None, use_model: bool | None
    ) -> Job | None:
        """The queued or running scan that was asked for in exactly these words, if any."""
        with self._lock:
            return self._unfinished(target, commit, profile, use_model)

    def _unfinished(
        self, target: str, commit: str, profile: ServiceProfile | None, use_model: bool | None
    ) -> Job | None:
        asked = (target, commit, profile, use_model)
        for job in self._jobs.values():
            same = (job.target, job.commit, job.profile, job.use_model) == asked
            if same and job.state in {"queued", "running"}:
                return job
        return None

    def submit(
        self,
        target: str,
        commit: str,
        profile: ServiceProfile | None,
        *,
        use_model: bool | None = None,
    ) -> Job | None:
        """Queue a scan; None when the queue is full. Asking again for a scan that has not
        finished returns that scan, so a retry after a timeout does not start a second one."""
        with self._lock:
            if same := self._unfinished(target, commit, profile, use_model):
                return same
            busy = sum(1 for j in self._jobs.values() if j.state in {"queued", "running"})
            if busy >= self._limit:
                return None
            job = Job(
                id=secrets.token_hex(6),
                target=target,
                commit=commit,
                profile=profile,
                use_model=use_model,
            )
            self._jobs[job.id] = job
        self._pool.submit(self._run, job)
        return job

    def background(self, task: Callable[[], None]) -> None:
        """Run a task on the scans' worker, after what is already queued."""
        self._pool.submit(task)

    def _run(self, job: Job) -> None:
        def progress(stage: str) -> None:
            job.stage = stage
            job.started[stage] = time.time()

        job.state = "running"
        try:
            document = self._runner(job, progress)
            out = self.path(job.id)
            out.parent.mkdir(parents=True, exist_ok=True)
            if job.profile is not None:
                self._profile_path(job.id).write_text(
                    job.profile.model_dump_json(), encoding="utf-8"
                )
            # in one step, so a scan cut off here is never read as a finished one
            partial = out.with_suffix(".partial")
            partial.write_text(json.dumps(document), encoding="utf-8")
            partial.replace(out)
            job.state = "done"
        except Exception as exc:
            log.warning("scan_failed", job=job.id, error=str(exc))
            job.error = str(exc) or type(exc).__name__
            job.state = "failed"
        finally:
            job.finished_at = time.time()

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

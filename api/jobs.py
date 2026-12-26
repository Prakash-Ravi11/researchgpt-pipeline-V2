"""Persistent job queue backed by SQLite, with one in-process worker thread.

Jobs survive restarts. QUEUED jobs are kept and resumed. A job that was
RUNNING when the process stopped is marked FAILED with
``interrupted_by_restart`` instead of being re-run automatically, because
model runs are expensive and an interrupted run must stay visible.

One API process should own a job database at a time. Opening the store marks
every RUNNING job as interrupted, so a second process sharing the same file
would fail the first process's running job.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from shared.schemas import ExtractedPaper, Job

# Columns added after the first release; older databases gain them on open.
_ADDED_COLUMNS = {"stage": "TEXT", "stage_at": "TEXT", "remote_request": "TEXT", "remote_response": "TEXT"}
_JOB_COLUMNS = "job_id, project_id, status, created_at, started_at, stage, stage_at, error"
_current = threading.local()


def current_job_id() -> str | None:
    """The job the calling worker thread is running, if any."""
    return getattr(_current, "job_id", None)

ACTIVE = ("QUEUED", "RUNNING")
INTERRUPTED = "interrupted_by_restart"
CANCELLED = "cancelled_by_user"
# Prepared locally; its model call waits for the Kaggle notebook's answer.
WAITING = "WAITING_KAGGLE"


class WaitingForRemote(Exception):
    """Raised by a job's run function: park the job until its model answer
    is imported. ``request_json`` is the model request to send."""

    def __init__(self, request_json: str):
        super().__init__("waiting for a remote model answer")
        self.request_json = request_json


class ProjectBusy(RuntimeError):
    """A project cannot be deleted while one of its jobs is running."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id       TEXT PRIMARY KEY,
    project_id   TEXT NOT NULL,
    status       TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT,
    request_json TEXT NOT NULL,
    document     BLOB,
    result_json  TEXT,
    error        TEXT,
    stage        TEXT,
    stage_at     TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status_created ON jobs (status, created_at);
CREATE INDEX IF NOT EXISTS jobs_project_created ON jobs (project_id, created_at);
CREATE TABLE IF NOT EXISTS project_searches (
    project_id  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    query       TEXT NOT NULL,
    params_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS searches_project_created ON project_searches (project_id, created_at);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class QueueFull(Exception):
    """Raised when the number of QUEUED and RUNNING jobs reaches the limit."""


class JobStore:
    """SQLite job table. Opens a short-lived connection per operation, so it is
    safe to use from the request threads and the worker thread together."""

    def __init__(self, path: str | Path, *, max_active: int = 100):
        self.path = Path(path)
        self.max_active = max_active
        self._ready = False
        self._init_lock = threading.Lock()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self._ensure_ready()
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _ensure_ready(self) -> None:
        if self._ready:
            return
        with self._init_lock:
            if self._ready:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(SCHEMA)
                existing = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
                for column, kind in _ADDED_COLUMNS.items():
                    if column not in existing:
                        conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} {kind}")
                # Recovery: work that was running in a previous process cannot
                # be resumed mid-run. Record it as an explicit failure.
                conn.execute(
                    "UPDATE jobs SET status='FAILED', error=?, finished_at=?, document=NULL "
                    "WHERE status='RUNNING'", (INTERRUPTED, _now()))
            finally:
                conn.close()
            self._ready = True

    def enqueue(self, job: Job, request_json: str, document: bytes | None) -> Job:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                active = conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status IN (?, ?)", ACTIVE).fetchone()[0]
                if active >= self.max_active:
                    raise QueueFull()
                conn.execute(
                    "INSERT INTO jobs (job_id, project_id, status, created_at, request_json, document) "
                    "VALUES (?, ?, 'QUEUED', ?, ?, ?)",
                    (job.job_id, job.project_id, job.created_at.isoformat(), request_json, document))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return job

    def record_finished(self, job: Job, request_json: str, status: str, result: ExtractedPaper) -> Job:
        """Insert a job that is already finished (a re-verification of an
        earlier result). It does not count against the active-job limit."""
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO jobs (job_id, project_id, status, created_at, started_at, finished_at, request_json, "
                "result_json, stage, stage_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'verification', ?)",
                (job.job_id, job.project_id, status, job.created_at.isoformat(), now, now, request_json,
                 result.model_dump_json(), now))
        return job

    def claim_next(self) -> tuple[str, str, bytes | None] | None:
        """Atomically move the oldest QUEUED job to RUNNING and return its input."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT job_id, request_json, document FROM jobs WHERE status='QUEUED' "
                    "ORDER BY created_at, rowid LIMIT 1").fetchone()
                if row is not None:
                    now = _now()
                    conn.execute("UPDATE jobs SET status='RUNNING', started_at=?, stage='starting', stage_at=? "
                                 "WHERE job_id=?", (now, now, row["job_id"]))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return None if row is None else (row["job_id"], row["request_json"], row["document"])

    def finish(self, job_id: str, status: str, *, result: ExtractedPaper | None = None,
               error: str | None = None) -> None:
        # The uploaded document is only needed to run the job; drop it once done.
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status=?, result_json=?, error=?, finished_at=?, document=NULL "
                "WHERE job_id=?",
                (status, result.model_dump_json() if result is not None else None, error, _now(), job_id))

    def cancel_queued(self, project_id: str) -> int:
        """Fail a project's not-yet-started jobs, so the worker skips them.

        Jobs waiting for Kaggle count as not started. A RUNNING job is left
        alone: its model call cannot be stopped cleanly. A job claimed at the
        same moment is RUNNING by then and unaffected."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE jobs SET status='FAILED', error=?, finished_at=?, document=NULL "
                "WHERE project_id=? AND status IN ('QUEUED', ?)", (CANCELLED, _now(), project_id, WAITING))
            return cursor.rowcount

    def wait_for_remote(self, job_id: str, request_json: str) -> None:
        """Park a running job until its model answer is imported. The uploaded
        document (if any) is kept, because the job runs again on import."""
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET status=?, remote_request=?, remote_response=NULL, stage='waiting_for_kaggle', "
                         "stage_at=? WHERE job_id=? AND status='RUNNING'", (WAITING, request_json, _now(), job_id))

    def waiting_requests(self, project_id: str) -> list[dict]:
        """A project's jobs waiting for Kaggle, oldest first, with their model requests."""
        with self._connect() as conn:
            rows = conn.execute("SELECT job_id, remote_request FROM jobs WHERE project_id=? AND status=? "
                                "ORDER BY created_at, rowid", (project_id, WAITING)).fetchall()
        return [dict(row) for row in rows]

    def resume_with_remote(self, job_id: str, project_id: str, response_json: str) -> bool:
        """Queue a waiting job again with its imported model answer. False if
        the job is not a waiting job of this project (nothing is changed)."""
        with self._connect() as conn:
            cursor = conn.execute("UPDATE jobs SET status='QUEUED', remote_response=?, stage=NULL, stage_at=NULL "
                                  "WHERE job_id=? AND project_id=? AND status=?",
                                  (response_json, job_id, project_id, WAITING))
            return cursor.rowcount == 1

    def remote_response(self, job_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT remote_response FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return None if row is None else row["remote_response"]

    def set_stage(self, job_id: str, stage: str) -> None:
        """Record the pipeline step a running job has reached."""
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET stage=?, stage_at=? WHERE job_id=? AND status='RUNNING'",
                         (stage, _now(), job_id))

    def get(self, job_id: str) -> Job | None:
        with self._connect() as conn:
            row = conn.execute(
                f"SELECT {_JOB_COLUMNS}, result_json FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return None if row is None else self._job(row)

    def list(self, *, project_id: str | None = None, status: str | None = None,
             limit: int = 50) -> list[Job]:
        """Newest first, without result bodies; fetch one job for its result."""
        clauses, params = [], []
        if project_id is not None:
            clauses.append("project_id=?")
            params.append(project_id)
        if status is not None:
            clauses.append("status=?")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {_JOB_COLUMNS}, NULL AS result_json FROM jobs "
                f"{where} ORDER BY created_at DESC, rowid DESC LIMIT ?", (*params, limit)).fetchall()
        return [self._job(row) for row in rows]

    def projects(self, limit: int = 200) -> list[dict]:
        """One summary per project, most recently active first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT project_id, COUNT(*) AS jobs, "
                "COUNT(DISTINCT json_extract(request_json, '$.paper.paper_id')) AS papers, "
                "SUM(status='QUEUED') AS queued, SUM(status='RUNNING') AS running, "
                "SUM(status='COMPLETE') AS complete, SUM(status='PARTIAL') AS partial, "
                "SUM(status='FAILED') AS failed, SUM(status='WAITING_KAGGLE') AS waiting, MAX(created_at) AS last_created_at "
                "FROM jobs GROUP BY project_id ORDER BY last_created_at DESC, project_id LIMIT ?",
                (limit,)).fetchall()
        return [dict(row) for row in rows]

    def project_records(self, project_id: str, limit: int = 200) -> list[dict]:
        """Request and result for each of a project's jobs, oldest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT job_id, status, created_at, started_at, stage, stage_at, request_json, result_json, "
                "error FROM jobs WHERE project_id=? ORDER BY created_at, rowid LIMIT ?", (project_id, limit)).fetchall()
        return [dict(row) for row in rows]

    def delete_project(self, project_id: str) -> dict | None:
        """Delete every job and saved search of a project, in one transaction.

        Returns the counts, None if the project has no jobs, and raises
        ProjectBusy while one of its jobs is RUNNING (its model call cannot be
        stopped cleanly). QUEUED jobs are deleted, so the worker never runs them."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                counts = conn.execute("SELECT COUNT(*), SUM(status='RUNNING') FROM jobs WHERE project_id=?",
                                      (project_id,)).fetchone()
                if not counts[0]:
                    conn.execute("ROLLBACK")
                    return None
                if counts[1]:
                    conn.execute("ROLLBACK")
                    raise ProjectBusy(project_id)
                jobs = conn.execute("DELETE FROM jobs WHERE project_id=?", (project_id,)).rowcount
                searches = conn.execute("DELETE FROM project_searches WHERE project_id=?", (project_id,)).rowcount
                conn.execute("COMMIT")
            except ProjectBusy:
                raise
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"jobs": jobs, "searches": searches}

    def record_search(self, project_id: str, query: str, params: dict) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO project_searches (project_id, created_at, query, params_json) "
                         "VALUES (?, ?, ?, ?)", (project_id, _now(), query, json.dumps(params, sort_keys=True)))

    def latest_search(self, project_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT query, params_json, created_at FROM project_searches "
                               "WHERE project_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                               (project_id,)).fetchone()
        return None if row is None else {"query": row["query"], "params": json.loads(row["params_json"]),
                                         "created_at": row["created_at"]}

    def has_queued(self) -> bool:
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM jobs WHERE status='QUEUED' LIMIT 1").fetchone() is not None

    @staticmethod
    def _job(row: sqlite3.Row) -> Job:
        result = ExtractedPaper.model_validate_json(row["result_json"]) if row["result_json"] else None
        when = lambda value: datetime.fromisoformat(value) if value else None
        return Job(job_id=row["job_id"], project_id=row["project_id"], status=row["status"],
                   created_at=datetime.fromisoformat(row["created_at"]), result=result, error=row["error"],
                   started_at=when(row["started_at"]), stage=row["stage"], stage_at=when(row["stage_at"]))


class JobWorker:
    """Single background thread that runs queued jobs one at a time.

    ``run`` receives the stored request JSON and document bytes and returns
    ``(status, result, error)``. Exceptions it raises become FAILED jobs."""

    def __init__(self, store: JobStore,
                 run: Callable[[str, bytes | None], tuple[str, ExtractedPaper | None, str | None]],
                 *, idle_wait: float = 1.0):
        self.store = store
        self.run = run
        self.idle_wait = idle_wait
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="rgpt-job-worker", daemon=True)
            self._thread.start()

    def notify(self) -> None:
        self.start()
        self._wake.set()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            claimed = self.store.claim_next()
            if claimed is None:
                self._wake.wait(self.idle_wait)
                self._wake.clear()
                continue
            job_id, request_json, document = claimed
            _current.job_id = job_id
            try:
                status, result, error = self.run(request_json, document)
            except WaitingForRemote as waiting:
                self.store.wait_for_remote(job_id, waiting.request_json)
                continue
            except Exception as exc:  # recorded on the job, never raised out of the worker
                status, result, error = "FAILED", None, type(exc).__name__
            finally:
                _current.job_id = None
            self.store.finish(job_id, status, result=result, error=error)

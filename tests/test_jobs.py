"""Persistent SQLite job queue: restart recovery, resumption, limits and listing.

Uses the synthetic fixture document, TinyEncoder and QuotedFixtureLLM doubles
with a real Chroma index, as in tests/test_api.py. No model or network.
"""
import base64
import json
import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from api.jobs import INTERRUPTED, JobStore, QueueFull
from api.main import create_app
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from shared.schemas import Job
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job

pytestmark = pytest.mark.integration

REQ = {"project_id": "fixture", "paper": {"paper_id": "SYN"}}


def fixture_factory(tmp_path):
    document = fixture_document()

    class FixtureSource:
        def acquire(self, paper):
            return document

    def factory(req):
        return EvidencePipeline(FixtureSource(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()),
                                QuotedFixtureLLM())
    return factory


def test_completed_job_and_result_survive_restart(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    with TestClient(create_app(fixture_factory(tmp_path), job_db=db)) as client:
        job_id = client.post("/api/jobs", json=REQ).json()["job_id"]
        assert wait_for_job(client, job_id)["status"] == "PARTIAL"
    # A new app instance on the same database is a server restart.
    with TestClient(create_app(fixture_factory(tmp_path), job_db=db)) as client:
        job = client.get("/api/jobs/" + job_id).json()
        assert job["status"] == "PARTIAL" and job["result"]["paper_id"] == "SYN"
        assert client.get("/health").json()["job_storage"] == "sqlite"


def test_queued_job_resumes_after_restart(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    # Queued by a process that stopped before its worker picked the job up.
    JobStore(db).enqueue(Job(job_id="queued-before-restart", project_id="fixture"),
                         '{"project_id":"fixture","paper":{"paper_id":"SYN"}}', None)
    with TestClient(create_app(fixture_factory(tmp_path), job_db=db)) as client:
        job = wait_for_job(client, "queued-before-restart")
        assert job["status"] == "PARTIAL" and job["result"]["paper_id"] == "SYN"


def test_running_job_is_marked_interrupted_not_rerun_after_restart(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    before = JobStore(db)
    before.enqueue(Job(job_id="was-running", project_id="p"), '{"project_id":"p","paper":{"paper_id":"x"}}', b"pdf")
    assert before.claim_next()[0] == "was-running"
    calls = []
    with TestClient(create_app(lambda req: calls.append(req), job_db=db)) as client:
        job = client.get("/api/jobs/was-running").json()
    assert job["status"] == "FAILED" and job["error"] == INTERRUPTED and job["result"] is None
    assert calls == []
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT document FROM jobs WHERE job_id='was-running'").fetchone()[0] is None


def test_uploaded_document_is_stored_once_and_dropped_when_finished(tmp_path, monkeypatch):
    db = tmp_path / "jobs.sqlite3"
    seen = {}
    release = threading.Event()

    # Hold the job at its first step, document validation, so the stored row
    # can be inspected while it runs. ("<article/>" fails validation, so a
    # blocking pipeline factory would never be reached and the job could
    # finish before the inspection; that race made this test flaky.)
    def blocking_from_bytes(paper, data, representation, source="local_upload"):
        seen["representation"], seen["data"] = representation, data
        release.wait(10)
        raise ValueError("stop after inspecting the stored request")
    monkeypatch.setattr("api.main.from_bytes", blocking_from_bytes)

    def factory(req):
        raise AssertionError("not reached")

    payload = base64.b64encode(b"<article/>").decode()
    with TestClient(create_app(factory, job_db=db)) as client:
        job_id = client.post("/api/jobs", json={**REQ, "representation": "jats_xml",
                                                "document_base64": payload}).json()["job_id"]
        with sqlite3.connect(db) as conn:
            request_json, document = conn.execute(
                "SELECT request_json, document FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        assert payload not in request_json and '"document_base64":null' in request_json
        assert document == b"<article/>"
        release.set()
        assert wait_for_job(client, job_id)["status"] == "FAILED"
        assert seen == {"representation": "jats_xml", "data": b"<article/>"}
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT document FROM jobs WHERE job_id=?", (job_id,)).fetchone()[0] is None


def test_active_job_limit_returns_429_and_frees_up(tmp_path):
    release = threading.Event()

    def blocking(req):
        release.wait(10)
        raise ImportError("released")

    with TestClient(create_app(blocking, job_db=tmp_path / "jobs.sqlite3", max_active_jobs=1)) as client:
        first = client.post("/api/jobs", json=REQ).json()["job_id"]
        assert client.post("/api/jobs", json=REQ).status_code == 429
        release.set()
        assert wait_for_job(client, first)["status"] == "FAILED"
        assert client.post("/api/jobs", json=REQ).status_code == 202


def test_store_rejects_beyond_limit_without_inserting(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3", max_active=1)
    store.enqueue(Job(job_id="a", project_id="p"), "{}", None)
    with pytest.raises(QueueFull):
        store.enqueue(Job(job_id="b", project_id="p"), "{}", None)
    assert store.get("b") is None and store.get("a").status == "QUEUED"


def test_list_jobs_filters_newest_first_without_results(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    with TestClient(create_app(fixture_factory(tmp_path), job_db=db)) as client:
        ids = [client.post("/api/jobs", json={**REQ, "project_id": project}).json()["job_id"]
               for project in ("alpha", "beta", "alpha")]
        for job_id in ids:
            wait_for_job(client, job_id)
        alpha = client.get("/api/jobs", params={"project_id": "alpha"}).json()
        assert [j["job_id"] for j in alpha] == [ids[2], ids[0]]
        assert all(j["result"] is None for j in alpha)
        assert client.get("/api/jobs/" + ids[0]).json()["result"]["paper_id"] == "SYN"
        assert len(client.get("/api/jobs", params={"limit": 2}).json()) == 2
        assert client.get("/api/jobs", params={"status": "QUEUED"}).json() == []
        assert client.get("/api/jobs", params={"status": "DONE"}).status_code == 422


def test_running_job_records_each_pipeline_step(tmp_path):
    from pipeline.service import PIPELINE_STEPS
    db = tmp_path / "jobs.sqlite3"
    seen_during_extraction = []
    base_factory = fixture_factory(tmp_path)

    class WatchingLLM(QuotedFixtureLLM):
        def complete(self, *args, **kwargs):
            # Read the row directly: opening a second JobStore would apply
            # restart recovery and mark this running job interrupted.
            with sqlite3.connect(db) as conn:
                seen_during_extraction.append(conn.execute("SELECT stage FROM jobs").fetchone()[0])
            return super().complete(*args, **kwargs)

    def factory(req):
        pipeline = base_factory(req)
        pipeline.llm = WatchingLLM()
        return pipeline

    with TestClient(create_app(factory, job_db=db)) as client:
        job_id = client.post("/api/jobs", json=REQ).json()["job_id"]
        job = wait_for_job(client, job_id)
        assert job["status"] == "PARTIAL"
        assert seen_during_extraction == ["extraction"]          # visible while the LLM runs
        assert job["stage"] == PIPELINE_STEPS[-1] and job["started_at"] and job["stage_at"]
        row = client.get("/api/projects/fixture/review").json()["papers"][0]
        assert row["job_stage"] == "verification" and row["job_started_at"]


def test_pipeline_reports_steps_in_order_and_ignores_reporter_errors(tmp_path):
    from pipeline.service import PIPELINE_STEPS
    pipeline = fixture_factory(tmp_path)(type("Req", (), {"project_id": "fixture"})())
    steps = []
    pipeline.on_stage = steps.append
    from shared.schemas import Paper
    assert pipeline.run(Paper(paper_id="SYN")).status == "PARTIAL"
    assert steps == list(PIPELINE_STEPS)

    def broken(stage):
        raise RuntimeError("progress store unavailable")
    pipeline.on_stage = broken
    assert pipeline.run(Paper(paper_id="SYN")).status == "PARTIAL"


def test_store_adds_step_columns_to_an_existing_database(tmp_path):
    db = tmp_path / "old.sqlite3"
    with sqlite3.connect(db) as conn:   # the schema before step tracking
        conn.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, status TEXT NOT NULL, "
                     "created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, request_json TEXT NOT NULL, "
                     "document BLOB, result_json TEXT, error TEXT)")
        conn.execute("INSERT INTO jobs (job_id, project_id, status, created_at, request_json) VALUES "
                     "('old', 'p', 'QUEUED', '2026-12-01T00:00:00+00:00', '{}')")
    store = JobStore(db)
    assert store.get("old").stage is None
    assert store.claim_next()[0] == "old" and store.get("old").stage == "starting"
    store.set_stage("old", "parsing")
    assert store.get("old").stage == "parsing"
    store.finish("old", "COMPLETE")
    store.set_stage("old", "extraction")                # finished jobs keep their last step
    assert store.get("old").stage == "parsing"


@pytest.mark.unit
def test_llm_timeout_defaults_long_enough_for_cpu_and_is_configurable(monkeypatch):
    from api.main import llm_timeout
    from pipeline.extraction.profiles import local_client
    monkeypatch.delenv("RGPT_LLM_TIMEOUT", raising=False)
    assert llm_timeout() == 1800
    monkeypatch.setenv("RGPT_LLM_TIMEOUT", "600")
    assert llm_timeout() == 600
    assert local_client("bounded", timeout=llm_timeout()).timeout == 600    # overrides the 180 s default
    monkeypatch.setenv("RGPT_LLM_TIMEOUT", "0")
    with pytest.raises(ValueError):
        llm_timeout()


def test_cancel_queued_skips_only_that_projects_waiting_jobs(tmp_path):
    from api.jobs import CANCELLED
    db = tmp_path / "jobs.sqlite3"
    store = JobStore(db)
    for job_id, project in (("run", "p"), ("q1", "p"), ("q2", "p"), ("other", "o")):
        store.enqueue(Job(job_id=job_id, project_id=project), '{}', b"doc")
    assert store.claim_next()[0] == "run"                      # already running: left alone
    assert store.cancel_queued("p") == 2 and store.cancel_queued("p") == 0
    assert [(store.get(j).status, store.get(j).error) for j in ("run", "q1", "q2", "other")] == [
        ("RUNNING", None), ("FAILED", CANCELLED), ("FAILED", CANCELLED), ("QUEUED", None)]
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT document FROM jobs WHERE job_id='q1'").fetchone()[0] is None
    assert store.claim_next()[0] == "other"                    # the worker never picks up cancelled jobs


def test_cancel_queued_endpoint(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    JobStore(db).enqueue(Job(job_id="waiting", project_id="p"), '{"project_id":"p","paper":{"paper_id":"x"}}', None)
    # No worker runs: has_queued() would start it, so cancel before the client starts.
    app = create_app(lambda req: None, job_db=db)
    client = TestClient(app)
    response = client.post("/api/projects/p/cancel-queued")
    assert response.status_code == 200 and response.json() == {"project_id": "p", "cancelled": 1}
    assert client.get("/api/jobs/waiting").json()["error"] == "cancelled_by_user"
    assert client.post("/api/projects/none/cancel-queued").json()["cancelled"] == 0


def test_retry_failed_requeues_the_newest_failed_job_per_paper(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    store = JobStore(db)
    request = lambda pid, **extra: json.dumps({"project_id": "p", "paper": {"paper_id": pid}, **extra})
    rows = [("a-old", "A", {}, "FAILED"), ("a-new", "A", {}, "PARTIAL"),        # A recovered: not retried
            ("b", "B", {"retrieval": "hybrid"}, "FAILED"),                      # B: retried, same settings
            ("c", "C", {"representation": "pdf"}, "FAILED")]                    # upload: document gone
    for job_id, pid, extra, status in rows:
        store.enqueue(Job(job_id=job_id, project_id="p"), request(pid, **extra), b"%PDF" if extra.get("representation") else None)
        store.claim_next()
        store.finish(job_id, status)
    # No lifespan, but retrying wakes the worker, which may already be running
    # (and failing) the new job: assert the new job, not its momentary status.
    client = TestClient(create_app(lambda req: None, job_db=db))
    response = client.post("/api/projects/p/retry-failed")
    body = response.json()
    assert response.status_code == 202 and len(body["job_ids"]) == 1 and body["skipped_uploads"] == 1
    retried = store.get(body["job_ids"][0])
    assert retried.job_id not in ("a-old", "a-new", "b", "c") and retried.project_id == "p"
    with sqlite3.connect(db) as conn:
        stored = json.loads(conn.execute("SELECT request_json FROM jobs WHERE job_id=?", (retried.job_id,)).fetchone()[0])
    assert stored["paper"]["paper_id"] == "B" and stored["retrieval"] == "hybrid"
    assert stored["cut_off_output"] == "fail"                      # not a comparison request
    assert store.get("b").status == "FAILED"                        # history kept
    assert client.post("/api/projects/none/retry-failed").json()["job_ids"] == []


@pytest.mark.integration
def test_retry_leaves_cancelled_papers_alone_and_requeues_them_only_on_request(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    store = JobStore(db)
    for pid in ("A", "B"):
        store.enqueue(Job(job_id=pid.lower(), project_id="p"), json.dumps({"project_id": "p", "paper": {"paper_id": pid}}), None)
    store.claim_next()
    store.finish("a", "FAILED", error="ReadTimeout")              # a real failure
    assert store.cancel_queued("p") == 1                          # B cancelled by the user
    client = TestClient(create_app(lambda req: None, job_db=db))
    paper_of = lambda job_id: json.loads(sqlite3.connect(db).execute(
        "SELECT request_json FROM jobs WHERE job_id=?", (job_id,)).fetchone()[0])["paper"]["paper_id"]

    failed = client.post("/api/projects/p/retry-failed").json()["job_ids"]
    assert [paper_of(j) for j in failed] == ["A"]
    # Pressed again, Retry still never picks up B. (A may have failed again by
    # now: retrying wakes the worker and this test's pipeline factory fails.)
    again = client.post("/api/projects/p/retry-failed").json()["job_ids"]
    assert "B" not in [paper_of(j) for j in again]
    cancelled = client.post("/api/projects/p/retry-failed?cancelled=true").json()["job_ids"]
    assert [paper_of(j) for j in cancelled] == ["B"]
    stored = json.loads(sqlite3.connect(db).execute("SELECT request_json FROM jobs WHERE job_id=?",
                                                    (cancelled[0],)).fetchone()[0])
    assert stored["cut_off_output"] == "fail"                     # a baseline request stays baseline
    assert client.post("/api/projects/p/retry-failed?cancelled=true").json()["job_ids"] == []

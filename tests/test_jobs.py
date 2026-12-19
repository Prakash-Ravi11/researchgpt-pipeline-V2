"""Persistent SQLite job queue: restart recovery, resumption, limits and listing.

Uses the synthetic fixture document, TinyEncoder and QuotedFixtureLLM doubles
with a real Chroma index, as in tests/test_api.py. No model or network.
"""
import base64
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

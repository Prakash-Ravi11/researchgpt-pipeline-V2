"""Deleting a project, and counting its papers rather than its jobs.

Test doubles only: synthetic fixture paper, tiny encoder, injected model."""
import threading

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job


class GatedLLM(QuotedFixtureLLM):
    def __init__(self):
        self.gate = threading.Event()
        self.gate.set()

    def complete(self, system, user):
        self.gate.wait(10)
        return super().complete(system, user)


def _app(tmp_path, llm):
    document = fixture_document()

    class Source:
        def acquire(self, paper):
            return document

    index = lambda pid: ChromaIndex(pid, tmp_path / "db", TinyEncoder())
    return create_app(lambda req: EvidencePipeline(Source(), index(req.project_id), llm),
                      job_db=tmp_path / "jobs.sqlite3", cors_origins=[], index_factory=index), index


def _run(client, project):
    job_id = client.post("/api/jobs", json={"project_id": project, "paper": {"paper_id": "SYN"}}).json()["job_id"]
    return wait_for_job(client, job_id)


@pytest.mark.integration
def test_delete_removes_jobs_searches_and_index_of_one_project_only(tmp_path):
    app, index = _app(tmp_path, QuotedFixtureLLM())
    with TestClient(app) as client:
        _run(client, "keep")
        _run(client, "gone")
        _run(client, "gone")                                        # a re-run: 2 jobs, 1 paper
        summary = {p["project_id"]: p for p in client.get("/api/projects").json()}
        assert (summary["gone"]["jobs"], summary["gone"]["papers"]) == (2, 1)
        assert index("gone").all_chunks("SYN")

        response = client.delete("/api/projects/gone")
        assert response.status_code == 200
        assert response.json() == {"project_id": "gone", "jobs_deleted": 2, "searches_deleted": 0, "index_deleted": True}
        assert [p["project_id"] for p in client.get("/api/projects").json()] == ["keep"]
        assert client.get("/api/projects/gone/review").status_code == 404
        assert index("gone").all_chunks("SYN") == []                # collection gone (a new empty one opens)
        assert client.get("/api/projects/keep/review").status_code == 200
        assert index("keep").all_chunks("SYN")                      # the other project's index is untouched
        assert client.delete("/api/projects/gone").status_code == 404


@pytest.mark.integration
def test_a_project_with_a_running_paper_cannot_be_deleted(tmp_path):
    llm = GatedLLM()
    app, _ = _app(tmp_path, llm)
    with TestClient(app) as client:
        _run(client, "busy")
        llm.gate.clear()
        job_id = client.post("/api/jobs", json={"project_id": "busy", "paper": {"paper_id": "SYN"}}).json()["job_id"]
        try:
            for _ in range(200):                                    # wait until the worker has claimed it
                if client.get("/api/jobs/" + job_id).json()["status"] == "RUNNING":
                    break
                threading.Event().wait(0.05)
            response = client.delete("/api/projects/busy")
            assert response.status_code == 409 and "running" in response.json()["detail"]
            assert client.get("/api/projects").json()[0]["jobs"] == 2   # nothing deleted
        finally:
            llm.gate.set()
        wait_for_job(client, job_id)
        assert client.delete("/api/projects/busy").status_code == 200

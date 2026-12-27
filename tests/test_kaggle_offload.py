"""Kaggle runner: a paper is prepared here, its model call answered elsewhere,
then verified here. Test doubles only: fixture paper, tiny encoder, a fixture
"model" standing in for Qwen on Kaggle, and a fake Ollama HTTP server for the
notebook's runner. No Kaggle session and no real model run here."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from api.jobs import JobStore
from api.main import create_app
from deploy.kaggle import build_notebook, run_batch
from pipeline.extraction.clients import OllamaClient
from pipeline.extraction.remote import RemoteRequestChanged, replay_transport, request_digest
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job

REQUEST = {"project_id": "p", "paper": {"paper_id": "SYN"}, "quote_matching": "quote_relocation_v1",
           "extraction_runner": "kaggle"}


def kaggle_answer(request: dict) -> dict:
    """What Ollama on Kaggle would return: the fixture model's answer to the saved messages."""
    system, user = (m["content"] for m in request["messages"])
    content = QuotedFixtureLLM().complete(system, user).content
    return {"model": request["model"], "done": True, "done_reason": "stop",
            "message": {"role": "assistant", "content": json.dumps(content)},
            "prompt_eval_count": 900, "eval_count": 120}


@pytest.fixture
def app_parts(tmp_path):
    document = fixture_document()
    calls = []

    class Source:
        def acquire(self, paper):
            calls.append(paper.paper_id)
            return document

    class CountingIndex(ChromaIndex):
        def replace_paper(self, paper_id, chunks):
            calls.append("indexed")
            return super().replace_paper(paper_id, chunks)

    def factory(req):
        return EvidencePipeline(Source(), CountingIndex(req.project_id, tmp_path / "db", TinyEncoder()),
                                OllamaClient(base_url="http://127.0.0.1:9"),   # never called: no HTTP here
                                quote_matching=req.quote_matching)
    app = create_app(factory, job_db=tmp_path / "jobs.sqlite3", cors_origins=[],
                     index_factory=lambda pid: ChromaIndex(pid, tmp_path / "db", TinyEncoder()))
    return app, calls, tmp_path


def results_file(batch, answers, project="p"):
    return {"format": "rgpt-kaggle-results-v1", "project_id": project,
            "runner": {"ollama_version": "0.40.22", "gpu": "Tesla T4", "platform": "kaggle", "secret": "x"},
            "results": answers}


@pytest.mark.integration
def test_paper_waits_for_kaggle_then_verifies_with_the_imported_answer(app_parts):
    app, acquired, _ = app_parts
    with TestClient(app) as client:
        job = wait_for_job(client, client.post("/api/jobs", json=REQUEST).json()["job_id"])
        assert job["status"] == "WAITING_KAGGLE" and job["stage"] == "waiting_for_kaggle" and job["result"] is None
        summary = client.get("/api/projects").json()[0]
        assert summary["waiting"] == 1 and summary["queued"] == 0

        batch = client.get("/api/projects/p/kaggle/batch")
        assert batch.status_code == 200
        assert batch.headers["content-disposition"] == 'attachment; filename="rgpt-kaggle-batch-p.json"'
        batch = batch.json()
        assert batch["format"] == "rgpt-kaggle-batch-v1" and len(batch["items"]) == 1
        item = batch["items"][0]
        assert item["job_id"] == job["job_id"] and item["request_sha256"] == request_digest(item["request"])
        assert item["request"]["model"] == "qwen2.5:7b" and item["request"]["stream"] is False
        assert item["request"]["options"]["seed"] == 42 and "format" in item["request"]

        answer = {"job_id": item["job_id"], "request_sha256": item["request_sha256"],
                  "response": kaggle_answer(item["request"]), "seconds": 41.5}
        assert client.post("/api/projects/other/kaggle/results", json=results_file(batch, [answer])).status_code == 422
        imported = client.post("/api/projects/p/kaggle/results", json=results_file(batch, [answer]))
        assert imported.status_code == 202 and imported.json()["imported"] == [item["job_id"]]

        done = wait_for_job(client, item["job_id"])
        assert done["status"] in ("COMPLETE", "PARTIAL")
        values = done["result"]["fields"]["results"]
        assert values[0]["final"] == "RETURNED" and values[0]["status"] == "VERIFIED"
        runner = done["result"]["trace"]["extraction_runner"]
        assert runner == {"runner": "kaggle", "request_sha256": item["request_sha256"], "model_seconds": 41.5,
                          "ollama_version": "0.40.22", "gpu": "Tesla T4", "platform": "kaggle"}
        assert done["result"]["trace"]["verification_input"]["candidates"]["results"]   # Re-verify still works
        assert acquired == ["SYN", "indexed", "SYN"]    # prepared and indexed once, then run again
        assert done["result"]["trace"]["index_reused"] is True

        again = client.post("/api/projects/p/kaggle/results", json=results_file(batch, [answer])).json()
        assert again["imported"] == [] and again["skipped"] == [{"job_id": item["job_id"], "reason": "not_waiting"}]
        assert client.get("/api/projects/p/kaggle/batch").status_code == 404

        # Ask Qwen again runs locally, not as another Kaggle batch (the fixture
        # Ollama address is unreachable, so the local call itself fails here).
        open_field = next(f for f, v in done["result"]["fields"].items() if v[0]["final"] != "RETURNED")
        reask = client.post("/api/projects/p/reask", json={"paper_id": "SYN", "fields": [open_field]})
        assert reask.status_code == 202
        finished = wait_for_job(client, reask.json()["job_id"])
        assert finished["status"] != "WAITING_KAGGLE"
        assert client.get("/api/projects/p/kaggle/batch").status_code == 404


@pytest.mark.integration
def test_bad_answers_leave_the_paper_waiting(app_parts):
    app, _, _ = app_parts
    with TestClient(app) as client:
        job_id = wait_for_job(client, client.post("/api/jobs", json=REQUEST).json()["job_id"])["job_id"]
        item = client.get("/api/projects/p/kaggle/batch").json()["items"][0]
        good = kaggle_answer(item["request"])
        answers = [
            {"job_id": job_id, "request_sha256": "0" * 64, "response": good},
            {"job_id": job_id, "request_sha256": item["request_sha256"], "error": "TimeoutError: timed out"},
            {"job_id": job_id, "request_sha256": item["request_sha256"], "response": {**good, "done": False}},
            {"job_id": "unknown", "request_sha256": item["request_sha256"], "response": good},
        ]
        out = client.post("/api/projects/p/kaggle/results", json=results_file(None, answers)).json()
        assert out["imported"] == []
        assert [s["reason"] for s in out["skipped"]] == ["request_mismatch", "kaggle_error", "invalid_response",
                                                          "not_waiting"]
        assert client.get(f"/api/jobs/{job_id}").json()["status"] == "WAITING_KAGGLE"
        # Cancel covers waiting papers, and the direct endpoint refuses the Kaggle runner.
        assert client.post("/api/projects/p/cancel-queued").json()["cancelled"] == 1
        assert client.get(f"/api/jobs/{job_id}").json()["error"] == "cancelled_by_user"
        assert client.post("/api/papers/process", json=REQUEST).status_code == 422


@pytest.mark.integration
def test_waiting_papers_survive_a_restart(app_parts):
    app, _, tmp_path = app_parts
    with TestClient(app) as client:
        job_id = wait_for_job(client, client.post("/api/jobs", json=REQUEST).json()["job_id"])["job_id"]
    reopened = JobStore(tmp_path / "jobs.sqlite3")          # a new process marks only RUNNING jobs interrupted
    assert reopened.get(job_id).status == "WAITING_KAGGLE"
    assert reopened.waiting_requests("p")[0]["job_id"] == job_id


@pytest.mark.unit
def test_replayed_answer_is_used_only_for_the_identical_request():
    request = {"model": "qwen2.5:7b", "messages": [{"role": "user", "content": "a"}], "options": {"seed": 42}}
    transport = replay_transport(request_digest(request), {"done": True})
    assert transport(json.loads(json.dumps(request))) == {"done": True}    # key order does not matter
    with pytest.raises(RemoteRequestChanged):
        transport({**request, "messages": [{"role": "user", "content": "b"}]})


class FakeOllama(BaseHTTPRequestHandler):
    chats = []

    def log_message(self, *args):
        pass

    def _send(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send({"version": "0.40.22"} if self.path == "/api/version" else
                   {"models": [{"name": "qwen2.5:7b", "size_vram": 5_000_000_000}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/pull":
            return self._send({"status": "success"})
        FakeOllama.chats.append(body)
        if body["messages"][0]["content"] == "fail":
            self.send_error(500)
            return
        self._send({"done": True, "done_reason": "stop", "message": {"content": "{}"}})


@pytest.mark.unit
def test_notebook_runner_sends_each_saved_request_unchanged_and_resumes(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    requests = [{"model": "qwen2.5:7b", "stream": False, "messages": [{"role": "system", "content": c}]}
                for c in ("ok", "fail")]
    batch = {"format": "rgpt-kaggle-batch-v1", "project_id": "p",
             "items": [{"job_id": f"j{i}", "request_sha256": request_digest(r), "request": r}
                       for i, r in enumerate(requests)]}
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "batch.json").write_text(json.dumps(batch), encoding="utf-8")
    (tmp_path / "in" / "other.json").write_text("{}", encoding="utf-8")
    path, found = run_batch.find_batch(str(tmp_path / "in"))
    assert found == batch
    out = str(tmp_path / "results.json")
    try:
        FakeOllama.chats.clear()
        document = run_batch.run(batch, out, base_url=base, log=lambda *_: None)
        assert FakeOllama.chats == requests                       # sent exactly as saved
        assert json.loads(open(out, encoding="utf-8").read()) == document
        ok, failed = document["results"]
        assert ok["response"]["done"] is True and ok["request_sha256"] == batch["items"][0]["request_sha256"]
        assert failed["error"].startswith("HTTPError") and "response" not in failed
        assert document["runner"]["ollama_version"] == "0.40.22"
        FakeOllama.chats.clear()
        run_batch.run(batch, out, base_url=base, log=lambda *_: None)   # a second run retries only the failure
        assert FakeOllama.chats == requests[1:]
    finally:
        server.shutdown()


@pytest.mark.unit
def test_committed_notebook_matches_the_runner():
    assert build_notebook.NOTEBOOK.read_text(encoding="utf-8") == build_notebook.render(), \
        "run: python -m deploy.kaggle.build_notebook"


@pytest.mark.integration
def test_reused_index_only_when_it_holds_the_same_chunks(tmp_path):
    document = fixture_document()
    index = ChromaIndex("p", tmp_path / "db", TinyEncoder())

    class Source:
        def acquire(self, paper):
            return document

    pipeline = EvidencePipeline(Source(), index, QuotedFixtureLLM())
    pipeline.reuse_index = True
    first = pipeline.run(document.paper)
    assert "index_reused" not in first.trace                     # nothing stored yet: indexed
    assert pipeline.run(document.paper).trace["index_reused"] is True
    index.replace_paper(document.paper.paper_id, index.all_chunks(document.paper.paper_id)[:-1])
    assert "index_reused" not in pipeline.run(document.paper).trace   # stored text differs: rebuilt

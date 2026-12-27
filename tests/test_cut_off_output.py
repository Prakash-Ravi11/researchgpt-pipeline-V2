"""Opt-in keep_complete_fields: a model answer cut off at the output limit keeps
the fields it finished. Test doubles only (stubbed Ollama transport, fixture
paper, injected model); the baseline still rejects any cut-off output."""
import json

import pytest
from fastapi.testclient import TestClient

from api.main import ProcessRequest, create_app
from pipeline.extraction.clients import OllamaClient, complete_fields
from pipeline.extraction.profiles import local_client
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from shared.schemas import LLMResponse
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job

CUT = ('{"problem_statement": [{"value": "a ] } \\" b", "evidence_span": "x", "chunk_id": "S:0#0"}], '
       '"objective": [], "research_gap": [{"value": "cut mid-str')


@pytest.mark.unit
def test_complete_fields_keeps_only_closed_field_arrays():
    content, finished = complete_fields(CUT)
    assert finished == ["problem_statement", "objective"]
    assert content["problem_statement"][0]["value"] == 'a ] } " b'      # brackets and quotes inside strings
    assert complete_fields("```json\n" + CUT)[1] == finished
    with pytest.raises(ValueError, match="finished no field"):
        complete_fields('{"problem_statement": [{"value": "cut')


def _ollama(monkeypatch, content, done_reason):
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {"done": True, "done_reason": done_reason, "message": {"content": content},
                    "prompt_eval_count": 5000, "eval_count": 2048}
    monkeypatch.setattr("pipeline.extraction.clients.requests.post", lambda *a, **kw: Response())


@pytest.mark.unit
def test_client_keeps_finished_fields_only_when_asked(monkeypatch):
    _ollama(monkeypatch, CUT, "length")
    with pytest.raises(ValueError, match="incomplete"):            # baseline unchanged
        OllamaClient().complete("system", "[S:0#0]\nEvidence")
    response = local_client("bounded", keep_complete_fields=True).complete("system", "[S:0#0]\nEvidence")
    assert set(response.content) == {"problem_statement", "objective"}
    assert response.output_cut_off is True and response.finished_fields == ["problem_statement", "objective"]
    assert response.finish_reason == "length"
    _ollama(monkeypatch, '{"results": []}', "stop")                 # a normal answer is not marked
    assert getattr(OllamaClient(keep_complete_fields=True).complete("s", "[S:0#0]\nE"), "output_cut_off", False) is False


class CutOffLLM(QuotedFixtureLLM):
    """The fixture's results answer, reported as cut off before every later field."""

    def complete(self, system, user):
        full = super().complete(system, user)
        return full.model_copy(update={"finish_reason": "length", "output_cut_off": True,
                                       "finished_fields": ["results"]})


@pytest.mark.integration
def test_cut_off_fields_are_named_and_survive_reverify(tmp_path):
    document = fixture_document()

    class Source:
        def acquire(self, paper):
            return document

    def factory(req):
        return EvidencePipeline(Source(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()), CutOffLLM(),
                                quote_matching=req.quote_matching)
    app = create_app(factory, job_db=tmp_path / "jobs.sqlite3", cors_origins=[],
                     index_factory=lambda pid: ChromaIndex(pid, tmp_path / "db", TinyEncoder()))
    request = {"project_id": "p", "paper": {"paper_id": "SYN"}, "quote_matching": "linebreak_hyphen_v1",
               "cut_off_output": "keep_complete_fields"}
    with TestClient(app) as client:
        job = wait_for_job(client, client.post("/api/jobs", json=request).json()["job_id"])
        fields = job["result"]["fields"]
        assert job["status"] == "PARTIAL" and fields["results"][0]["final"] == "RETURNED"
        assert fields["method"][0]["abstain_reason"] == "model_output_cut_off"
        assert "results" not in job["result"]["trace"]["verification_input"]["unfinished_fields"]
        assert job["result"]["trace"]["model"]["output_cut_off"] is True

        body = client.post("/api/projects/p/reverify", json={"quote_matching": "quote_relocation_v1"}).json()
        new = client.get("/api/jobs/" + body["reverified_job_ids"][0]).json()
        assert new["result"]["fields"]["method"][0]["abstain_reason"] == "model_output_cut_off"
        assert new["result"]["fields"]["results"][0]["final"] == "RETURNED"
        labels = client.get("/api/projects/p/review").json()["reason_labels"]
        assert "length limit" in labels["model_output_cut_off"]


@pytest.mark.unit
def test_keep_complete_fields_is_quotation_only():
    paper = {"paper_id": "SYN"}
    assert ProcessRequest(project_id="p", paper=paper, cut_off_output="keep_complete_fields")
    with pytest.raises(ValueError, match="quotation extraction only"):
        ProcessRequest(project_id="p", paper=paper, cut_off_output="keep_complete_fields",
                       extraction_mode="selection_v1", context_mode="relationship_v1")
    assert json.loads(ProcessRequest(project_id="p", paper=paper).model_dump_json())["cut_off_output"] == "fail"


@pytest.mark.integration
def test_retrying_an_older_compare_paper_keeps_finished_fields(tmp_path):
    from api.jobs import JobStore
    from shared.schemas import Job
    import sqlite3
    db = tmp_path / "jobs.sqlite3"
    store = JobStore(db)
    old = {"project_id": "p", "paper": {"paper_id": "A"}, "field_set": "comparison_v1",
           "quote_matching": "quote_relocation_v1"}                      # queued before cut_off_output existed
    store.enqueue(Job(job_id="a", project_id="p"), json.dumps(old), None)
    store.claim_next()
    store.finish("a", "FAILED", error="ValueError")
    client = TestClient(create_app(lambda req: None, job_db=db))
    job_id = client.post("/api/projects/p/retry-failed").json()["job_ids"][0]
    stored = json.loads(sqlite3.connect(db).execute("SELECT request_json FROM jobs WHERE job_id=?", (job_id,)).fetchone()[0])
    assert stored["cut_off_output"] == "keep_complete_fields" and stored["quote_matching"] == "quote_relocation_v1"

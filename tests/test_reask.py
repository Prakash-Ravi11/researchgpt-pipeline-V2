"""Asking the model again for chosen fields of a finished paper.

Test doubles only: a synthetic fixture paper, a tiny encoder and an injected
model; this pins the job flow, merging and safety rules, not extraction quality."""
import json
import threading

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.review import current_records
from pipeline.reask import REASON_TEXT, reask_system_prompt
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from shared.schemas import LLMResponse
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job

METHOD = "We propose a segmentation method and evaluate it on the ExampleSet dataset using the held-out test split."
REQUEST = {"project_id": "fixture", "paper": {"paper_id": "SYN"}, "quote_matching": "quote_relocation_v1"}


class ReaskLLM(QuotedFixtureLLM):
    """First run: the fixture's results answer. A re-ask (single-field prompt): `answer`."""

    def __init__(self):
        self.answer = lambda user: {"method": [{"value": METHOD, "evidence_span": METHOD, "chunk_id": "SYN:1#0"}]}
        self.prompts, self.gate = [], None

    def complete(self, system, user):
        if "Return a JSON object with only these keys" not in system:
            return super().complete(system, user)
        self.prompts.append((system, user))
        if self.gate is not None:
            self.gate.wait(10)
        return LLMResponse(content=self.answer(user), provider="test-double", model="injected-reask", latency_ms=0)


def _app(tmp_path, llm):
    document = fixture_document()

    class FixtureSource:
        def acquire(self, paper):
            return document

    def factory(req):
        return EvidencePipeline(FixtureSource(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()), llm,
                                quote_matching=req.quote_matching)
    return create_app(factory, job_db=tmp_path / "jobs.sqlite3", cors_origins=[],
                      index_factory=lambda project_id: ChromaIndex(project_id, tmp_path / "db", TinyEncoder()))


def _review_paper(client):
    return client.get("/api/projects/fixture/review").json()["papers"][0]


@pytest.mark.integration
def test_reask_replaces_only_a_field_whose_new_answer_verifies(tmp_path):
    llm = ReaskLLM()
    with TestClient(_app(tmp_path, llm)) as client:
        first = wait_for_job(client, client.post("/api/jobs", json=REQUEST).json()["job_id"])
        assert first["result"]["fields"]["method"][0]["abstain_reason"] == "missing_evidence"
        job = client.post("/api/projects/fixture/reask", json={"paper_id": "SYN", "fields": ["method"]})
        assert job.status_code == 202
        done = wait_for_job(client, job.json()["job_id"])
        result = done["result"]
        assert result["fields"]["method"][0]["final"] == "RETURNED"
        assert result["fields"]["results"] == first["result"]["fields"]["results"]      # untouched
        assert result["trace"]["reask"]["outcome"] == {"method": "verified"}
        assert result["trace"]["reask"]["base_job_id"] == first["job_id"]
        assert result["trace"]["verification_input"]["field_inputs"]["method"]["candidates"][0]["value"] == METHOD

        system, user = llm.prompts[0]
        assert "only these keys, each an array: method." in system
        assert REASON_TEXT["missing_evidence"] in user                                      # feedback given
        paper = _review_paper(client)
        assert paper["job_id"] == done["job_id"] and paper["ref"] == 1
        assert paper["cell_states"]["methodology"] == "verified" and paper["reask_outcome"] == {"method": "verified"}
        assert client.get("/api/jobs/" + first["job_id"]).json()["status"] == first["status"]   # history kept

        # Re-verify checks the re-asked field against the passages its re-ask delivered.
        again = client.post("/api/projects/fixture/reverify", json={"quote_matching": "linebreak_hyphen_v1"}).json()
        assert again["cells_before"] == again["cells_after"] == 2
        # A verified field cannot be re-asked.
        refused = client.post("/api/projects/fixture/reask", json={"paper_id": "SYN", "fields": ["method"]})
        assert refused.status_code == 422 and "already verified" in refused.json()["detail"]


@pytest.mark.integration
def test_reask_that_fails_or_does_not_verify_keeps_the_previous_result(tmp_path):
    llm = ReaskLLM()
    with TestClient(_app(tmp_path, llm)) as client:
        first = wait_for_job(client, client.post("/api/jobs", json=REQUEST).json()["job_id"])
        edited = METHOD.replace("We propose", "We present")
        llm.answer = lambda user: {"method": [{"value": edited, "evidence_span": edited, "chunk_id": "SYN:1#0"}]}
        done = wait_for_job(client, client.post("/api/projects/fixture/reask",
                                                json={"paper_id": "SYN", "fields": ["method"]}).json()["job_id"])
        assert done["result"]["fields"] == first["result"]["fields"]
        reask = done["result"]["trace"]["reask"]
        assert reask["outcome"] == {"method": "still_unverified"}
        assert reask["rejected"]["method"][0]["reason"] == "quote_not_in_delivered_chunk"

        def broken(user):
            raise TimeoutError("model timed out")
        llm.answer = broken
        done = wait_for_job(client, client.post("/api/projects/fixture/reask",
                                                json={"paper_id": "SYN", "fields": ["method"]}).json()["job_id"])
        assert done["status"] == first["status"] and done["result"]["fields"] == first["result"]["fields"]
        assert done["result"]["trace"]["reask"]["outcome"] == "model_call_failed"
        assert done["result"]["trace"]["reask"]["error"] == "TimeoutError"


@pytest.mark.integration
def test_table_keeps_the_finished_result_while_a_reask_runs(tmp_path):
    llm = ReaskLLM()
    llm.gate = threading.Event()
    with TestClient(_app(tmp_path, llm)) as client:
        first = wait_for_job(client, client.post("/api/jobs", json=REQUEST).json()["job_id"])
        assert client.post("/api/projects/fixture/reask", json={"paper_id": "NOPE", "fields": ["method"]}).status_code == 404
        assert client.post("/api/projects/fixture/reask", json={"paper_id": "SYN", "fields": ["nope"]}).status_code == 422
        job_id = client.post("/api/projects/fixture/reask", json={"paper_id": "SYN", "fields": ["method"]}).json()["job_id"]
        try:
            paper = _review_paper(client)
            assert paper["job_id"] == first["job_id"] and paper["reask_job_id"] == job_id
            assert paper["reask_fields"] == ["method"] and paper["reask_status"] in ("QUEUED", "RUNNING")
            assert paper["cell_states"]["methodology"] == "reasking"
            assert paper["cell_states"]["results"] == "verified"
            busy = client.post("/api/projects/fixture/reask", json={"paper_id": "SYN", "fields": ["limitations"]})
            assert busy.status_code == 409
        finally:
            llm.gate.set()
        wait_for_job(client, job_id)
        assert _review_paper(client)["reask_job_id"] is None


@pytest.mark.unit
def test_an_unfinished_or_failed_reask_never_hides_the_finished_result():
    def record(job_id, status, reask=False, result=True):
        request = {"project_id": "p", "paper": {"paper_id": "A"}, **({"reask": {"fields": ["method"]}} if reask else {})}
        return {"job_id": job_id, "status": status, "request_json": json.dumps(request),
                "result_json": "{}" if result else None}
    rows = [record("1", "PARTIAL"), record("2", "FAILED", reask=True, result=False)]
    entry = current_records(rows)["A"]
    assert entry["record"]["job_id"] == "1" and entry["reask"]["job_id"] == "2"
    entry = current_records(rows + [record("3", "PARTIAL", reask=True)])["A"]
    assert entry["record"]["job_id"] == "3" and entry["reask"] is None
    # A normal new run still replaces everything, as before.
    entry = current_records(rows + [record("4", "QUEUED", result=False)])["A"]
    assert entry["record"]["job_id"] == "4" and entry["reask"] is None


@pytest.mark.unit
def test_reask_prompt_names_only_the_requested_fields_and_tuple_rule_when_numeric():
    prompt = reask_system_prompt(["features"])
    assert "only these keys, each an array: features." in prompt and "scientific_tuple" not in prompt
    assert "scientific_tuple" in reask_system_prompt(["results"])


@pytest.mark.unit
def test_feedback_points_to_the_closest_real_sentence_for_an_altered_quote():
    from pipeline.reask import _closest_sentence
    from shared.schemas import Chunk
    text = ("of the retrieved passages. The Ragas frame-\nwork provides an integration with both llama-index\n"
            "and Langchain. Unrelated closing words here.")
    chunk = Chunk(paper_id="p", chunk_id="p:1#0", block_id="p:1", source="fixture", representation="pdf",
                  page_or_node="1", char_start=0, char_end=len(text), text=text, block_type="paragraph")
    altered = "Ragas provides an integration with both llama-index and Langchain."
    assert _closest_sentence(altered, [chunk]) == \
        "The Ragas framework provides an integration with both llama-index and Langchain."
    assert _closest_sentence("A sentence about something else entirely.", [chunk]) is None

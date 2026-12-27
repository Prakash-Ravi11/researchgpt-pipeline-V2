"""Ask the project's papers: passages, streamed answer, quotes checked word for word.
Test doubles only: fixture paper, tiny encoder, scripted "model" streams. No Qwen."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from pipeline.chat import Passage, check_citations
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from shared.schemas import Chunk
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job

CLAIM = "Our method achieves a Dice score of 91.4% on the ExampleSet test set."


def passage(number, text, ref=1):
    chunk = Chunk(paper_id="P", chunk_id=f"P:{number}#0", block_id=f"P:{number}", source="fixture",
                  representation="pdf", page_or_node="1", char_start=100 * number,
                  char_end=100 * number + len(text), text=text, block_type="paragraph")
    return Passage(number, "P", ref, "Paper", chunk, "results")


@pytest.mark.unit
def test_quotes_are_checked_against_their_own_passage():
    passages = [passage(1, "We evaluate on TriviaQA.\nThe ap-\nproach needs no reference answers."),
                passage(2, "Results show a 4.2 point gain.")]
    answer = ('It needs no labels “The approach needs no reference answers.” (P1) and improves '
              '"Results show a 4.2 point gain." [P2], unlike "a 9 point gain over everything" (P2) or "made up words here" (P7).')
    found = check_citations(answer, passages)
    assert [(c["number"], c["verified"], c["reason"]) for c in found] == [
        (1, True, None), (2, True, None), (2, False, "quote_not_in_passage"), (7, False, "no_such_passage")]
    assert found[0]["chunk_id"] == "P:1#0" and found[0]["char_start"] >= 100
    assert check_citations("No quotes at all [1].", passages) == []
    assert check_citations('A paper reference "We evaluate on TriviaQA here." [1] is not a passage label.', passages) == []


@pytest.fixture
def client(tmp_path):
    document = fixture_document()

    class Source:
        def acquire(self, paper):
            return document

    def factory(req):
        return EvidencePipeline(Source(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()), QuotedFixtureLLM())

    calls = []

    def chat_stream(system, user):
        calls.append(user)
        number = next(n for n, text in re.findall(r"P(\d+) \(paper \[\d+\][^\n]*\n([^\n]+)", user) if CLAIM in text)
        yield "The paper reports "
        yield f'"{CLAIM}" (P{number}) '
        yield 'and claims "a perfect score on every dataset" (P1).'

    app = create_app(factory, job_db=tmp_path / "jobs.sqlite3", cors_origins=[], chat_stream=chat_stream,
                     index_factory=lambda pid: ChromaIndex(pid, tmp_path / "db", TinyEncoder()))
    with TestClient(app) as c:
        c.calls = calls
        yield c


def events(response):
    return [json.loads(line) for line in response.text.splitlines() if line]


@pytest.mark.integration
def test_ask_streams_passages_answer_and_checked_citations(client):
    assert client.post("/api/projects/p/ask", json={"question": "What score?"}).status_code == 404
    job = client.post("/api/jobs", json={"project_id": "p", "paper": {"paper_id": "SYN"}}).json()
    assert wait_for_job(client, job["job_id"])["status"] in ("COMPLETE", "PARTIAL")

    response = client.post("/api/projects/p/ask", json={"question": "What Dice score does the method achieve?"})
    assert response.status_code == 200 and response.headers["content-type"].startswith("application/x-ndjson")
    assert response.headers["x-accel-buffering"] == "no"
    got = events(response)
    assert [e["type"] for e in got[:2]] == ["status", "passages"] and got[-1]["type"] == "done"
    passages = got[1]["passages"]
    assert passages and all(p["paper_id"] == "SYN" and p["ref"] == 1 for p in passages)
    assert "".join(e["text"] for e in got if e["type"] == "token") == got[-1]["answer"]
    done = got[-1]
    assert (done["cited"], done["verified"]) == (2, 1)
    good, bad = done["citations"]
    assert good["verified"] and good["quote"] == CLAIM
    assert not bad["verified"] and bad["reason"] == "quote_not_in_passage"
    assert "Question: What Dice score does the method achieve?" in client.calls[0]

    # Limiting to papers that are not in the project leaves nothing to ask.
    assert client.post("/api/projects/p/ask", json={"question": "What score?", "paper_ids": ["other"]}).status_code == 409


@pytest.mark.integration
def test_a_failed_model_call_ends_with_an_error_event(tmp_path):
    document = fixture_document()

    class Source:
        def acquire(self, paper):
            return document

    def broken(system, user):
        yield "Partial "
        raise ConnectionError("secret provider detail")

    app = create_app(lambda req: EvidencePipeline(Source(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()),
                                                  QuotedFixtureLLM()),
                     job_db=tmp_path / "jobs.sqlite3", cors_origins=[], chat_stream=broken,
                     index_factory=lambda pid: ChromaIndex(pid, tmp_path / "db", TinyEncoder()))
    with TestClient(app) as client:
        wait_for_job(client, client.post("/api/jobs", json={"project_id": "p", "paper": {"paper_id": "SYN"}}).json()["job_id"])
        got = events(client.post("/api/projects/p/ask", json={"question": "What score?"}))
    assert got[-1] == {"type": "error", "message": "model call failed (ConnectionError)"}
    assert "secret" not in json.dumps(got)

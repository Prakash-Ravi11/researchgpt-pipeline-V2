"""Ask the project's papers: passages, streamed JSON answer, quotes checked word for word.
Test doubles only: fixture paper, tiny encoder, scripted "model" streams. No Qwen."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from pipeline.chat import Passage, check_points, parse_points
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


def pt(number, quote, point="x"):
    return {"number": number, "quote": quote, "point": point}


@pytest.mark.unit
def test_quotes_are_checked_in_their_passage_or_relocated():
    passages = [passage(1, "We evaluate on TriviaQA.\nThe ap-\nproach needs no reference answers.\nA compara-\ntive study."),
                passage(2, "Results show a 4.2 point gain."),
                passage(3, "Results show a 4.2 point gain. We repeat it here.")]
    found = check_points([pt(1, "The approach needs no reference answers."),      # line-break hyphen
                          pt(1, "We repeat it here."),                             # only in P3: relocated
                          pt(2, "a 9 point gain over everything"),
                          pt(3, "Results show a 4.2 point gain."),                 # in P3 itself (also P2)
                          pt(1, "Results show a 4.2 point gain."),                 # repeated quote: dropped
                          pt(7, "made up words here")], passages)
    assert [(c["number"], c["cited_number"], c["verified"], c["relocated"], c["reason"]) for c in found] == [
        (1, 1, True, False, None), (3, 1, True, True, None), (2, 2, False, False, "quote_not_in_passage"),
        (3, 3, True, False, None), (7, 7, False, False, "no_such_passage")]
    assert found[0]["chunk_id"] == "P:1#0" and found[0]["char_start"] >= 100
    # As shown to the model, line breaks are spaces: "compara- tive" is the passage's own words.
    assert check_points([pt(1, "A compara- tive study.")], passages)[0]["verified"]
    # Cited to a passage that lacks it, but in two others: ambiguous, not verified.
    assert check_points([pt(1, "Results show a 4.2 point gain.")], passages)[0]["reason"] == "quote_ambiguous"
    assert parse_points('{"points": [{"passage": 2, "quote": " q ", "point": "p"}]}') == [pt(2, "q", "p")]
    assert parse_points("not json") is None and parse_points('{"answer": 1}') is None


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
        answer = json.dumps({"points": [
            {"passage": int(number), "quote": CLAIM, "point": "The method scores 91.4% Dice."},
            {"passage": 1, "quote": "a perfect score on every dataset", "point": "It is perfect."}]})
        yield answer[:20]
        yield answer[20:]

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
    streamed = json.loads("".join(e["text"] for e in got if e["type"] == "token"))
    done = got[-1]
    assert len(streamed["points"]) == 2
    assert done["answer"] == "- The method scores 91.4% Dice.\n- It is perfect."
    assert (done["cited"], done["verified"]) == (2, 1)
    good, bad = done["citations"]
    assert good["verified"] and good["quote"] == CLAIM
    assert not bad["verified"] and bad["reason"] == "quote_not_in_passage" and good["point"].startswith("The method")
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


@pytest.mark.integration
def test_an_answer_that_is_not_the_json_schema_ends_with_an_error_event(tmp_path):
    document = fixture_document()

    class Source:
        def acquire(self, paper):
            return document

    app = create_app(lambda req: EvidencePipeline(Source(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()),
                                                  QuotedFixtureLLM()),
                     job_db=tmp_path / "jobs.sqlite3", cors_origins=[], chat_stream=lambda s, u: iter(["plain text"]),
                     index_factory=lambda pid: ChromaIndex(pid, tmp_path / "db", TinyEncoder()))
    with TestClient(app) as client:
        wait_for_job(client, client.post("/api/jobs", json={"project_id": "p", "paper": {"paper_id": "SYN"}}).json()["job_id"])
        got = events(client.post("/api/projects/p/ask", json={"question": "What score?"}))
    assert got[-1] == {"type": "error", "message": "the model did not return the expected JSON answer"}

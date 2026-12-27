"""Opt-in quote matching linebreak_hyphen_v1 and re-verification of saved answers.

The strict_v1 baseline is covered by tests/test_quote_resolution.py and must not
change; these tests pin what the opt-in rule adds and what it still rejects."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from pipeline.evidence.quotes import resolve_quote
from pipeline.evidence.verification import strip_reference_numbers, verify_candidate
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from shared.schemas import Chunk, Paper
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job

EITHER = {"linebreak_hyphens": "either"}


@pytest.mark.unit
@pytest.mark.parametrize("source,quote", [
    ("presents chal-\nlenges, particularly", "presents challenges, particularly"),   # single-use word
    ("re-\ncover", "recover"),                                                         # strict rejects this
    ("self-\nattention layers", "self-attention layers"),                              # real compound
    ("self-\nattention layers", "selfattention layers"),                               # PDF cannot tell
    ("Tra-\nditional  end-to-end", "Traditional end-to-end"),
])
def test_linebreak_hyphen_matches_joined_or_hyphenated(source, quote):
    match, error = resolve_quote(source, quote, **EITHER)
    assert error is None and match.start == 0 and match.text == source[match.start:match.end]


@pytest.mark.unit
def test_linebreak_hyphen_mode_keeps_everything_else_exact():
    assert resolve_quote("re-\ncover", "recover") == (None, "missing")            # default is unchanged
    assert resolve_quote("chal-\nlenges", "challenges")[1] == "missing"
    assert resolve_quote("10-\n20 epochs", "1020 epochs", **EITHER)[1] == "missing"   # digits are never joined
    assert resolve_quote("score -\n5", "score 5", **EITHER)[1] == "missing"           # nor a detached minus sign
    assert resolve_quote("chal-\nlenges", "chalenges", **EITHER)[1] == "missing"
    assert resolve_quote("28.4 BLEU", "28.5 BLEU", **EITHER)[1] == "missing"
    assert resolve_quote("chal- lenges", "challenges", **EITHER)[1] == "missing"      # no line break: not a split
    assert resolve_quote("chal-\nlenges and chal-\nlenges", "challenges", **EITHER)[1] == "ambiguous"
    with pytest.raises(ValueError):
        resolve_quote("a", "a", linebreak_hyphens="fuzzy")


@pytest.mark.unit
def test_verifier_quote_matching_is_opt_in_and_keeps_source_text():
    paper = Paper(paper_id="arxiv:2404.13781", title="Example")
    text = "Evaluating RAG presents chal-\nlenges, particularly for retrieval models."
    chunk = Chunk(paper_id=paper.paper_id, chunk_id="c#0", block_id="c", source="fixture", representation="pdf",
                  section="intro", page_or_node="1", char_start=0, char_end=len(text), text=text,
                  chunk_index=0, block_type="paragraph")
    quote = "Evaluating RAG presents challenges, particularly for retrieval models."
    candidate = {"value": quote, "evidence_span": quote, "chunk_id": "c#0"}
    strict = verify_candidate("problem_statement", candidate, paper, [chunk], [chunk])
    assert strict.final == "ABSTAINED" and strict.abstain_reason == "quote_not_in_delivered_chunk"
    tolerant = verify_candidate("problem_statement", candidate, paper, [chunk], [chunk], "linebreak_hyphen_v1")
    assert tolerant.final == "RETURNED" and tolerant.evidence_span == text      # the paper's own text is shown
    assert tolerant.proposed_evidence_span == quote
    assert tolerant.source_refs[0].char_start == 0 and tolerant.source_refs[0].char_end == len(text)
    with pytest.raises(KeyError):
        verify_candidate("problem_statement", candidate, paper, [chunk], [chunk], "loose")


@pytest.mark.unit
@pytest.mark.parametrize("text,kept", [
    ("The results in Table 1 show closer alignment", ""),
    ("see Fig. 3b and Figure 2(a)", ""),
    ("Section 4.2.1 and Appendix A.1 and \u00a73.2", ""),
    ("Eq. (5) and Tables 1, 2 & 3 and Figures 3-5", ""),
    ("Table 2 and 0.82 F1", "0.82 F1"),         # a singular reference never swallows a value
    ("accuracy of 91.2% in Table 3", "91.2"),
    ("runs in 12 sec. 4x faster", "124"),       # units are not references
    ("tabled 3 items", "3"),
])
def test_reference_numbers_are_not_measurements(text, kept):
    digits = lambda t: "".join(ch for ch in t if ch.isdigit())
    assert digits(strip_reference_numbers(text)) == digits(kept)


def _results_paper(text):
    paper = Paper(paper_id="arxiv:2309.15217", title="Example", acquisition_status="FULL_TEXT",
                  has_full_text=True, representation_type="pdf",
                  identity_validation={"passed": True}, content_validation={"passed": True})
    chunk = Chunk(paper_id=paper.paper_id, chunk_id="c#0", block_id="c", source="fixture", representation="pdf",
                  section="results", page_or_node="5", char_start=0, char_end=len(text), text=text,
                  chunk_index=0, block_type="paragraph")
    return paper, chunk


@pytest.mark.unit
def test_refs_rule_only_changes_whether_a_reference_number_counts_as_a_measurement():
    text = "The results in Table 1 show that our proposed metrics are much closer aligned with the human judgements."
    paper, chunk = _results_paper(text)
    candidate = {"value": text, "evidence_span": text, "chunk_id": "c#0"}
    for rule in ("strict_v1", "linebreak_hyphen_v1"):
        old = verify_candidate("results", candidate, paper, [chunk], [chunk], rule)
        assert old.final == "ABSTAINED" and old.abstain_reason == "incomplete_scientific_tuple"
    new = verify_candidate("results", candidate, paper, [chunk], [chunk], "linebreak_hyphen_refs_v1")
    assert new.final == "RETURNED" and new.evidence_span == text

    # A real number still needs its tuple, whatever references sit beside it.
    measured = "As Table 1 shows, faithfulness agreement reaches 0.95 for Ragas."
    paper, chunk = _results_paper(measured)
    candidate = {"value": measured, "evidence_span": measured, "chunk_id": "c#0"}
    still = verify_candidate("results", candidate, paper, [chunk], [chunk], "linebreak_hyphen_refs_v1")
    before = verify_candidate("results", candidate, paper, [chunk], [chunk], "linebreak_hyphen_v1")
    assert still.final == before.final == "ABSTAINED" and still.abstain_reason == before.abstain_reason


@pytest.mark.unit
def test_pipeline_validates_quote_matching(tmp_path):
    index = ChromaIndex("p", tmp_path / "db", TinyEncoder())
    with pytest.raises(ValueError, match="unknown quote matching"):
        EvidencePipeline(None, index, QuotedFixtureLLM(), quote_matching="loose")
    with pytest.raises(ValueError, match="quotation extraction only"):
        EvidencePipeline(None, index, QuotedFixtureLLM(), extraction_mode="selection_v1",
                         context_mode="relationship_v1", quote_matching="linebreak_hyphen_v1")


def _app(tmp_path, db):
    document = fixture_document()

    class FixtureSource:
        def acquire(self, paper):
            return document

    def factory(req):
        return EvidencePipeline(FixtureSource(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()),
                                QuotedFixtureLLM(), quote_matching=req.quote_matching)
    return create_app(factory, job_db=db, cors_origins=[],
                      index_factory=lambda project_id: ChromaIndex(project_id, tmp_path / "db", TinyEncoder()))


@pytest.mark.integration
def test_reverify_records_a_new_job_from_saved_answers_without_a_model_call(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    request = {"project_id": "fixture", "paper": {"paper_id": "SYN"}}
    with TestClient(_app(tmp_path, db)) as client:
        first = wait_for_job(client, client.post("/api/jobs", json=request).json()["job_id"])
        trace = first["result"]["trace"]
        assert trace["quote_matching"] == "strict_v1" and trace["chunk_corpus_sha256"]
        assert trace["verification_input"]["candidates"]["results"][0]["chunk_id"]
        assert trace["verification_input"]["delivered_chunks"]

        body = client.post("/api/projects/fixture/reverify", json={}).json()
        assert len(body["reverified_job_ids"]) == 1 and body["quote_matching"] == "column_fit_v1"
        assert body["cells_before"] == body["cells_after"] == 1        # fixture has no line-break hyphens
        new = client.get("/api/jobs/" + body["reverified_job_ids"][0]).json()
        assert new["status"] == first["status"]
        assert new["result"]["trace"]["reverified_from"] == {"job_id": first["job_id"], "quote_matching": "strict_v1"}
        assert new["result"]["trace"]["quote_matching"] == "column_fit_v1"
        assert client.get("/api/jobs/" + first["job_id"]).json()["status"] == first["status"]   # history kept
        review = client.get("/api/projects/fixture/review").json()
        assert review["superseded_jobs"] == 1 and review["papers"][0]["job_id"] == new["job_id"]

        again = client.post("/api/projects/fixture/reverify", json={}).json()
        assert again["reverified_job_ids"] == [] and again["unchanged"] == 1


@pytest.mark.integration
def test_reverify_refuses_changed_text_and_reruns_legacy_results_only_on_request(tmp_path):
    db = tmp_path / "jobs.sqlite3"
    request = {"project_id": "fixture", "paper": {"paper_id": "SYN"}}
    with TestClient(_app(tmp_path, db)) as client:
        job_id = wait_for_job(client, client.post("/api/jobs", json=request).json()["job_id"])["job_id"]
        # The index now holds different text for the paper: re-verifying would be unsound.
        index = ChromaIndex("fixture", tmp_path / "db", TinyEncoder())
        chunks = index.all_chunks("SYN")
        index.replace_paper("SYN", [chunks[0].model_copy(update={"text": chunks[0].text + " changed"})] + chunks[1:])
        body = client.post("/api/projects/fixture/reverify", json={}).json()
        assert body["reverified_job_ids"] == [] and body["skipped"] == [{"paper_id": "SYN", "reason": "indexed_text_changed"}]

        # A result from before raw answers were saved.
        with sqlite3.connect(db) as conn:
            result = json.loads(conn.execute("SELECT result_json FROM jobs WHERE job_id=?", (job_id,)).fetchone()[0])
            del result["trace"]["verification_input"]
            conn.execute("UPDATE jobs SET result_json=? WHERE job_id=?", (json.dumps(result), job_id))
        legacy = client.post("/api/projects/fixture/reverify", json={}).json()
        assert legacy["needs_rerun"] == 1 and legacy["rerun_job_ids"] == []
        rerun = client.post("/api/projects/fixture/reverify", json={"rerun_legacy": True}).json()
        assert len(rerun["rerun_job_ids"]) == 1
        job = wait_for_job(client, rerun["rerun_job_ids"][0])
        assert job["result"]["trace"]["quote_matching"] == "column_fit_v1"


def _chunks(paper_id, texts, gaps=None):
    """Consecutive paragraph chunks with document offsets; gaps[i] chars before chunk i."""
    out, cursor = [], 0
    for i, text in enumerate(texts):
        cursor += (gaps or {}).get(i, 0)
        out.append(Chunk(paper_id=paper_id, chunk_id=f"{paper_id}:{i}#0", block_id=f"{paper_id}:{i}", source="fixture",
                         representation="pdf", section="body", page_or_node="1", char_start=cursor,
                         char_end=cursor + len(text), text=text, chunk_index=0, block_type="paragraph"))
        cursor += len(text)
    return out


RELOCATION_TEXTS = [
    "Language models struggle to memorise knowledge that is only rarely\nmentioned in the training corpus.",
    "Their core idea is that",
    "We have highlighted the need for automated",
    "reference-free evaluation of RAG systems. In par-\nticular, we argue for faithfulness.",
]


@pytest.mark.unit
def test_relocation_finds_a_quote_cited_to_the_wrong_delivered_chunk():
    paper = Paper(paper_id="p", title="Example")
    chunks = _chunks("p", RELOCATION_TEXTS)
    quote = "struggle to memorise knowledge that is only rarely mentioned in the training corpus."
    candidate = {"value": quote, "evidence_span": quote, "chunk_id": "p:1#0"}        # wrong chunk cited
    for rule in ("strict_v1", "linebreak_hyphen_v1", "linebreak_hyphen_refs_v1"):
        assert verify_candidate("problem_statement", candidate, paper, chunks, chunks, rule).abstain_reason \
            == "quote_not_in_delivered_chunk"
    item = verify_candidate("problem_statement", candidate, paper, chunks, chunks, "quote_relocation_v1")
    assert item.final == "RETURNED"
    assert item.quote_location == {"kind": "relocated", "cited_chunk_id": "p:1#0", "chunk_ids": ["p:0#0"]}
    ref = item.source_refs[0]
    assert ref.chunk_id == "p:0#0" and RELOCATION_TEXTS[0][ref.char_start:ref.char_end] == item.evidence_span

    # Never found in a chunk the model was not given, nor when two other chunks hold it.
    assert verify_candidate("problem_statement", candidate, paper, chunks[1:], chunks,
                            "quote_relocation_v1").abstain_reason == "quote_not_in_delivered_chunk"
    twice = _chunks("p", RELOCATION_TEXTS[:2] + [RELOCATION_TEXTS[0]])
    item = verify_candidate("problem_statement", candidate, paper, twice, twice, "quote_relocation_v1")
    assert item.final == "ABSTAINED" and item.abstain_reason == "ambiguous_quote" and item.status == "AMBIGUOUS"
    # A delivered chunk whose text differs from the indexed source is not trusted.
    altered = [chunks[0].model_copy(update={"text": chunks[0].text + " "})] + chunks[1:]
    assert verify_candidate("problem_statement", candidate, paper, altered, chunks,
                            "quote_relocation_v1").abstain_reason == "quote_not_in_delivered_chunk"


@pytest.mark.unit
def test_relocation_accepts_a_quote_across_two_consecutive_delivered_chunks():
    paper = Paper(paper_id="p", title="Example")
    chunks = _chunks("p", RELOCATION_TEXTS)
    quote = "We have highlighted the need for automated reference-free evaluation of RAG systems. In particular"
    candidate = {"value": quote, "evidence_span": quote, "chunk_id": "p:3#0"}
    assert verify_candidate("method", candidate, paper, chunks, chunks,
                            "linebreak_hyphen_refs_v1").abstain_reason == "quote_not_in_delivered_chunk"
    item = verify_candidate("method", candidate, paper, chunks, chunks, "quote_relocation_v1")
    assert item.final == "RETURNED"
    assert item.quote_location["kind"] == "spans_two_chunks"
    first, second = item.source_refs
    assert (first.chunk_id, second.chunk_id) == ("p:2#0", "p:3#0")
    document = "".join(RELOCATION_TEXTS)
    assert document[first.char_start:first.char_end] == RELOCATION_TEXTS[2]
    assert document[second.char_start:second.char_end] == "reference-free evaluation of RAG systems. In par-\nticular"

    # Both halves must have been given to the model, and the chunks must be adjacent.
    assert verify_candidate("method", candidate, paper, [chunks[3]], chunks,
                            "quote_relocation_v1").abstain_reason == "quote_not_in_delivered_chunk"
    apart = _chunks("p", RELOCATION_TEXTS, gaps={3: 50})
    assert verify_candidate("method", candidate, paper, apart, apart,
                            "quote_relocation_v1").abstain_reason == "quote_not_in_delivered_chunk"
    # A changed word is still a changed word.
    edited = {**candidate, "value": quote.replace("We have", "We"), "evidence_span": quote.replace("We have", "We")}
    assert verify_candidate("method", edited, paper, chunks, chunks,
                            "quote_relocation_v1").abstain_reason == "quote_not_in_delivered_chunk"


@pytest.mark.unit
def test_column_fit_withholds_a_real_quote_that_does_not_answer_its_column():
    from pipeline.evidence.fit import fits_column
    paper = Paper(paper_id="p", title="Example", acquisition_status="FULL_TEXT", has_full_text=True,
                  representation_type="pdf", identity_validation={"passed": True}, content_validation={"passed": True})
    # Seen in eRAG: a code-release sentence verified as Future scope.
    text = "To facilitate research in this domain, we make the implementation publicly available."
    chunks = _chunks("p", [text])
    candidate = {"value": text, "evidence_span": text, "chunk_id": "p:0#0"}
    assert verify_candidate("future_scope", candidate, paper, chunks, chunks, "quote_relocation_v1").final == "RETURNED"
    item = verify_candidate("future_scope", candidate, paper, chunks, chunks, "column_fit_v1")
    assert item.final != "RETURNED" and item.abstain_reason == "off_topic_for_field"
    assert verify_candidate("objective", candidate, paper, chunks, chunks, "column_fit_v1").final == "RETURNED"
    # Seen in a review: a pointer to findings verified as Metrics; it still fits Key findings.
    pointer = "Results in Table 4 reveal three key findings."
    assert not fits_column("metrics", pointer) and fits_column("key_findings", pointer)
    # Each checked column, one fitting and one non-fitting sentence; open columns are never checked.
    cases = {
        "metrics": ("We report exact match and F1 on each benchmark.", "Our approach is shown in Figure 2."),
        "datasets": ("We evaluate on TriviaQA and HotpotQA.", "adult ↑ method single model ensemble"),
        "future_scope": ("In future work we plan to extend it to other languages.",
                         "We make the implementation publicly available."),
        "limitations": ("This makes it unsuitable for systems that use an API.", "We propose a new framework."),
        "results": ("It outperforms the baseline by 4.2 points.", "We describe the setup below."),
    }
    for field, (good, bad) in cases.items():
        assert fits_column(field, good) and not fits_column(field, bad), field
    assert fits_column("objective", "We propose a new framework.") and fits_column("method", "anything")

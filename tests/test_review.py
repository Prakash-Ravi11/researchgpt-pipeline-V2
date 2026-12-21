import io
import json

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.review import COLUMNS, build_review, cell_state, download_name, render_docx, render_markdown
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from shared.schemas import ExtractedPaper, FieldValue, Paper, SourceReference
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job

COL = {c.key: c for c in COLUMNS}


def _ref(paper_id, page="3", section="results"):
    return SourceReference(paper_id=paper_id, chunk_id=f"{paper_id}:1#0", block_id=f"{paper_id}:1",
                           source="fixture", representation="pdf", section=section, page_or_node=page,
                           char_start=0, char_end=10)


def _record(job_id, paper, created, *, status="COMPLETE", fields=None, error=None, field_set="comparison_v1"):
    result = None
    if status in ("COMPLETE", "PARTIAL"):
        result = ExtractedPaper(paper_id=paper["paper_id"], acquisition_status="FULL_TEXT", status=status,
                                fields=fields or {}).model_dump_json()
    return {"job_id": job_id, "status": status, "created_at": created, "error": error, "result_json": result,
            "request_json": json.dumps({"project_id": "p", "paper": paper, "retrieval": "hybrid",
                                        "field_set": field_set})}


def _verified(field, paper_id, text):
    return FieldValue(field=field, value=text, final="RETURNED", evidence_status="EXPLICIT", status="VERIFIED",
                      evidence_span=text, source_refs=[_ref(paper_id)], confidence=1, provenance_valid=True)


@pytest.mark.unit
def test_columns_match_the_agreed_comparison_table():
    assert [c.label for c in COLUMNS] == [
        "Journal details (DOI / year / citation)", "Problem statement", "Objective", "Research gap",
        "Methodology (algorithm, techniques)", "Features (focused)",
        "Results and discussion (performance metrics and values)", "Limitations", "Future scope"]
    assert COL["methodology"].fields == ["method", "datasets"]
    assert COL["results"].fields == ["results", "metrics", "key_findings"]


@pytest.mark.unit
def test_review_rows_cells_and_documents():
    a = {"paper_id": "doi:10.1/a", "title": "Paper A | pipes", "year": 2024, "venue": "J. Tests",
         "citationCount": 42, "selection": {"relevance_score": 0.81},
         "authors": [{"name": "Ada Lovelace"}, {"name": "Alan Turing"}], "externalIds": {"DOI": "10.1/a"}}
    b = {"paper_id": "arxiv:2401.00001", "title": "Paper B", "externalIds": {"ArXiv": "2401.00001"}}
    withheld = FieldValue(field="results", value=None, final="ABSTAINED", status="ABSTAINED",
                          abstain_reason="unsupported")
    records = [
        _record("old", a, "2026-01-01T00:00:00+00:00", status="FAILED", error="Timeout"),
        _record("b1", b, "2026-01-02T00:00:00+00:00", fields={"results": [withheld]}, field_set="baseline"),
        _record("new", a, "2026-01-03T00:00:00+00:00", fields={
            "results": [_verified("results", "doi:10.1/a", "Accuracy rose to 91.4% *overall*.")],
            "metrics": [_verified("metrics", "doi:10.1/a", "We report F1.")],
            "features": [_verified("features", "doi:10.1/a", "We focus on robustness.")]}),
        _record("c1", {"paper_id": "doi:10.1/c", "title": "Paper C"}, "2026-01-04T00:00:00+00:00",
                status="FAILED", error="ACQUISITION_FAILED"),
    ]
    review = build_review("p", records, topic="robust models")
    assert review.superseded_jobs == 1
    assert [p.job_id for p in review.papers] == ["b1", "new", "c1"]  # newest submission last
    b_row, a_row, c_row = review.papers
    assert (a_row.doi, a_row.citation_count, a_row.relevance_score) == ("10.1/a", 42, 0.81)
    assert cell_state(a_row, COL["results"]) == "verified"
    assert cell_state(b_row, COL["results"]) == "no_evidence"          # abstained, never shown
    assert cell_state(b_row, COL["features"]) == "not_in_field_set"    # baseline run has no features field
    assert cell_state(c_row, COL["objective"]) == "not_extracted"
    assert a_row.cell_states["results"] == "verified" and "journal" not in a_row.cell_states

    md = render_markdown(review)
    assert md.startswith("# Literature review: robust models")
    assert "J. Tests; 2024; DOI 10.1/a; cited by 42" in md
    assert "“Accuracy rose to 91.4% \\*overall\\*.” \\| “We report F1.”" in md   # results + metrics, one cell
    assert "- [2] Results: “Accuracy rose to 91.4% \\*overall\\*.” (p. 3, results)" in md
    assert "- [1] Not extracted for this run." in md
    assert "- [3] Not extracted." in md
    assert "unsupported" not in md
    assert "Paper A \\| pipes" in md
    assert "[2] Ada Lovelace and Alan Turing (2024) Paper A | pipes. J. Tests. https://doi.org/10.1/a" \
        in md.replace("\\", "")

    from docx import Document
    doc = Document(io.BytesIO(render_docx(review)))
    table = doc.tables[0]
    assert [c.text for c in table.rows[0].cells][2:5] == [
        "Journal details (DOI / year / citation)", "Problem statement", "Objective"]
    assert table.rows[2].cells[1].text == "Paper A | pipes"
    assert table.rows[2].cells[7].text == "“We focus on robustness.”"
    assert "We focus on robustness." in "\n".join(p.text for p in doc.paragraphs)
    assert download_name("my review/../x", "md") == "literature-review-my-review-..-x.md"


@pytest.mark.integration
def test_compare_endpoint_queues_comparison_jobs_and_fills_review(tmp_path):
    # Real parsing, chunking, Chroma and evidence gate; finder, encoder and LLM are doubles.
    document = fixture_document()

    class FixtureSource:
        def acquire(self, paper):
            return document

    class Finder:
        calls = []
        def find(self, query, limit, years, source="auto"):
            self.calls.append((query, limit, years, source))
            return [Paper.model_validate({"paper_id": "SYN", "title": "Fixture", "citationCount": 7,
                                          "selection": {"relevance_score": 0.9}})]

    seen = []
    def factory(req):
        seen.append((req.field_set, req.quote_matching, req.cut_off_output))
        return EvidencePipeline(FixtureSource(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()),
                                QuotedFixtureLLM(), retrieval=req.retrieval, field_set=req.field_set)

    finder = Finder()
    app = create_app(factory, job_db=tmp_path / "jobs.sqlite3", cors_origins=[], paper_finder=finder)
    with TestClient(app) as client:
        assert client.post("/api/projects/lit/compare", json={"query": "x", "start_year": 2020,
                                                              "end_year": 2010}).status_code == 422
        assert client.post("/api/projects/lit/compare", json={"query": "x", "limit": 21}).status_code == 422
        assert client.post("/api/projects/lit/compare", json={"query": "x", "source": "google"}).status_code == 422
        out = client.post("/api/projects/lit/compare", json={"query": "segmentation", "limit": 3,
                                                             "start_year": 2015, "end_year": 2026,
                                                             "retrieval": "table_aware_v1"})
        assert out.status_code == 202
        body = out.json()
        assert finder.calls == [("segmentation", 3, (2015, 2026), "auto")]   # arXiv, then OpenAlex, by default
        assert len(body["job_ids"]) == 1 and body["papers"][0]["paper_id"] == "SYN"
        assert wait_for_job(client, body["job_ids"][0])["status"] == "PARTIAL"
        assert seen == [("comparison_v1", "quote_relocation_v1", "keep_complete_fields")]   # compare uses the tolerant rules

        review = client.get("/api/projects/lit/review").json()
        assert review["topic"] == "segmentation"
        row = review["papers"][0]
        assert (row["field_set"], row["retrieval"], row["citation_count"]) == ("comparison_v1", "table_aware_v1", 7)
        assert "features" in row["fields"]
        assert any(v["status"] == "VERIFIED" for v in row["fields"]["results"])

        # hybrid_v2 is offered to topic comparison and reaches the queued run.
        out = client.post("/api/projects/v2/compare", json={"query": "segmentation", "limit": 1, "retrieval": "hybrid_v2"})
        assert out.status_code == 202
        job = wait_for_job(client, out.json()["job_ids"][0])
        assert job["status"] == "PARTIAL" and job["result"]["trace"]["retrieval"] == "hybrid_v2"
        assert "retrieval_exclusions" in job["result"]["trace"]

        md = client.get("/api/projects/lit/review/download", params={"format": "md"})
        assert md.status_code == 200 and md.text.startswith("# Literature review: segmentation")
        assert 'filename="literature-review-lit.md"' in md.headers["content-disposition"]
        docx = client.get("/api/projects/lit/review/download")
        assert docx.headers["content-type"].endswith("wordprocessingml.document") and docx.content[:2] == b"PK"
        assert client.get("/api/projects/lit/review/download", params={"format": "pdf"}).status_code == 422

        projects = {p["project_id"]: p for p in client.get("/api/projects").json()}
        assert projects["lit"]["jobs"] == 1 and projects["lit"]["partial"] == 1
        assert client.get("/api/projects/none/review").status_code == 404


@pytest.mark.integration
def test_compare_reports_discovery_failure(tmp_path):
    class Broken:
        def find(self, *args):
            raise ConnectionError("offline")
    client = TestClient(create_app(job_db=tmp_path / "jobs.sqlite3", cors_origins=[], paper_finder=Broken()))
    response = client.post("/api/projects/p/compare", json={"query": "x"})
    assert response.status_code == 502 and response.json()["detail"]["code"] == "ConnectionError"
    assert "backend terminal" in response.json()["detail"]["message"]


@pytest.mark.unit
def test_discovery_errors_have_actionable_messages():
    import requests
    from api.discovery import describe_discovery_error
    assert describe_discovery_error(requests.ConnectionError("dns"))["code"] == "network_unreachable"
    limited = describe_discovery_error(RuntimeError("Still rate-limited after all retries."))
    assert limited["code"] == "rate_limited" and "S2_API_KEY" in limited["message"]
    response = requests.Response()
    response.status_code, response.url = 429, "https://api.openalex.org/works?search=x"
    openalex = describe_discovery_error(requests.HTTPError(response=response))
    assert openalex["code"] == "rate_limited" and "OPENALEX_API_KEY" in openalex["message"]

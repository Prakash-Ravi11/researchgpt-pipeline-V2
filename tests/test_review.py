import io
import json

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.review import build_review, download_name, render_docx, render_markdown
from pipeline.retrieval.index import ChromaIndex
from pipeline.service import EvidencePipeline
from shared.schemas import ExtractedPaper, FieldValue, SourceReference
from tests.helpers import QuotedFixtureLLM, TinyEncoder, fixture_document
from tests.test_api import wait_for_job


def _ref(paper_id, page="3", section="results"):
    return SourceReference(paper_id=paper_id, chunk_id=f"{paper_id}:1#0", block_id=f"{paper_id}:1",
                           source="fixture", representation="pdf", section=section, page_or_node=page,
                           char_start=0, char_end=10)


def _record(job_id, paper, created, *, status="COMPLETE", fields=None, error=None):
    result = None
    if status in ("COMPLETE", "PARTIAL"):
        result = ExtractedPaper(paper_id=paper["paper_id"], acquisition_status="FULL_TEXT", status=status,
                                fields=fields or {}).model_dump_json()
    return {"job_id": job_id, "status": status, "created_at": created, "error": error, "result_json": result,
            "request_json": json.dumps({"project_id": "p", "paper": paper, "retrieval": "hybrid"})}


def _verified(field, paper_id, text):
    return FieldValue(field=field, value=text, final="RETURNED", evidence_status="EXPLICIT", status="VERIFIED",
                      evidence_span=text, source_refs=[_ref(paper_id)], confidence=1, provenance_valid=True)


@pytest.mark.unit
def test_review_keeps_newest_job_per_paper_and_only_verified_values():
    a = {"paper_id": "doi:10.1/a", "title": "Paper A | pipes", "year": 2024,
         "authors": [{"name": "Ada Lovelace"}, {"name": "Alan Turing"}], "externalIds": {"DOI": "10.1/a"}}
    b = {"paper_id": "arxiv:2401.00001", "title": "Paper B", "externalIds": {"ArXiv": "2401.00001"}}
    withheld = FieldValue(field="results", value=None, final="ABSTAINED", status="ABSTAINED",
                          abstain_reason="unsupported")
    records = [
        _record("old", a, "2026-01-01T00:00:00+00:00", status="FAILED", error="Timeout"),
        _record("b1", b, "2026-01-02T00:00:00+00:00", fields={"results": [withheld]}),
        _record("new", a, "2026-01-03T00:00:00+00:00",
                fields={"results": [_verified("results", "doi:10.1/a", "Accuracy rose to 91.4% *overall*.")]}),
        _record("c1", {"paper_id": "doi:10.1/c", "title": "Paper C"}, "2026-01-04T00:00:00+00:00",
                status="FAILED", error="ACQUISITION_FAILED"),
    ]
    review = build_review("p", records)
    assert review.superseded_jobs == 1
    assert [p.job_id for p in review.papers] == ["b1", "new", "c1"]  # newest submission last
    assert [p.ref for p in review.papers] == [1, 2, 3]
    assert set(review.fields) == set(review.papers[0].fields)
    assert review.papers[1].retrieval == "hybrid"

    md = render_markdown(review)
    assert "“Accuracy rose to 91.4% \\*overall\\*.” [2, p. 3, results]" in md
    assert "No verified evidence: [1]." in md                        # abstained value is not shown
    assert "[3]" not in md.split("## Problem statement")[1].split("## References")[0]  # failed: never read
    assert "| [3] | Paper C |  | failed (ACQUISITION\\_FAILED) |" in md
    assert "unsupported" not in md
    assert "Paper A \\| pipes" in md                                 # table cell escaped
    assert "[2] Ada Lovelace and Alan Turing (2024) Paper A | pipes. https://doi.org/10.1/a" in md.replace("\\", "")
    assert "[1] Unknown authors (n.d.) Paper B. arXiv:2401.00001" in md

    from docx import Document
    doc = Document(io.BytesIO(render_docx(review)))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "“Accuracy rose to 91.4% *overall*.” [2, p. 3, results]" in text
    assert "No verified evidence: [1]." in text
    assert doc.tables[0].rows[2].cells[1].text == "Paper A | pipes"
    assert download_name("my review/../x", "md") == "literature-review-my-review-..-x.md"


@pytest.mark.integration
def test_project_review_endpoints_with_fixture_pipeline(tmp_path):
    # Real parsing, chunking, Chroma and evidence gate; encoder and LLM are fixture doubles.
    document = fixture_document()

    class FixtureSource:
        def acquire(self, paper):
            return document

    def factory(req):
        return EvidencePipeline(FixtureSource(), ChromaIndex(req.project_id, tmp_path / "db", TinyEncoder()),
                                QuotedFixtureLLM())

    with TestClient(create_app(factory, job_db=tmp_path / "jobs.sqlite3", cors_origins=[])) as client:
        assert client.get("/api/projects").json() == []
        assert client.get("/api/projects/lit/review").status_code == 404
        job = client.post("/api/jobs", json={"project_id": "lit", "paper": {"paper_id": "SYN"}}).json()
        assert wait_for_job(client, job["job_id"])["status"] == "PARTIAL"
        client.post("/api/jobs", json={"project_id": "other", "paper": {"paper_id": "SYN"}})

        projects = {p["project_id"]: p for p in client.get("/api/projects").json()}
        assert projects["lit"]["jobs"] == 1 and projects["lit"]["partial"] == 1

        review = client.get("/api/projects/lit/review").json()
        assert [p["paper"]["paper_id"] for p in review["papers"]] == ["SYN"]
        returned = [v for v in review["papers"][0]["fields"]["results"] if v["status"] == "VERIFIED"]
        assert returned and returned[0]["source_refs"][0]["paper_id"] == "SYN"

        md = client.get("/api/projects/lit/review/download", params={"format": "md"})
        assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
        assert 'filename="literature-review-lit.md"' in md.headers["content-disposition"]
        assert returned[0]["value"].split()[0] in md.text

        docx = client.get("/api/projects/lit/review/download")
        assert docx.headers["content-type"].endswith("wordprocessingml.document")
        assert docx.content[:2] == b"PK"
        assert client.get("/api/projects/lit/review/download", params={"format": "pdf"}).status_code == 422

"""Project literature review: a paper-by-field table and downloadable documents.

The review is assembled from stored job results only. It never calls a model
and never paraphrases: every value shown is the verbatim, verified quotation
the evidence gate returned, with its source location. Fields without a
verified value are listed as such rather than filled in.
"""
from __future__ import annotations

import io
import json
import re
from datetime import datetime, timezone

from pydantic import BaseModel

from pipeline.extraction.prompt import FIELDS
from shared.schemas import ExtractedPaper, FieldValue, Paper

FIELD_LABELS = {
    "problem_statement": "Problem statement", "objective": "Objective", "research_gap": "Research gap",
    "method": "Method", "datasets": "Datasets", "metrics": "Metrics", "results": "Results",
    "limitations": "Limitations", "future_scope": "Future scope", "key_findings": "Key findings",
}
assert set(FIELD_LABELS) == set(FIELDS)


class ProjectSummary(BaseModel):
    project_id: str
    jobs: int
    queued: int
    running: int
    complete: int
    partial: int
    failed: int
    last_created_at: datetime


class ReviewPaper(BaseModel):
    ref: int
    job_id: str
    job_status: str
    job_error: str | None = None
    created_at: datetime
    paper: Paper
    retrieval: str
    extraction_status: str | None = None
    acquisition_status: str | None = None
    fields: dict[str, list[FieldValue]]


class Review(BaseModel):
    project_id: str
    generated_at: datetime
    fields: list[str]
    field_labels: dict[str, str]
    papers: list[ReviewPaper]
    superseded_jobs: int


def build_review(project_id: str, records: list[dict]) -> Review:
    """One row per paper: the newest job for each paper ID wins."""
    latest: dict[str, tuple[dict, dict]] = {}
    superseded = 0
    for record in records:  # oldest first, so later jobs replace earlier ones
        request = json.loads(record["request_json"])
        paper_id = Paper.model_validate(request["paper"]).paper_id
        if paper_id in latest:
            superseded += 1
            del latest[paper_id]  # re-insert to keep newest-submission order
        latest[paper_id] = (record, request)
    papers = []
    for ref, (record, request) in enumerate(latest.values(), 1):
        result = ExtractedPaper.model_validate_json(record["result_json"]) if record["result_json"] else None
        paper = Paper.model_validate(request["paper"])
        papers.append(ReviewPaper(
            ref=ref, job_id=record["job_id"], job_status=record["status"], job_error=record["error"],
            created_at=datetime.fromisoformat(record["created_at"]), paper=paper,
            retrieval=request.get("retrieval", "five_query"),
            extraction_status=result.status if result else None,
            acquisition_status=result.acquisition_status if result else None,
            fields={name: (result.fields.get(name, []) if result else []) for name in FIELDS}))
    return Review(project_id=project_id, generated_at=datetime.now(timezone.utc), fields=list(FIELDS),
                  field_labels=FIELD_LABELS, papers=papers, superseded_jobs=superseded)


EXTRACTED = ("COMPLETE", "PARTIAL", "ABSTAINED")


def was_extracted(p: ReviewPaper) -> bool:
    """Extraction ran; unextracted papers (failed or still queued) are never
    reported as having "no verified evidence"."""
    return p.job_status != "FAILED" and p.extraction_status in EXTRACTED


def verified(values: list[FieldValue]) -> list[FieldValue]:
    return [v for v in values if v.final == "RETURNED" and v.status == "VERIFIED" and v.value]


def _authors(paper: Paper) -> str:
    names = [str(a.get("name", "")).strip() for a in paper.authors if isinstance(a, dict) and a.get("name")]
    if not names:
        return "Unknown authors"
    if len(names) > 3:
        return names[0] + " et al."
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _identifier(paper: Paper) -> str:
    ids = paper.externalIds
    if ids.get("DOI"):
        return "https://doi.org/" + ids["DOI"]
    if ids.get("ArXiv"):
        return "arXiv:" + ids["ArXiv"]
    return paper.paper_id


def reference(p: ReviewPaper) -> str:
    paper = p.paper
    parts = [_authors(paper), f"({paper.year})" if paper.year else "(n.d.)", (paper.title or paper.paper_id) + "."]
    if paper.venue:
        parts.append(paper.venue + ".")
    parts.append(_identifier(paper))
    return " ".join(parts)


def location(value: FieldValue) -> str:
    if not value.source_refs:
        return ""
    ref = value.source_refs[0]
    bits = [f"p. {ref.page_or_node}" if ref.page_or_node.isdigit() else ref.page_or_node]
    if ref.section:
        bits.append(ref.section)
    return ", ".join(bits)


def _status_line(p: ReviewPaper) -> str:
    if p.job_status in ("QUEUED", "RUNNING"):
        return p.job_status.lower()
    if p.job_status == "FAILED":
        reason = p.job_error or p.extraction_status
        return "failed" + (f" ({reason})" if reason else "")
    return f"{p.extraction_status} ({p.acquisition_status})"


def _sections(review: Review):
    """(label, [(paper, value)], [papers without verified evidence]) per field."""
    for name in review.fields:
        found, missing = [], []
        for p in review.papers:
            if not was_extracted(p):
                continue
            values = verified(p.fields.get(name, []))
            if values:
                found.extend((p, v) for v in values)
            else:
                missing.append(p)
        yield review.field_labels[name], found, missing


NOTICE = ("This document is assembled automatically from verified extractions. Each entry is a "
          "verbatim quotation from the cited paper with its source location; nothing is "
          "paraphrased or synthesised. Fields with no verified evidence are listed as such. "
          "Papers whose text could not be acquired or processed appear only in the paper list.")


def render_markdown(review: Review) -> str:
    md = lambda s: re.sub(r"([\\`*_\[\]<>|])", r"\\\1", s)
    out = [f"# Literature review: {md(review.project_id)}", "",
           f"Generated {review.generated_at:%Y-%m-%d %H:%M} UTC from {len(review.papers)} papers.", "",
           f"_{NOTICE}_", "", "## Papers", "", "| # | Paper | Year | Status |", "| --- | --- | --- | --- |"]
    for p in review.papers:
        out.append(f"| [{p.ref}] | {md(p.paper.title or p.paper.paper_id)} | {p.paper.year or ''} | "
                   f"{md(_status_line(p))} |")
    for label, found, missing in _sections(review):
        out += ["", f"## {label}", ""]
        for p, v in found:
            where = location(v)
            out.append(f"- “{md(v.value)}” [{p.ref}" + (f", {md(where)}" if where else "") + "]")
        if missing:
            out.append(("" if not found else "\n") + "No verified evidence: "
                       + ", ".join(f"[{p.ref}]" for p in missing) + ".")
    out += ["", "## References", ""]
    out += [f"[{p.ref}] {md(reference(p))}  " for p in review.papers]
    return "\n".join(out).rstrip() + "\n"


def render_docx(review: Review) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_heading(f"Literature review: {review.project_id}", level=0)
    doc.add_paragraph(f"Generated {review.generated_at:%Y-%m-%d %H:%M} UTC from {len(review.papers)} papers.")
    notice = doc.add_paragraph().add_run(NOTICE)
    notice.italic, notice.font.size = True, Pt(9)

    doc.add_heading("Papers", level=1)
    table = doc.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, ("#", "Paper", "Year", "Status")):
        cell.text = text
    for p in review.papers:
        cells = table.add_row().cells
        for cell, text in zip(cells, (f"[{p.ref}]", p.paper.title or p.paper.paper_id,
                                      str(p.paper.year or ""), _status_line(p))):
            cell.text = text

    for label, found, missing in _sections(review):
        doc.add_heading(label, level=1)
        for p, v in found:
            where = location(v)
            para = doc.add_paragraph(style="List Bullet")
            para.add_run(f"“{v.value}” ")
            para.add_run(f"[{p.ref}" + (f", {where}" if where else "") + "]").bold = True
        if missing:
            doc.add_paragraph("No verified evidence: " + ", ".join(f"[{p.ref}]" for p in missing) + ".")

    doc.add_heading("References", level=1)
    for p in review.papers:
        doc.add_paragraph(f"[{p.ref}] {reference(p)}")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def download_name(project_id: str, extension: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", project_id).strip("-.") or "project"
    return f"literature-review-{slug[:80]}.{extension}"

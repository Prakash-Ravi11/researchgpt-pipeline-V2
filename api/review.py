"""Project literature review: a paper-by-column comparison table and documents.

The review is assembled from stored job results only. It never calls a model
and never paraphrases: every value shown is the verbatim, verified quotation
the evidence gate returned, with its source location. Cells without a
verified value say why: the paper was not extracted, its field set did not
include the field, or nothing passed verification.
"""
from __future__ import annotations

import io
import json
import re
from datetime import datetime, timezone

from pydantic import BaseModel

from pipeline.extraction.prompt import FIELD_SETS
from pipeline.reask import REASON_TEXT
from shared.schemas import ExtractedPaper, FieldValue, Paper

ALL_FIELDS = FIELD_SETS["comparison_v1"]
FIELD_LABELS = {
    "problem_statement": "Problem statement", "objective": "Objective", "research_gap": "Research gap",
    "method": "Method", "datasets": "Datasets", "metrics": "Metrics", "results": "Results",
    "limitations": "Limitations", "future_scope": "Future scope", "key_findings": "Key findings",
    "features": "Features (focused)",
}
assert set(FIELD_LABELS) == set(ALL_FIELDS)


class ReviewColumn(BaseModel):
    key: str
    label: str
    fields: list[str]  # extracted fields shown in this column, in display order; [] = paper metadata


# The comparison table agreed with the user. Datasets fold into Methodology;
# metrics and key findings fold into Results and discussion.
COLUMNS = [
    ReviewColumn(key="journal", label="Journal details (DOI / year / citation)", fields=[]),
    ReviewColumn(key="problem_statement", label="Problem statement", fields=["problem_statement"]),
    ReviewColumn(key="objective", label="Objective", fields=["objective"]),
    ReviewColumn(key="research_gap", label="Research gap", fields=["research_gap"]),
    ReviewColumn(key="methodology", label="Methodology (algorithm, techniques)", fields=["method", "datasets"]),
    ReviewColumn(key="features", label="Features (focused)", fields=["features"]),
    ReviewColumn(key="results", label="Results and discussion (performance metrics and values)",
                 fields=["results", "metrics", "key_findings"]),
    ReviewColumn(key="limitations", label="Limitations", fields=["limitations"]),
    ReviewColumn(key="future_scope", label="Future scope", fields=["future_scope"]),
]
assert {f for c in COLUMNS for f in c.fields} == set(ALL_FIELDS)


class CancelResponse(BaseModel):
    project_id: str
    cancelled: int


class RetryResponse(BaseModel):
    project_id: str
    job_ids: list[str]
    skipped_uploads: int = 0     # uploaded documents are not kept after a job, so cannot be rerun
    not_queued: int = 0          # queue full


class ProjectSummary(BaseModel):
    project_id: str
    jobs: int
    papers: int = 0          # distinct paper IDs; jobs also counts retries and re-runs
    queued: int
    running: int
    complete: int
    partial: int
    failed: int
    waiting: int = 0         # prepared, waiting for the Kaggle notebook's answers
    last_created_at: datetime


class DeleteProjectResponse(BaseModel):
    project_id: str
    jobs_deleted: int
    searches_deleted: int
    index_deleted: bool


class ReviewPaper(BaseModel):
    ref: int
    job_id: str
    job_status: str
    job_stage: str | None = None          # pipeline step while RUNNING
    job_started_at: datetime | None = None
    job_stage_at: datetime | None = None
    job_error: str | None = None
    created_at: datetime
    paper: Paper
    doi: str | None = None
    citation_count: int | None = None
    citation: str
    relevance_score: float | None = None
    retrieval: str
    field_set: str
    extraction_status: str | None = None
    acquisition_status: str | None = None
    fields: dict[str, list[FieldValue]]
    # Column key -> verified | no_evidence | not_in_field_set | not_extracted | pending | reasking
    cell_states: dict[str, str] = {}
    # A re-ask of some fields that has not finished (QUEUED, RUNNING) or that failed;
    # the row keeps showing the last finished result meanwhile.
    reask_job_id: str | None = None
    reask_status: str | None = None
    reask_stage: str | None = None
    reask_fields: list[str] = []
    # Outcome of the re-ask that produced this result: field -> verified | still_unverified,
    # or one reason when it changed nothing (e.g. model_call_failed).
    reask_outcome: dict[str, str] | str | None = None


class Review(BaseModel):
    project_id: str
    topic: str | None = None
    generated_at: datetime
    columns: list[ReviewColumn]
    field_labels: dict[str, str]
    papers: list[ReviewPaper]
    superseded_jobs: int
    # abstain_reason -> why a value was withheld, in words.
    reason_labels: dict[str, str] = {}


def _when(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


FINISHED = ("COMPLETE", "PARTIAL")
# Not finished yet: in the queue, running, or waiting for the Kaggle notebook.
UNFINISHED = ("QUEUED", "RUNNING", "WAITING_KAGGLE")


def current_records(records: list[dict]) -> dict[str, dict]:
    """Per paper ID: the job the table shows ("record", "request") and a newer
    re-ask that has not finished or failed ("reask", else None).

    The newest job wins, except that a re-ask of some fields replaces the row
    only once it finishes, and keeps the paper's place in the table."""
    current: dict[str, dict] = {}
    for record in records:  # oldest first, so later jobs replace earlier ones
        request = json.loads(record["request_json"])
        paper_id = Paper.model_validate(request["paper"]).paper_id
        entry = current.get(paper_id)
        if request.get("reask") and entry is not None:
            if record["status"] in FINISHED and record["result_json"]:
                entry.update(record=record, request=request, reask=None)
            else:
                entry["reask"] = record
            continue
        current.pop(paper_id, None)  # re-insert to keep newest-submission order
        current[paper_id] = {"record": record, "request": request, "reask": None}
    return current


def build_review(project_id: str, records: list[dict], topic: str | None = None) -> Review:
    """One row per paper: the newest job for each paper ID wins (see current_records)."""
    current = current_records(records)
    superseded = len(records) - len(current)
    papers = []
    for ref, entry in enumerate(current.values(), 1):
        record, request, pending = entry["record"], entry["request"], entry["reask"]
        result = ExtractedPaper.model_validate_json(record["result_json"]) if record["result_json"] else None
        paper = Paper.model_validate(request["paper"])
        extra = paper.model_extra or {}
        count = extra.get("citationCount")
        selection = extra.get("selection") if isinstance(extra.get("selection"), dict) else {}
        papers.append(ReviewPaper(
            ref=ref, job_id=record["job_id"], job_status=record["status"], job_error=record["error"],
            job_stage=record.get("stage"), job_started_at=_when(record.get("started_at")),
            job_stage_at=_when(record.get("stage_at")),
            created_at=datetime.fromisoformat(record["created_at"]), paper=paper,
            doi=paper.externalIds.get("DOI"), citation_count=count if isinstance(count, int) else None,
            citation=citation(paper), relevance_score=selection.get("relevance_score"),
            retrieval=request.get("retrieval", "five_query"), field_set=request.get("field_set", "baseline"),
            extraction_status=result.status if result else None,
            acquisition_status=result.acquisition_status if result else None,
            fields=dict(result.fields) if result else {},
            reask_job_id=pending["job_id"] if pending else None,
            reask_status=pending["status"] if pending else None,
            reask_stage=pending.get("stage") if pending else None,
            reask_fields=json.loads(pending["request_json"])["reask"]["fields"] if pending else [],
            reask_outcome=((result.trace.get("reask") or {}).get("outcome") if result else None)))
    for p in papers:
        p.cell_states = {c.key: cell_state(p, c) for c in COLUMNS if c.fields}
    return Review(project_id=project_id, topic=topic, generated_at=datetime.now(timezone.utc), columns=COLUMNS,
                  field_labels=FIELD_LABELS, papers=papers, superseded_jobs=superseded,
                  reason_labels=REASON_TEXT)


EXTRACTED = ("COMPLETE", "PARTIAL", "ABSTAINED")


def was_extracted(p: ReviewPaper) -> bool:
    """Extraction ran; unextracted papers (failed or still queued) are never
    reported as having "no verified evidence"."""
    return p.job_status != "FAILED" and p.extraction_status in EXTRACTED


def verified(values: list[FieldValue]) -> list[FieldValue]:
    return [v for v in values if v.final == "RETURNED" and v.status == "VERIFIED" and v.value]


def column_values(p: ReviewPaper, column: ReviewColumn) -> list[FieldValue]:
    return [v for f in column.fields for v in verified(p.fields.get(f, []))]


def cell_state(p: ReviewPaper, column: ReviewColumn) -> str:
    """verified | no_evidence | not_in_field_set | not_extracted | pending | reasking"""
    if p.job_status in UNFINISHED:
        return "pending"
    if p.reask_status in UNFINISHED and set(column.fields) & set(p.reask_fields):
        return "reasking"
    if not was_extracted(p):
        return "not_extracted"
    if column_values(p, column):
        return "verified"
    if not any(f in FIELD_SETS.get(p.field_set, ()) for f in column.fields):
        return "not_in_field_set"
    return "no_evidence"


CELL_TEXT = {"no_evidence": "No verified evidence", "not_in_field_set": "Not extracted for this run",
             "not_extracted": "Not extracted", "pending": "Pending", "reasking": "Asking again"}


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


def citation(paper: Paper) -> str:
    parts = [_authors(paper), f"({paper.year})" if paper.year else "(n.d.)", (paper.title or paper.paper_id) + "."]
    if paper.venue:
        parts.append(paper.venue + ".")
    parts.append(_identifier(paper))
    return " ".join(parts)


def journal_details(p: ReviewPaper) -> str:
    bits = [p.paper.venue or "Venue unknown", str(p.paper.year) if p.paper.year else "n.d."]
    bits.append("DOI " + p.doi if p.doi else _identifier(p.paper))
    if p.citation_count is not None:
        bits.append(f"cited by {p.citation_count}")
    return "; ".join(bits)


def location(value: FieldValue) -> str:
    if not value.source_refs:
        return ""
    ref = value.source_refs[0]
    bits = [f"p. {ref.page_or_node}" if ref.page_or_node.isdigit() else ref.page_or_node]
    if ref.section:
        bits.append(ref.section)
    return ", ".join(bits)


def _status_line(p: ReviewPaper) -> str:
    if p.job_status == "RUNNING" and p.job_stage:
        return f"running ({p.job_stage})"
    if p.job_status == "WAITING_KAGGLE":
        return "waiting for Kaggle"
    if p.job_status in ("QUEUED", "RUNNING"):
        return p.job_status.lower()
    if p.job_status == "FAILED":
        reason = p.job_error or p.extraction_status
        return "failed" + (f" ({reason})" if reason else "")
    return f"{p.extraction_status} ({p.acquisition_status})"


def _cell_text(p: ReviewPaper, column: ReviewColumn) -> str:
    if column.key == "journal":
        return journal_details(p)
    values = column_values(p, column)
    if values:
        return " | ".join(f"“{v.value}”" for v in values)
    return CELL_TEXT[cell_state(p, column)]


NOTICE = ("This document is assembled automatically from verified extractions. Each entry is a "
          "verbatim quotation from the cited paper with its source location; nothing is "
          "paraphrased or synthesised. Cells without a quotation state why. Papers whose text "
          "could not be acquired or processed are marked “Not extracted”.")


def _title(review: Review) -> str:
    return f"Literature review: {review.topic or review.project_id}"


def render_markdown(review: Review) -> str:
    md = lambda s: re.sub(r"([\\`*_\[\]<>|])", r"\\\1", s).replace("\n", " ")
    out = [f"# {md(_title(review))}", "",
           f"Project {md(review.project_id)}. Generated {review.generated_at:%Y-%m-%d %H:%M} UTC from "
           f"{len(review.papers)} papers.", "", f"_{NOTICE}_", "", "## Comparison table", "",
           "| # | Paper | " + " | ".join(md(c.label) for c in review.columns) + " | Status |",
           "| --- | --- | " + " | ".join("---" for _ in review.columns) + " | --- |"]
    for p in review.papers:
        cells = [md(_cell_text(p, c)) for c in review.columns]
        out.append(f"| [{p.ref}] | {md(p.paper.title or p.paper.paper_id)} | " + " | ".join(cells)
                   + f" | {md(_status_line(p))} |")
    out += ["", "## Evidence by column"]
    for column in review.columns:
        if column.key == "journal":
            continue
        out += ["", f"### {md(column.label)}", ""]
        for p in review.papers:
            values = column_values(p, column)
            if not values:
                out.append(f"- [{p.ref}] {CELL_TEXT[cell_state(p, column)]}.")
            for v in values:
                where = location(v)
                out.append(f"- [{p.ref}] {md(review.field_labels[v.field])}: “{md(v.value)}”"
                           + (f" ({md(where)})" if where else ""))
    out += ["", "## References", ""]
    out += [f"[{p.ref}] {md(p.citation)}  " for p in review.papers]
    return "\n".join(out).rstrip() + "\n"


def render_docx(review: Review) -> bytes:
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm, Pt

    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Cm(1.5))

    doc.add_heading(_title(review), level=0)
    doc.add_paragraph(f"Project {review.project_id}. Generated {review.generated_at:%Y-%m-%d %H:%M} UTC "
                      f"from {len(review.papers)} papers.")
    notice = doc.add_paragraph().add_run(NOTICE)
    notice.italic, notice.font.size = True, Pt(9)

    doc.add_heading("Comparison table", level=1)
    headers = ["#", "Paper"] + [c.label for c in review.columns] + ["Status"]
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, headers):
        cell.text = text
    for p in review.papers:
        texts = [f"[{p.ref}]", p.paper.title or p.paper.paper_id] + [_cell_text(p, c) for c in review.columns] \
            + [_status_line(p)]
        for cell, text in zip(table.add_row().cells, texts):
            cell.text = text
    for row in table.rows:
        for cell in row.cells:
            for para in cell.paragraphs:
                for run in para.runs:
                    run.font.size = Pt(7)

    doc.add_heading("Evidence by column", level=1)
    for column in review.columns:
        if column.key == "journal":
            continue
        doc.add_heading(column.label, level=2)
        for p in review.papers:
            values = column_values(p, column)
            if not values:
                doc.add_paragraph(f"[{p.ref}] {CELL_TEXT[cell_state(p, column)]}.", style="List Bullet")
            for v in values:
                para = doc.add_paragraph(style="List Bullet")
                para.add_run(f"[{p.ref}] {review.field_labels[v.field]}: ").bold = True
                para.add_run(f"“{v.value}”")
                where = location(v)
                if where:
                    para.add_run(f" ({where})").italic = True

    doc.add_heading("References", level=1)
    for p in review.papers:
        doc.add_paragraph(f"[{p.ref}] {p.citation}")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def download_name(project_id: str, extension: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", project_id).strip("-.") or "project"
    return f"literature-review-{slug[:80]}.{extension}"

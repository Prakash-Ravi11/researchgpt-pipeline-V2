"""The batch tests use synthetic abstracts and explicit encoder/model doubles."""
import hashlib
import re
import subprocess
import sys

import pytest
import requests
from pydantic import ValidationError

from pipeline import service
from pipeline.extraction.prompt import FIELDS
from pipeline.parsing.documents import process
from pipeline.retrieval.index import ChromaIndex
from research.scripts import six_paper
from shared.interfaces import AcquiredDocument
from shared.schemas import ExtractedPaper, LLMResponse, Paper
from tests.helpers import TinyEncoder


def abstract_document(paper, _, provenance):
    record = Paper(paper_id=paper.paper_id, title=paper.title, acquisition_status="ABSTRACT_ONLY",
                   representation_type="abstract", pdf_source="synthetic_fixture",
                   abstract=f"We propose a method for document analysis in this fixture {paper.paper_id}.")
    provenance.update(source="synthetic_fixture", representation="abstract",
                      abstract_sha256=hashlib.sha256(record.abstract.encode()).hexdigest())
    return AcquiredDocument(record, None)


def start_run(tmp_path, index_class=ChromaIndex, *, run_id="fixture-run"):
    corpus, papers = six_paper.load_corpus()
    output = tmp_path / "output"
    (output / "checkpoints").mkdir(parents=True)
    manifest = {"run_id": run_id, "input_manifest_sha256": six_paper.json_digest(corpus),
                "papers": [], "state": "running", "encoder": {"device": "cpu"}}
    index = index_class("six", tmp_path / "six-chroma", TinyEncoder())
    return papers, output, manifest, index


class TestSelector:
    __test__ = False

    def complete(self, system, user):
        first_span = re.search(r"^\[(span:[^\]]+)\]", user, re.M).group(1)
        values = {field: [] for field in FIELDS}
        values["method"] = [{"evidence_id": first_span}]
        values["datasets"] = [{"evidence_id": first_span}]
        values["key_findings"] = [{"evidence_id": "span:other-paper:1#0@0:9"}]
        return LLMResponse(provider="test-double", model="test-selector", latency_ms=0, content=values)


def test_corpus_is_exact_and_in_fixed_order(tmp_path):
    corpus, papers = six_paper.load_corpus()
    assert len({p.paper_id for p in papers}) == 6
    assert [p.paper_id[:8] for p in papers] == [
        "2009dbb5", "ef1e4a16", "0549e2e9", "c1e75f6f", "18ded60e", "f3b06a91",
    ]
    bad = tmp_path / "bad.json"
    for entries in (corpus["papers"][:-1], list(reversed(corpus["papers"])),
                    [corpus["papers"][0]] * 6):
        six_paper.write_json(bad, {**corpus, "papers": entries})
        with pytest.raises(ValueError, match="ordered|order"):
            six_paper.load_corpus(bad)


def test_failures_and_checkpoints_are_preserved_in_order(tmp_path, monkeypatch):
    class FailingIndex(ChromaIndex):
        def replace_paper(self, paper_id, chunks):
            if paper_id == six_paper.EXPECTED_IDS[2]:
                raise OSError("fixture index failure")
            super().replace_paper(paper_id, chunks)

    papers, output, manifest, index = start_run(tmp_path, FailingIndex)
    events = []

    def acquire(paper, source, provenance):
        position = len(events)
        assert len(list((output / "checkpoints").glob("*.json"))) == position
        events.append(paper.paper_id)
        if position == 0:
            raise ConnectionError("fixture acquisition failure")
        return abstract_document(paper, source, provenance)

    def parse(document, profile):
        if document.paper.paper_id == six_paper.EXPECTED_IDS[1]:
            raise ValueError("fixture parse failure")
        return process(document, profile)

    class TimeoutSelector(TestSelector):
        def complete(self, system, user):
            if six_paper.EXPECTED_IDS[3] in user:
                raise requests.ReadTimeout("fixture extraction timeout")
            return super().complete(system, user)

    monkeypatch.setattr(service, "process", parse)
    assert six_paper.run_batch(papers, output, manifest, None, index, TimeoutSelector(),
                               acquire_document=acquire)
    records = six_paper.read_json(output / "evidence_results.json")
    results = [ExtractedPaper.model_validate(record) for record in records]
    assert events == list(six_paper.EXPECTED_IDS) == [result.paper_id for result in results]
    assert [result.status for result in results[:4]] == [
        "ACQUISITION_FAILED", "PARSING_FAILED", "INDEXING_FAILED", "EXTRACTION_FAILED",
    ]
    assert [result.errors[0]["stage"] for result in results[:4]] == [
        "acquisition", "parsing", "indexing", "extraction",
    ]
    assert results[3].errors[0]["code"] == "ReadTimeout"
    assert [row["chunk_count"] for row in manifest["papers"]] == [0, 0, 0, 1, 1, 1]
    assert results[4].fields["method"][0].status == "VERIFIED"
    assert results[4].fields["datasets"][0].abstain_reason == "no_validated_full_text"
    assert results[4].fields["key_findings"][0].final == "ABSTAINED"
    assert results[4].fields["key_findings"][0].source_refs == []
    forged = results[4].model_dump()
    forged["fields"]["method"][0]["source_refs"][0]["paper_id"] = results[5].paper_id
    with pytest.raises(ValidationError, match="cross-paper"):
        ExtractedPaper.model_validate(forged)


def stop_after_first_checkpoint(papers, output, manifest, index, zero_chunks):
    def acquire(paper, source, provenance):
        if paper.paper_id == six_paper.EXPECTED_IDS[1]:
            raise KeyboardInterrupt
        if zero_chunks:
            raise ConnectionError("fixture acquisition failure")
        return abstract_document(paper, source, provenance)

    with pytest.raises(KeyboardInterrupt):
        six_paper.run_batch(papers, output, manifest, None, index, TestSelector(), acquire_document=acquire)


@pytest.mark.parametrize("zero_chunks", [False, True], ids=["indexed", "zero-chunk-failure"])
def test_interruption_preserves_completed_paper(tmp_path, zero_chunks):
    papers, output, manifest, index = start_run(tmp_path)
    stop_after_first_checkpoint(papers, output, manifest, index, zero_chunks)
    saved = six_paper.read_json(output / "manifest.json")
    assert saved["state"] == "running"
    checkpoint, = saved["papers"]
    payload = six_paper.read_json(output / checkpoint["checkpoint"])
    assert payload["paper_id"] == payload["result"]["paper_id"] == papers[0].paper_id
    assert payload["run_id"] == saved["run_id"]
    assert payload["input_manifest_sha256"] == saved["input_manifest_sha256"]
    assert payload["source_fingerprint"] == checkpoint["source_fingerprint"]
    assert six_paper.json_digest(payload) == checkpoint["checkpoint_sha256"]
    assert not (output / "evidence_results.json").exists()
    assert index.collection.count() == (0 if zero_chunks else 1)
    checkpoint_path = output / checkpoint["checkpoint"]
    before = checkpoint_path.read_bytes()
    remaining = []

    def resume_acquire(paper, source, provenance):
        remaining.append(paper.paper_id)
        return abstract_document(paper, source, provenance)

    assert six_paper.run_batch(papers, output, saved, None, index, TestSelector(),
                               acquire_document=resume_acquire, resume=True)
    assert remaining == list(six_paper.EXPECTED_IDS[1:])
    assert checkpoint_path.read_bytes() == before
    assert index.collection.count() == (5 if zero_chunks else 6)
    if zero_chunks:
        assert six_paper.read_json(output / "evidence_results.json")[0]["status"] == "ACQUISITION_FAILED"


@pytest.mark.parametrize(("conflict", "zero_chunks", "error"), [
    ("foreign-run", False, "run ID mismatch"),
    ("foreign-run", True, "run ID mismatch"),
    ("source-hash", False, "source fingerprint mismatch"),
    ("source-hash", True, "source fingerprint mismatch"),
    ("representation", False, "source fingerprint mismatch"),
    ("paper-id", False, "paper identity differs"),
    ("input-manifest", False, "input manifest mismatch"),
    ("result-payload", False, "payload differs"),
])
def test_resume_rejects_conflicting_checkpoint_without_mutating_manifest(tmp_path, conflict, zero_chunks, error):
    papers, output, manifest, index = start_run(tmp_path)
    stop_after_first_checkpoint(papers, output, manifest, index, zero_chunks)
    manifest_path = output / "manifest.json"
    original_manifest = manifest_path.read_bytes()
    saved = six_paper.read_json(manifest_path)
    path = output / saved["papers"][0]["checkpoint"]
    checkpoint = six_paper.read_json(path)

    if conflict == "foreign-run":
        other_papers, other_output, other_manifest, other_index = start_run(tmp_path / "other", run_id="other")
        stop_after_first_checkpoint(other_papers, other_output, other_manifest, other_index, zero_chunks)
        checkpoint = six_paper.read_json(other_output / other_manifest["papers"][0]["checkpoint"])
        assert checkpoint["source_fingerprint"] == saved["papers"][0]["source_fingerprint"]
    elif conflict in ("source-hash", "representation"):
        provenance = checkpoint["paper"]["provenance"]
        if conflict == "source-hash":
            provenance["document_sha256" if zero_chunks else "abstract_sha256"] = "a" * 64
        else:
            provenance["representation"] = "pdf"
        checkpoint["source_fingerprint"] = six_paper.source_fingerprint(checkpoint["paper"])
    elif conflict == "paper-id":
        checkpoint["paper_id"] = papers[1].paper_id
    elif conflict == "input-manifest":
        checkpoint["input_manifest_sha256"] = "a" * 64
    else:
        checkpoint["result"]["trace"]["acquisition"]["document_sha256"] = "a" * 64
    six_paper.write_json(path, checkpoint)

    def unexpected_acquisition(*args):
        pytest.fail("resume started a new paper before rejecting the checkpoint")

    with pytest.raises(ValueError, match=error):
        six_paper.run_batch(papers, output, saved, None, index, TestSelector(),
                           acquire_document=unexpected_acquisition, resume=True)
    assert manifest_path.read_bytes() == original_manifest
    assert saved == six_paper.read_json(manifest_path)
    assert not (output / "evidence_results.json").exists()
    assert index.collection.count() == (0 if zero_chunks else 1)


@pytest.mark.parametrize("published", [False, True], ids=["manifest-only", "checkpoint-published"])
def test_resume_recovers_interruption_between_checkpoint_writes(tmp_path, monkeypatch, published):
    papers, output, manifest, index = start_run(tmp_path)
    write_json = six_paper.write_json

    def interrupt_publish(path, value):
        if path.parent.name == "checkpoints":
            if published:
                write_json(path, value)
            raise KeyboardInterrupt
        write_json(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(six_paper, "write_json", interrupt_publish)
        with pytest.raises(KeyboardInterrupt):
            six_paper.run_batch(papers, output, manifest, None, index, TestSelector(),
                                acquire_document=abstract_document)

    saved = six_paper.read_json(output / "manifest.json")
    assert saved["papers"] == []
    assert saved["pending_checkpoint"]["paper_id"] == papers[0].paper_id
    path = output / saved["pending_checkpoint"]["checkpoint"]
    assert path.exists() is published
    remaining = []

    def acquire(paper, source, provenance):
        remaining.append(paper.paper_id)
        return abstract_document(paper, source, provenance)

    assert six_paper.run_batch(papers, output, saved, None, index, TestSelector(),
                               acquire_document=acquire, resume=True)
    assert remaining == list(six_paper.EXPECTED_IDS[int(published):])
    assert "pending_checkpoint" not in six_paper.read_json(output / "manifest.json")
    assert index.collection.count() == 6


def test_resume_cli_rejects_changed_approved_input_manifest(tmp_path, monkeypatch):
    papers, output, manifest, index = start_run(tmp_path)
    stop_after_first_checkpoint(papers, output, manifest, index, zero_chunks=False)
    path = output / "manifest.json"
    original = path.read_bytes()
    corpus, _ = six_paper.load_corpus()
    corpus["papers"][0]["title"] = "Edited after run start"
    monkeypatch.setattr(six_paper, "load_corpus", lambda: (corpus, papers))
    monkeypatch.setattr(six_paper, "run_locations", lambda run_id: (output, tmp_path / "six-chroma"))
    monkeypatch.setattr(sys, "argv", ["six_paper", "--run-id", manifest["run_id"], "--resume"])

    with pytest.raises(ValueError, match="original run ID and approved input manifest"):
        six_paper.main()
    assert path.read_bytes() == original


def test_persistence_across_processes_and_project_isolation(tmp_path):
    papers, output, manifest, index = start_run(tmp_path)
    control = ChromaIndex("existing-project", tmp_path / "existing-chroma", TinyEncoder())
    sample = abstract_document(papers[0], None, {})
    _, first_chunks = process(sample, "semantic_v1")
    control.replace_paper(papers[0].paper_id, first_chunks)
    before = (tmp_path / "existing-chroma" / "chroma.sqlite3").read_bytes()

    assert six_paper.run_batch(papers, output, manifest, None, index, TestSelector(),
                               acquire_document=abstract_document)
    assert (tmp_path / "existing-chroma" / "chroma.sqlite3").read_bytes() == before
    assert index.all_chunks(papers[0].paper_id) == first_chunks
    assert control.all_chunks(papers[0].paper_id) == first_chunks
    assert control.all_chunks(papers[1].paper_id) == []
    index.replace_paper(papers[0].paper_id, first_chunks)
    assert index.collection.count() == 6
    assert process(sample, "semantic_v1")[1] == first_chunks
    assert first_chunks[0].source == "synthetic_fixture"
    assert first_chunks[0].text == sample.paper.abstract
    assert first_chunks[0].char_end - first_chunks[0].char_start == len(first_chunks[0].text)

    subprocess.run([sys.executable, "-B", "-c", """
from pathlib import Path
import sys
from research.scripts.six_paper import read_json, verify_index
from shared.schemas import ExtractedPaper
from pipeline.retrieval.index import ChromaIndex
from tests.helpers import TinyEncoder

root = Path(sys.argv[1])
output = root / "output"
manifest = read_json(output / "manifest.json")
records = [ExtractedPaper.model_validate(p) for p in read_json(output / "evidence_results.json")]
index = ChromaIndex("six", root / "six-chroma", TinyEncoder())
verified = verify_index(index, manifest, records)
assert verified["searched_nonempty_papers"] == verified["total_chunks"] == 6
""", str(tmp_path)], check=True, cwd=six_paper.ROOT)


def test_source_version_comes_from_current_document():
    paper = Paper(paper_id=six_paper.EXPECTED_IDS[2], representation_type="jats_xml")
    xml = (b'<article><front><article-meta><article-version>2</article-version>'
           b'</article-meta></front></article>')
    assert six_paper.source_version(AcquiredDocument(paper, xml)) == "2"
    assert six_paper.source_version(AcquiredDocument(paper, None)) is None

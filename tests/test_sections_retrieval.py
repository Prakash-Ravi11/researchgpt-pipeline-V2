"""sections_v1 retrieval: headings re-read in source order, one ranked list per
column with a section preference, columns taking turns. Synthetic chunks and a
deterministic test encoder only; not evidence of retrieval quality on real papers."""
import pytest

from pipeline.extraction.prompt import FIELD_SETS
from pipeline.retrieval.index import ChromaIndex
from pipeline.retrieval.retrievers import SectionsRetriever, infer_sections
from shared.schemas import Chunk
from tests.helpers import TinyEncoder

TEXTS = [
    ("Ragas: Automated Evaluation of Retrieval Augmented", "paragraph"),
    ("Abstract", "heading"),
    ("We introduce a framework for reference-free evaluation of retrieval augmented generation.", "paragraph"),
    ("1 Introduction", "paragraph"),
    ("Existing approaches struggle because human annotations are expensive and slow to collect.", "paragraph"),
    ("2 Evaluating retrievers in RAG", "paragraph"),
    ("Our method approach scores each retrieved document with the downstream model output.", "paragraph"),
    ("3 EXPERIMENTS 3.1 Setup", "paragraph"),
    ("We use the KILT benchmark dataset and evaluation data from Natural Questions.", "paragraph"),
    ("3.2 Main Findings", "paragraph"),
    ("Results show the approach outperforms baselines with a Kendall correlation of 0.49.", "paragraph"),
    ("We then obtain embeddings for all questions us-", "paragraph"),
    ("4 Conclusion", "paragraph"),
    ("In future work we plan to extend the evaluation to longer documents.", "paragraph"),
    ("References", "heading"),
    ("2019. Latent retrieval for weakly supervised open domain question answering.", "heading"),
    ("Kenton Lee, Ming-Wei Chang, and Kristina Toutanova. 2019. In Proceedings of ACL, pages 6086-6096.", "paragraph"),
    ("A Examples from WikiEval", "paragraph"),
]


def chunks(paper_id="P"):
    out, start = [], 0
    for i, (text, kind) in enumerate(TEXTS):
        out.append(Chunk(paper_id=paper_id, chunk_id=f"{paper_id}:{i}#0", block_id=f"{paper_id}:{i}", source="fixture",
                         representation="pdf", section="abstract" if 1 <= i < 14 else "references" if i == 14 else None,
                         page_or_node="1", char_start=start, char_end=start + len(text), text=text,
                         block_type=kind, chunk_index=i))
        start += len(text) + 1
    return out


@pytest.mark.unit
def test_headings_are_re_read_in_source_order():
    sections = infer_sections(chunks())
    by_text = {text: sections[f"P:{i}#0"] for i, (text, _) in enumerate(TEXTS)}
    assert by_text["Ragas: Automated Evaluation of Retrieval Augmented"] == "front_matter"
    assert by_text["We introduce a framework for reference-free evaluation of retrieval augmented generation."] == "abstract"
    assert by_text["Existing approaches struggle because human annotations are expensive and slow to collect."] \
        == "introduction_related_work"
    assert by_text["Our method approach scores each retrieved document with the downstream model output."] == "method"
    assert by_text["We use the KILT benchmark dataset and evaluation data from Natural Questions."] == "experimental_setup"
    assert by_text["Results show the approach outperforms baselines with a Kendall correlation of 0.49."] == "results"
    assert by_text["We then obtain embeddings for all questions us-"] == "results"       # a sentence, not a heading
    assert by_text["In future work we plan to extend the evaluation to longer documents."] == "conclusion"
    assert by_text["2019. Latent retrieval for weakly supervised open domain question answering."] == "references"
    assert by_text["A Examples from WikiEval"] == "appendix"


@pytest.mark.integration
def test_each_column_gets_passages_and_bibliography_entries_stay_out(tmp_path):
    corpus = chunks()
    index = ChromaIndex("p", tmp_path / "db", TinyEncoder())
    index.replace_paper("P", corpus)
    retriever = SectionsRetriever(index)
    retriever.fields = FIELD_SETS["comparison_v1"]
    got = retriever.retrieve("P", corpus)
    ids = [c.chunk_id for c in got]
    assert len(ids) == len(set(ids)) and all(c.retrieval_strategy == "sections_v1" for c in got)
    # The citation entry is filtered: its parser label was not "references", but the re-read label is.
    assert "P:16#0" not in ids and {"chunk_id": "P:16#0", "reason": "bibliography_entry"} in retriever.exclusion_trace
    # Small corpus: a column whose best passages another column already took picks nothing new.
    assert set(retriever.field_trace) <= set(FIELD_SETS["comparison_v1"]) and len(retriever.field_trace) >= 6
    # Results prefers the results section: its first pick is the passage under "3.2 Main Findings".
    assert retriever.field_trace["results"][0] == "P:10#0"
    assert retriever.field_trace["future_scope"][0] == "P:13#0"
    # Columns take turns in field-set order: the first column's best passage comes first.
    assert ids[0] == retriever.field_trace["problem_statement"][0]

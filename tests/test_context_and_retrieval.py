import pytest

from pipeline.extraction.context import current_context, revised_context
from pipeline.retrieval.retrievers import FiveQueryRetriever, HybridRetriever, TARGET_QUERIES
from pipeline.parsing.documents import process
from tests.helpers import fixture_document

pytestmark = pytest.mark.unit


def test_revised_context_delivers_tail_evidence_and_structured_relationships():
    _, cs = process(fixture_document())
    distractor = cs[0].model_copy(update={"chunk_id": "SYN:extra#0", "block_id": "SYN:extra", "chunk_index": -1,
        "text": "background " * 250, "section": "introduction_related_work"})
    current = current_context([distractor] + cs, max_words=250)
    revised = revised_context([distractor] + cs, max_words=250, budget=6000)
    assert "91.4" not in current.text
    assert "Our method achieves" in revised.text
    assert "row=Ours | column=Dice (%) | value=91.4" in revised.text
    assert not revised.trace["partial_chunk_ids"]
    assert revised.trace["token_count"] is None


def test_revised_exact_counter_and_whole_chunk_limit():
    _, cs = process(fixture_document())
    ctx = revised_context(cs, budget=50, token_counter=lambda s: len(s.split()), counter_name="test_whitespace")
    assert ctx.trace["token_count"] <= 50
    assert ctx.trace["drop_reasons"]
    assert ctx.trace["token_count_method"] == "test_whitespace"


def test_five_query_baseline_preserves_executable_parameters():
    _, cs = process(fixture_document())
    class Index:
        calls = []
        def search(self, q, pid, n):
            self.calls.append((q, pid, n))
            return cs
    index = Index()
    assert FiveQueryRetriever(index).retrieve("SYN", cs) == cs
    assert index.calls == [(q, "SYN", 50) for q in TARGET_QUERIES]


def test_real_bm25_fusion_preserves_identity_and_duplicate_prefixes():
    pytest.importorskip("rank_bm25")
    _, cs = process(fixture_document())
    # Distinct source blocks can share the same 100-character prefix.
    same = "results findings evaluation " * 6
    one = cs[1].model_copy(update={"text": same + "one"})
    two = cs[2].model_copy(update={"text": same + "two"})
    class Index:
        def search(self, q, pid, n):
            return [one, two]
    class Reranker:
        def predict(self, pairs):
            return list(range(len(pairs)))
    out = HybridRetriever(Index(), reranker=Reranker()).retrieve("SYN", [one, two, cs[-1]])
    assert {c.chunk_id for c in out} >= {one.chunk_id, two.chunk_id}
    assert all(not c.chunk_id.startswith("bm25_") for c in out)
    assert len({c.chunk_id for c in out}) == len(out)


def _v2_corpus():
    _, cs = process(fixture_document())
    base = cs[0]
    def mk(i, text, section="body", **extra):
        return base.model_copy(update={"chunk_id": f"SYN:v2#{i}", "block_id": f"SYN:v2b{i}", "chunk_index": i,
                                       "text": text, "section": section, **extra})
    return [
        mk(0, "results findings outcomes performance evaluation of the proposed method on the benchmark"),
        mk(1, "Table 2: results evaluation on the benchmark", table_id="SYN:t2", block_type="table"),
        mk(2, "BLEU 28.4", table_id="SYN:t2"),
        mk(3, "method approach study design procedure"),
        mk(4, "[7] A. Author. Empirical evaluation of benchmark survey results. arXiv preprint arXiv:1412.3555, 2014.",
           section="references"),
        mk(5, "results", section="references"),
        mk(6, "Appendix results findings evaluation of the noise experiment in more detail", section="references"),
        mk(7, "limitations discussion conclusion implications future work", section="conclusion"),
    ]


class _AllIndex:
    """Dense double: returns every chunk in a fixed order, bibliography first."""
    def __init__(self, cs):
        self.cs, self.calls = cs, []
    def search(self, q, pid, n):
        self.calls.append(n)
        return ([self.cs[4], self.cs[5]] + [c for c in self.cs if c.chunk_index not in (4, 5)])[:n]


def test_hybrid_v1_output_unchanged_by_v2_refactor():
    pytest.importorskip("rank_bm25")
    cs = _v2_corpus()
    index = _AllIndex(cs)
    out = HybridRetriever(index, top_k=50).retrieve("SYN", cs)
    assert index.calls == [50] * len(TARGET_QUERIES)
    assert {c.chunk_id for c in out} == {c.chunk_id for c in cs}
    assert all(c.retrieval_strategy == "hybrid_rrf_v1" for c in out)
    assert [c.retrieval_rank for c in out] == list(range(1, len(out) + 1))


def test_hybrid_v2_excludes_bibliography_and_fragments_but_keeps_appendix_and_tables():
    pytest.importorskip("rank_bm25")
    from pipeline.retrieval.retrievers import HybridV2Retriever, exclusion_reason
    cs = _v2_corpus()
    assert exclusion_reason(cs[4]) == "bibliography_entry"
    assert exclusion_reason(cs[5]) == "short_fragment"
    assert exclusion_reason(cs[6]) is None          # appendix prose under a references label
    assert exclusion_reason(cs[2]) is None          # short numeric table row is evidence
    index = _AllIndex(cs)
    r = HybridV2Retriever(index, top_k=3)
    out = r.retrieve("SYN", cs)
    ids = [c.chunk_id for c in out]
    assert index.calls == [3 + 2] * len(TARGET_QUERIES)  # over-fetch by the excluded count
    assert "SYN:v2#4" not in ids and "SYN:v2#5" not in ids
    assert {e["chunk_id"]: e["reason"] for e in r.exclusion_trace} == {
        "SYN:v2#4": "bibliography_entry", "SYN:v2#5": "short_fragment"}
    seeds = [c for c in out if c.retrieval_strategy == "hybrid_v2"]
    assert len(seeds) <= 3 and all(c.score_kind == "rrf" and c.retrieval_score > 0 for c in seeds)
    assert [c.retrieval_rank for c in out] == list(range(1, len(out) + 1))
    assert len(ids) == len(set(ids))


def test_hybrid_v2_table_expansion_keeps_group_together_in_source_order():
    pytest.importorskip("rank_bm25")
    from pipeline.retrieval.retrievers import HybridV2Retriever, scored_records
    cs = _v2_corpus()
    class TableFirst(_AllIndex):
        def search(self, q, pid, n):
            self.calls.append(n)
            return [self.cs[2]]  # only the row is found densely
    r = HybridV2Retriever(TableFirst(cs), top_k=50)
    out = r.retrieve("SYN", cs)
    ids = [c.chunk_id for c in out]
    caption, row = ids.index("SYN:v2#1"), ids.index("SYN:v2#2")
    assert row == caption + 1                            # group is contiguous, caption first
    expanded = {e["chunk_id"] for e in r.expansion_trace}
    for c in out:
        if c.chunk_id in expanded:
            assert c.retrieval_score is None and c.score_kind == "unscored_link"
    records = scored_records(out, "hybrid_v2", [], r.expansion_trace)
    assert all(rec.score is None for rec in records if rec.chunk.chunk_id in expanded)


def test_hybrid_v2_is_selectable_in_pipeline():
    pytest.importorskip("rank_bm25")
    from pipeline.retrieval.retrievers import HybridV2Retriever
    from pipeline.service import EvidencePipeline
    assert isinstance(EvidencePipeline(None, object(), None, retrieval="hybrid_v2").retriever, HybridV2Retriever)


def test_bibliography_detected_outside_references_label_only_when_dense():
    from pipeline.retrieval.retrievers import exclusion_reason
    cs = _v2_corpus()
    misfiled = cs[0].model_copy(update={"section": "method", "text": (
        "Grave, Yann LeCun, and Thomas Scialom. 2023. Augmented Language Models: a Survey. "
        "arXiv:2302.07842 [cs.CL] Zhou Yu and Jianfeng Gao. 2022. GODEL. In Proceedings of ACL. 2022.")})
    body = cs[0].model_copy(update={"section": "method", "text": (
        "Following Vaswani et al. (2017) and the 2023 release, we evaluate on TREC RAG 2024 data.")})
    assert exclusion_reason(misfiled) == "bibliography_entry"
    assert exclusion_reason(body) is None

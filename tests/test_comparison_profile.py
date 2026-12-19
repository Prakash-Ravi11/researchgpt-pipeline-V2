import pytest

from api.discovery import BasePaperFinder, full_text_likely
from pipeline.extraction.clients import OllamaClient, extraction_schema
from pipeline.extraction.prompt import FIELD_SETS, FIELDS, SYSTEM, system_prompt
from pipeline.service import EvidencePipeline

pytestmark = pytest.mark.unit


def test_baseline_prompt_and_schema_are_unchanged_and_comparison_adds_features():
    assert system_prompt("baseline") is SYSTEM
    assert FIELD_SETS["baseline"] is FIELDS and "features" not in FIELDS
    comparison = system_prompt("comparison_v1")
    assert "key_findings,\nfeatures." in comparison and "features: the paper's own focus" in comparison
    assert comparison.endswith("Output JSON only.")
    user = "[P:1#0]\ntext"
    assert extraction_schema(user)["required"] == list(FIELDS)
    assert extraction_schema(user, fields=FIELD_SETS["comparison_v1"])["required"][-1] == "features"
    with pytest.raises(ValueError):
        system_prompt("unknown")


def test_pipeline_field_set_configures_client_and_rejects_unsupported_combinations():
    client = OllamaClient()
    assert client.fields == FIELDS
    EvidencePipeline(None, object(), client, field_set="comparison_v1")
    assert client.fields == FIELD_SETS["comparison_v1"]
    with pytest.raises(ValueError):
        EvidencePipeline(None, object(), None, field_set="nope")
    with pytest.raises(ValueError):
        EvidencePipeline(None, object(), None, field_set="comparison_v1", context_mode="relationship_v1",
                         extraction_mode="selection_v1")


class _Encoder:
    """Vectors keyed by the first word: the topic is [1, 0]."""
    released = False
    VECTORS = {"topic": [1.0, 0.0], "close": [0.9, 0.1], "mid": [0.6, 0.4], "far": [0.0, 1.0]}
    def encode(self, texts):
        return [self.VECTORS[t.split()[0]] for t in texts]
    def release(self):
        _Encoder.released = True


def test_finder_ranks_by_similarity_with_full_text_first():
    records = [
        {"paperId": "far", "abstract": "far text", "externalIds": {"ArXiv": "1"}},
        {"paperId": "close-closed", "abstract": "close text", "externalIds": {}},
        {"paperId": "mid-open", "abstract": "mid text", "openAccessPdf": {"url": "https://x/y.pdf"}},
        {"paperId": "no-abstract", "abstract": "", "externalIds": {"ArXiv": "2"}},
        {"paperId": "mid-open", "abstract": "mid text"},  # duplicate from pagination
    ]
    calls = []
    def fetch(query, years, pool):
        calls.append(pool)
        return records
    papers = BasePaperFinder(fetch=fetch, encoder_factory=_Encoder).find("topic about x", 3, (2015, 2026))
    assert calls == [25]                                   # pool = max(25, 5 x limit)
    assert [p.paper_id for p in papers] == ["mid-open", "far", "close-closed"]
    assert _Encoder.released
    selection = papers[0].model_extra["selection"]
    assert selection["full_text_likely"] and selection["rank"] == 1 and selection["pool_with_abstract"] == 3
    # Limit 1: the shortlist is the 2 most relevant (close, mid); the off-topic
    # open paper cannot displace them, and the open one of the two wins.
    assert [p.paper_id for p in BasePaperFinder(fetch=fetch, encoder_factory=_Encoder).find(
        "topic", 1, (2015, 2026))] == ["mid-open"]
    # An equally relevant open paper beats the closed one.
    records.insert(0, {"paperId": "closer-open", "abstract": "close again", "externalIds": {"ArXiv": "3"}})
    assert [p.paper_id for p in BasePaperFinder(fetch=fetch, encoder_factory=_Encoder).find(
        "topic", 1, (2015, 2026))] == ["closer-open"]
    assert not full_text_likely({"externalIds": {}, "openAccessPdf": None})
    assert BasePaperFinder(fetch=lambda *a: [], encoder_factory=_Encoder).find("topic", 5, (1, 2)) == []

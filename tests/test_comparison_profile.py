import pytest

from api.discovery import (BasePaperFinder, fetch_arxiv, fetch_auto, fetch_openalex, full_text_likely, merge_records,
                           openalex_abstract, parse_arxiv_feed, parse_openalex_works)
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


ARXIV_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2106.09685v2</id>
    <published>2021-06-17T17:37:18Z</published>
    <title>LoRA: Low-Rank Adaptation of
      Large Language Models</title>
    <summary>  We propose low-rank   adaptation. </summary>
    <author><name>Edward J. Hu</name></author>
    <author><name>Yelong Shen</name></author>
    <arxiv:doi>10.48550/arXiv.2106.09685</arxiv:doi>
    <arxiv:primary_category term="cs.CL"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/hep-th/9901001v1</id>
    <published>1999-01-01T00:00:00Z</published>
    <title>Old style ID</title>
    <summary>Abstract.</summary>
    <arxiv:journal_ref>Phys. Rev. D 60 (1999)</arxiv:journal_ref>
  </entry>
</feed>"""


def test_parse_arxiv_feed_maps_entries_to_rankable_records():
    first, second = parse_arxiv_feed(ARXIV_FEED)
    assert first["paperId"] == "arxiv:2106.09685"                      # version stripped
    assert first["title"] == "LoRA: Low-Rank Adaptation of Large Language Models"
    assert first["abstract"] == "We propose low-rank adaptation."
    assert first["year"] == 2021 and first["venue"] == "arXiv cs.CL"
    assert first["externalIds"] == {"ArXiv": "2106.09685", "DOI": "10.48550/arXiv.2106.09685"}
    assert first["authors"] == [{"name": "Edward J. Hu"}, {"name": "Yelong Shen"}]
    assert full_text_likely(first)
    assert second["paperId"] == "arxiv:hep-th/9901001" and second["venue"] == "Phys. Rev. D 60 (1999)"
    from shared.schemas import Paper
    assert Paper.model_validate(first).paper_id == "arxiv:2106.09685"


def test_fetch_arxiv_uses_all_terms_then_widens(monkeypatch):
    import api.discovery as discovery
    monkeypatch.setattr(discovery, "ARXIV_MIN_INTERVAL", 0)
    queries = []
    class Resp:
        def __init__(self, text): self.text = text
        def raise_for_status(self): pass
    def get(url, params, headers, timeout):
        queries.append(params["search_query"])
        assert params["sortBy"] == "relevance" and "researchgpt" in headers["User-Agent"]
        return Resp(ARXIV_FEED)
    records = fetch_arxiv("Variations in Finetuning Metrics", (2015, 2026), 25, get=get)
    assert queries[0] == ("(all:variations AND all:finetuning AND all:metrics) AND "
                          "submittedDate:[201501010000 TO 202612312359]")
    assert queries[1].startswith("(all:variations OR all:finetuning OR all:metrics)")   # too few strict hits
    assert [r["paperId"] for r in records] == ["arxiv:2106.09685", "arxiv:hep-th/9901001"]  # deduplicated


OPENALEX_WORKS = [
    {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.1609/aaai.v38i7.28567", "display_name": "MotionGPT",
     "publication_year": 2024, "cited_by_count": 233, "type": "article",
     "abstract_inverted_index": {"We": [0], "finetune": [1], "LLMs": [2, 4], "and": [3]},
     "authorships": [{"author": {"display_name": "Y. Zhang"}}],
     "primary_location": {"source": {"display_name": "Proceedings of the AAAI Conference"}},
     "best_oa_location": {"pdf_url": "https://ojs.aaai.org/x.pdf"},
     "ids": {"openalex": "https://openalex.org/W1", "arxiv": "https://arxiv.org/abs/2306.10900"},
     "locations": [{"landing_page_url": "http://arxiv.org/abs/2306.10900v2", "pdf_url": None}]},
    {"id": "https://openalex.org/W2", "doi": None, "display_name": "Treaty  of Westphalia revisited",
     "publication_year": 2019, "cited_by_count": 4, "type": "article", "abstract_inverted_index": {"History": [0]},
     "authorships": [], "primary_location": None, "best_oa_location": None, "ids": {"pmcid": None},
     "locations": []},
]


def test_parse_openalex_works_maps_ids_abstract_and_citations():
    assert openalex_abstract({"b": [1], "a": [0, 2]}) == "a b a" and openalex_abstract(None) == ""
    first, second = parse_openalex_works(OPENALEX_WORKS)
    assert first["paperId"] == "arxiv:2306.10900"            # one identity with the arXiv copy
    assert first["externalIds"] == {"OpenAlex": "W1", "DOI": "10.1609/aaai.v38i7.28567", "ArXiv": "2306.10900"}
    assert first["abstract"] == "We finetune LLMs and LLMs" and first["citationCount"] == 233
    assert first["venue"] == "Proceedings of the AAAI Conference" and first["source"] == "openalex"
    assert first["openAccessPdf"] == {"url": "https://ojs.aaai.org/x.pdf"} and full_text_likely(first)
    assert second["paperId"] == "openalex:W2" and second["title"] == "Treaty of Westphalia revisited"
    assert second["openAccessPdf"] is None and not full_text_likely(second)
    from shared.schemas import Paper
    assert Paper.model_validate(second).paper_id == "openalex:W2"


def test_fetch_openalex_filters_years_and_uses_optional_key(monkeypatch):
    calls = []
    class Resp:
        def raise_for_status(self): pass
        def json(self): return {"results": OPENALEX_WORKS}
    def get(url, params, headers, timeout):
        calls.append(params)
        return Resp()
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    assert len(fetch_openalex("history of treaties", (2015, 2026), 25, get=get)) == 2
    assert calls[0]["search"] == "history of treaties" and "api_key" not in calls[0]
    assert "from_publication_date:2015-01-01,to_publication_date:2026-12-31" in calls[0]["filter"]
    monkeypatch.setenv("OPENALEX_API_KEY", "test-key")
    fetch_openalex("x", (2015, 2026), 25, get=get)
    assert calls[1]["api_key"] == "test-key"


def test_merge_records_drops_the_same_paper_from_another_source():
    arxiv = parse_arxiv_feed(ARXIV_FEED)
    published = {"paperId": "doi:10.1/lora", "title": "LoRA:  low-rank adaptation of large language models",
                 "externalIds": {"DOI": "10.1/lora"}}
    other = {"paperId": "openalex:W9", "title": "Something else", "externalIds": {}}
    assert [r["paperId"] for r in merge_records(arxiv, [published, other])] == [
        "arxiv:2106.09685", "arxiv:hep-th/9901001", "openalex:W9"]   # same title as the preprint


def test_fetch_auto_uses_arxiv_then_tops_up_or_falls_back():
    def rec(pid, source):
        return {"paperId": pid, "title": pid, "externalIds": {}, "source": source}
    many = [rec(f"a{i}", "arxiv") for i in range(20)]
    called = []
    def openalex(q, y, n):
        called.append(n)
        return [rec("a1", "openalex"), rec("o1", "openalex")]
    assert fetch_auto("q", (2015, 2026), 25, arxiv=lambda q, y, n: many, openalex=openalex) == many
    assert called == []                                                   # enough arXiv results
    topped = fetch_auto("q", (2015, 2026), 25, arxiv=lambda q, y, n: many[:3], openalex=openalex)
    assert [r["paperId"] for r in topped] == ["a0", "a1", "a2", "o1"]    # duplicate a1 dropped
    def broken(q, y, n):
        raise ConnectionError("arXiv down")
    assert [r["source"] for r in fetch_auto("q", (2015, 2026), 25, arxiv=broken, openalex=openalex)] == ["openalex"] * 2
    def broken_openalex(q, y, n):
        raise ConnectionError("OpenAlex down")
    assert fetch_auto("q", (2015, 2026), 25, arxiv=lambda q, y, n: many[:3], openalex=broken_openalex) == many[:3]
    with pytest.raises(ConnectionError):
        fetch_auto("q", (2015, 2026), 25, arxiv=lambda q, y, n: [], openalex=broken_openalex)

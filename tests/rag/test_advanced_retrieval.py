import os
from unittest.mock import patch

from desk.rag.evaluation.ablation import is_improvement
from desk.rag.shared.artifacts import write_json
from desk.rag.retrieval.date_filtering import prefer_current_versions
from desk.rag.retrieval.keyword_search import reciprocal_rank_fusion, score_keywords
from desk.rag.evaluation.relevance import load_golden, materialize_relevance
from desk.rag.ingestion.section_chunks import split_structured_documents


def count_words(text):
    return len(text.split())


def test_headings_headers_and_whole_table():
    table = "| Quantity | Discount |\n|---|---|\n| 20–49 | 6% |\n"
    document = {"source": "pricing.md", "effective_date": "2025-01-01", "text": "# Pricing\n\n## Discounts\n" + table}
    with patch("desk.rag.ingestion.section_chunks.count_text_tokens", side_effect=count_words), patch("desk.rag.ingestion.section_chunks.RAG_CHUNK_TOKENS", 3):
        chunks = split_structured_documents([document])
    containing_table = []
    for chunk in chunks:
        if table in chunk["body"]:
            containing_table.append(chunk)
    assert len(containing_table) == 1
    assert "Document: Pricing" in containing_table[0]["text"]
    assert "Section: Pricing / Discounts" in containing_table[0]["text"]
    assert "2025-01-01" in containing_table[0]["text"]


def test_bm25_preserves_exact_identifier_and_leading_zero():
    chunks = [{"id": "a", "text": "sku: 0200 gate valve"}, {"id": "b", "text": "sku: 0201 gate valve"}]
    ranked = score_keywords("SKU 0200", chunks, 20)
    assert ranked[0]["id"] == "a"
    assert ranked[0]["keyword_score"] > ranked[1]["keyword_score"]


def test_rrf_merges_duplicate_ids_and_ranks():
    ranked = reciprocal_rank_fusion([{"id": "a", "score": 0.9}, {"id": "b", "score": 0.8}], [{"id": "b", "keyword_score": 4}])
    assert ranked[0]["id"] == "b"
    assert ranked[0]["dense_rank"] == 2
    assert ranked[0]["keyword_rank"] == 1
    assert len(ranked) == 2


def test_latest_preference_is_scoped_and_comparison_retains_both():
    old = {"id": "returns.md#1", "source": "returns.md", "family": "returns", "section": "Standard returns", "effective_date": "2025-01-01"}
    new = {"id": "returns-2026-update.md#1", "source": "returns-2026-update.md", "family": "returns", "section": "Standard returns", "effective_date": "2026-07-01"}
    process = {"id": "returns.md#3", "source": "returns.md", "family": "returns", "section": "Process", "effective_date": "2025-01-01"}
    current = prefer_current_versions([old, process], [old, new, process], "What is the current return window?")
    assert current["chunks"][0]["id"] == new["id"]
    assert current["chunks"][1]["id"] == process["id"]
    comparison = prefer_current_versions([old, new], [old, new], "What changed compared with the older policy?")
    assert len(comparison["chunks"]) == 2
    historical = prefer_current_versions([old, new], [old, new], "What was the return window in June 2026?")
    assert historical["chunks"][0]["id"] == old["id"]


def test_source_evidence_maps_to_current_chunk_ids(tmp_path):
    documents = [{"source": "policy.md", "text": "The window is 45 days."}]
    golden_path = os.path.join(str(tmp_path), "golden.json")
    question = {"id": "one", "question": "Window?", "category": "policy", "history": [], "evidence": [{"source": "policy.md", "quote": "45 days"}]}
    write_json(golden_path, {"version": 2, "questions": [question]})
    golden = load_golden(golden_path, documents)
    chunks = [{"id": "policy.md#2", "source": "policy.md", "source_start": 0, "source_end": len(documents[0]["text"])}]
    assert materialize_relevance(golden["questions"][0], chunks, documents) == ["policy.md#2"]


def test_gate_rejects_ties_and_quality_regression():
    baseline = {"recall_at_5": 0.9, "mrr_at_5": 0.8, "faithfulness": 0.9, "answer_coverage": 0.9, "errors": 0}
    assert is_improvement(dict(baseline), baseline)["accept"] is False
    better = dict(baseline)
    better["recall_at_5"] = 0.95
    assert is_improvement(better, baseline)["accept"] is True
    better["faithfulness"] = 0.8
    assert is_improvement(better, baseline)["accept"] is False

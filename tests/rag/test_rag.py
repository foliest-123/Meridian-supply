import datetime
import json
import os
from unittest.mock import Mock, patch

import pytest

from desk.client import Result
from desk.config import Config
from desk.constants import RAG_NO_ANSWER
from desk.errors import ConfigError
from desk.rag.generation.grounded_answers import answer_from_documents, build_answer_schema, render_grounded_answer
from desk.rag.ingestion.policy_documents import document_fingerprint, split_documents
from desk.rag.evaluation.retrieval_metrics import score_retrieval
from desk.rag.ingestion.index_builder import ingest_documents
from desk.rag.retrieval.policy_retrieval import retrieve_chunks


class CharacterTokenizer:
    def encode(self, text, disallowed_special=()):
        return list(text)

    def decode(self, tokens):
        return "".join(tokens)


def test_fixed_chunk_overlap_and_ids():
    documents = [{"source": "policy.md", "text": "abcdefghij", "effective_date": None}]
    with patch("desk.rag.ingestion.policy_documents.RAG_CHUNK_TOKENS", 6), patch("desk.rag.ingestion.policy_documents.RAG_OVERLAP_TOKENS", 2):
        chunks = split_documents(documents, CharacterTokenizer())
    assert chunks[0]["text"] == "abcdef"
    assert chunks[1]["text"] == "efghij"
    assert chunks[1]["id"] == "policy.md#2"
    with patch("desk.rag.ingestion.policy_documents.RAG_CHUNK_TOKENS", 5), patch("desk.rag.ingestion.policy_documents.RAG_OVERLAP_TOKENS", 5):
        with pytest.raises(ConfigError):
            split_documents(documents, CharacterTokenizer())


def test_content_changes_invalidate_fingerprint():
    documents = [{"source": "policy.md", "text": "old", "effective_date": None}]
    first_fingerprint = document_fingerprint(documents, {"model": "test"})
    documents[0]["text"] = "new"
    assert document_fingerprint(documents, {"model": "test"}) != first_fingerprint


def test_idempotent_ingest_and_deleted_documents(tmp_path):
    policies = os.path.join(str(tmp_path), "policies")
    index_folder = os.path.join(str(tmp_path), "index")
    os.makedirs(policies)
    first_document = os.path.join(policies, "one.md")
    second_document = os.path.join(policies, "two.md")
    with open(first_document, "w") as source_file:
        source_file.write("first")
    with open(second_document, "w") as source_file:
        source_file.write("second")
    embed = Mock(side_effect=[[[1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0]]])
    with patch("desk.rag.ingestion.policy_documents.get_tokenizer", return_value=CharacterTokenizer()), patch("desk.rag.ingestion.index_builder.load_catalog_documents", return_value=[]), patch("desk.rag.ingestion.index_builder.ollama_model_digest", return_value="fixture-model"), patch("desk.rag.ingestion.index_builder.selected_profile", return_value={"structure": False, "hybrid": False, "rerank": False, "rewrite": False, "metadata": False}):
        with patch('desk.rag.ingestion.index_builder.cached_embeddings', embed):
            first = ingest_documents(policies, index_folder, 'test', 'http://example.test')
        with patch('desk.rag.ingestion.index_builder.cached_embeddings', embed):
            second = ingest_documents(policies, index_folder, 'test', 'http://example.test')
        assert first["chunks"] == 2
        assert second["status"] == "unchanged"
        assert embed.call_count == 1
        os.remove(second_document)
        with patch('desk.rag.ingestion.index_builder.cached_embeddings', embed):
            third = ingest_documents(policies, index_folder, 'test', 'http://example.test')
    assert third["chunks"] == 1
    with patch('desk.rag.retrieval.search_pipeline.cached_embeddings', Mock(return_value=[[1.0, 0.0]])):
        retrieved = retrieve_chunks('question', index_folder)
    assert retrieved[0]["id"] == "one.md#1"
    assert retrieved[0]["score"] == pytest.approx(1.0)


def test_grounded_answer_needs_real_citation_and_quote():
    chunks = [{"id": "returns.md#1", "text": "The return window is 30 days."}]
    answer = {"answerable": True, "claims": [{"text": "The window is 30 days.",
              "citation": "returns.md#1", "quote": "30 days"}]}
    assert render_grounded_answer(json.dumps(answer), chunks).endswith("[returns.md#1]")
    answer["claims"][0]["citation"] = "invented.md#1"
    assert render_grounded_answer(json.dumps(answer), chunks) == RAG_NO_ANSWER
    answer["claims"][0]["citation"] = "returns.md#1"
    answer["claims"][0]["quote"] = "45 days"
    assert render_grounded_answer(json.dumps(answer), chunks) == RAG_NO_ANSWER


def test_out_of_scope_and_malformed_answers_abstain():
    assert render_grounded_answer('{"answerable":false,"claims":[]}', []) == RAG_NO_ANSWER
    assert render_grounded_answer("not JSON", []) == RAG_NO_ANSWER
    request = Mock()
    with patch('desk.rag.generation.grounded_answers.ask_structured', request):
        result = answer_from_documents(Config('ollama', 'test'), 'outside question', [])
    request.assert_not_called()
    assert result.answer_text == RAG_NO_ANSWER


def test_table_content_reaches_generation_with_current_date():
    chunks = [{"id": "bulk-pricing.md#1", "text": "| Quantity | Discount |\n| 20-49 | 6% |"}]
    response = {"answerable": True, "claims": [{"text": "20-49 units receive 6%.",
                "citation": "bulk-pricing.md#1", "quote": "| 20-49 | 6% |"}]}
    request = Mock(return_value=Result(json.dumps(response), 10, 10, 0))
    with patch('desk.rag.generation.grounded_answers.ask_structured', request):
        result = answer_from_documents(Config('ollama', 'test'), 'bulk?', chunks)
    assert "[bulk-pricing.md#1]" in result.answer_text
    messages = request.call_args.args[1]
    assert "| 20-49 | 6% |" in messages[-1]["content"]
    assert datetime.date.today().isoformat() in messages[-1]["content"]


def test_retrieval_metric_uses_known_relevance_not_similarity():
    report = score_retrieval(["old#1", "new#1"], [{"id": "unrelated#1"}, {"id": "new#1"}])
    assert report["recall_at_5"] == 0.5
    assert report["reciprocal_rank_at_5"] == 0.5


def test_answer_schema_limits_citations_to_retrieved_ids():
    schema = build_answer_schema([{"id": "returns.md#1", "text": "source"}])
    assert schema["properties"]["claims"]["items"]["properties"]["citation"]["enum"] == ["returns.md#1"]


def test_markdown_bold_and_whitespace_do_not_cause_false_refusal():
    chunks = [{"id": "returns.md#1", "text": "within **45 calendar days**\nof delivery"}]
    answer = {"answerable": True, "claims": [{"text": "The window is 45 days.",
              "citation": "returns.md#1", "quote": "within 45 calendar days of delivery"}]}
    assert render_grounded_answer(json.dumps(answer), chunks).endswith("[returns.md#1]")

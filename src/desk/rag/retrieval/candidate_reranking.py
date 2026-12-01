from desk.constants import RAG_RERANK_BATCH_SIZE, RAG_RERANK_MODEL, RAG_RERANK_INPUT_TOKEN_LIMIT
from desk.errors import DataError
from desk.rag.shared.helper_models import helper_request
from desk.tokenization import count_text_tokens
import json


def rerank_sort_key(chunk):
    exact_priority = 1
    if chunk.get("exact_sku_match") is True:
        exact_priority = 0
    return (exact_priority, -chunk["rerank_score"], chunk["candidate_rank"])


def rerank_candidates(question, candidates):
    scored = []
    helpers = []
    batch_start = 0
    while batch_start < len(candidates):
        batch_size = min(RAG_RERANK_BATCH_SIZE, len(candidates) - batch_start)
        while True:
            items = []
            for chunk in candidates[batch_start:batch_start + batch_size]:
                items.append({"id": chunk["id"], "text": chunk["text"]})
            if count_text_tokens(json.dumps(items)) <= RAG_RERANK_INPUT_TOKEN_LIMIT or batch_size == 1:
                break
            batch_size = max(1, batch_size // 2)
        allowed_ids = []
        for item in items:
            allowed_ids.append(item["id"])
        score_properties = {}
        for candidate_id in allowed_ids:
            score_properties[candidate_id] = {"type": "integer", "enum": [0, 1, 2, 3]}
        schema = {"type": "object", "additionalProperties": False,
                  "properties": {"scores": {"type": "object", "additionalProperties": False,
                      "properties": score_properties, "required": allowed_ids}}, "required": ["scores"]}
        instruction = (
            "Score every candidate exactly once for relevance to the question. Use its exact id as a scores object key. Use the same absolute "
            "rubric for all batches: 3=directly contains requested facts for the exact entity; "
            "2=contains part of the needed evidence; 1=related topic only; 0=irrelevant or wrong SKU. "
            "A wrong product is irrelevant even if it shares the product category. Do not answer the question."
        )
        response = helper_request(RAG_RERANK_MODEL, instruction, {"question": question, "candidates": items}, "candidate_scores", schema)
        helpers.append(response)
        data = response["data"]
        if not isinstance(data, dict) or not isinstance(data.get("scores"), dict):
            raise DataError("Reranker did not return keyed scores")
        scores_by_id = data["scores"]
        if set(scores_by_id) != set(allowed_ids):
            raise DataError("Reranker omitted or invented candidate IDs")
        for score in scores_by_id.values():
            if isinstance(score, bool) or not isinstance(score, int) or score not in [0, 1, 2, 3]:
                raise DataError("Reranker score must be an integer from 0 to 3")
        for offset in range(batch_size):
            chunk = dict(candidates[batch_start + offset])
            chunk["candidate_rank"] = batch_start + offset
            chunk["rerank_score"] = scores_by_id[chunk["id"]]
            scored.append(chunk)
        batch_start = batch_start + batch_size
    scored.sort(key=rerank_sort_key)
    return {"chunks": scored, "helpers": helpers}

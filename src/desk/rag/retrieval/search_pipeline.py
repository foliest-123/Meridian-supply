import re
import time

from desk.constants import RAG_CANDIDATE_COUNT, RAG_EXACT_SKU_PATTERN, RAG_TOP_CHUNKS
from desk.errors import ConfigError, DataError, DeskError
from desk.rag.shared.artifacts import default_profile
from desk.rag.retrieval.candidate_reranking import rerank_candidates
from desk.rag.retrieval.date_filtering import prefer_current_versions
from desk.rag.retrieval.keyword_search import reciprocal_rank_fusion, score_keywords
from desk.rag.retrieval.query_rewriting import rewrite_query
from desk.rag.ingestion.text_embeddings import cached_embeddings
from desk.rag.retrieval.vector_store import load_index, search_index


def exact_first(chunk):
    priority = 1
    if chunk.get("exact_sku_match") is True:
        priority = 0
    return (priority, chunk["fusion_position"])


def helper_summary(record):
    return {"model": record["model"], "cache_hit": record["cache_hit"],
            "input_tokens": record["input_tokens"], "output_tokens": record["output_tokens"],
            "provider_latency": record["latency"]}


def requested_identifiers(question):
    identifiers = set(re.findall(RAG_EXACT_SKU_PATTERN, question))
    labeled = re.findall(r"(?i)\bskus?\s*[:#]?\s*([a-z0-9][a-z0-9-]*)", question)
    hyphenated = re.findall(r"\b[A-Za-z]{1,12}(?:-[A-Za-z0-9]+)+\b", question)
    for candidate in labeled + hyphenated:
        has_digit = False
        for character in candidate:
            if character.isdigit():
                has_digit = True
        if has_digit:
            identifiers.add(candidate)
    return identifiers



def retrieve_with_details(question, index_folder, history=None, profile=None, rerank=False):
    if question.strip() == "":
        raise DataError("Question must not be empty")

    start_time = time.perf_counter()

    stored_index = load_index(index_folder)
    settings = stored_index["manifest"]["settings"]

    if settings.get("version") != 2:
        raise ConfigError("The index predates catalog/provenance support. Run desk ingest.")

    if profile is None:
        profile = default_profile(rerank=rerank)

    if history is None:
        history = []

    trace = {
        "original_query": question,
        "query": question,
        "profile": dict(profile),
        "helpers": [],
        "errors": [],
        "metadata": []
    }

    if profile["rewrite"] and len(history) > 0:
        try:
            rewritten = rewrite_query(question, history)
            trace["query"] = rewritten["query"]

            if rewritten["helper"] is not None:
                trace["helpers"].append(helper_summary(rewritten["helper"]))

        except DeskError as helper_error:
            trace["errors"].append("Rewrite fallback: " + str(helper_error))

    query = trace["query"]
    identifiers = requested_identifiers(query)
    catalog_identifiers = set()

    for chunk in stored_index["chunks"]:
        if chunk.get("sku") is not None:
            catalog_identifiers.add(chunk["sku"])

    if len(identifiers) > 0 and len(identifiers.intersection(catalog_identifiers)) == 0:
        trace["unavailable_identifiers"] = sorted(identifiers)
        trace["candidates"] = []
        trace["latency"] = time.perf_counter() - start_time

        return {"chunks": [], "trace": trace}

    query_vector = cached_embeddings([query], settings["embedding_model"], settings["embedding_url"])
    query_vector = query_vector[0]

    dense = search_index(stored_index, query_vector, RAG_CANDIDATE_COUNT)
    candidates = dense

    if profile["hybrid"]:
        keyword = score_keywords(query, stored_index["chunks"], RAG_CANDIDATE_COUNT)
        candidates = reciprocal_rank_fusion(dense, keyword)

        explicit_skus = set(re.findall(RAG_EXACT_SKU_PATTERN, query))

        for chunk in stored_index["chunks"]:
            if chunk.get("sku") in explicit_skus:
                found = False

                for candidate in candidates:
                    if candidate["id"] == chunk["id"]:
                        candidate["exact_sku_match"] = True
                        found = True

                if not found:
                    exact_chunk = dict(chunk)
                    exact_chunk["exact_sku_match"] = True
                    exact_chunk["fusion_score"] = 0.0
                    candidates.append(exact_chunk)

        position = 0

        for candidate in candidates:
            candidate["fusion_position"] = position
            position = position + 1

        candidates.sort(key=exact_first)

    candidates = candidates[:RAG_CANDIDATE_COUNT]

    if profile["rerank"]:
        try:
            reranked = rerank_candidates(query, candidates)
            candidates = reranked["chunks"]

            for helper in reranked["helpers"]:
                trace["helpers"].append(helper_summary(helper))

        except DeskError as helper_error:
            trace["errors"].append("Rerank fallback: " + str(helper_error))

    has_effective_dates = False

    for candidate in candidates:
        if candidate.get("effective_date") is not None:
            has_effective_dates = True
            break

    if profile["metadata"] and has_effective_dates:
        filtered = prefer_current_versions(candidates, stored_index["chunks"], query)
        candidates = filtered["chunks"]
        trace["metadata"] = filtered["decisions"]
        trace["temporal_intent"] = filtered["intent"]

    trace["candidates"] = []

    for chunk in candidates:
        record = {"id": chunk["id"]}

        for field in [
            "score",
            "dense_rank",
            "keyword_rank",
            "keyword_score",
            "fusion_score",
            "rerank_score",
            "exact_sku_match",
            "metadata_preferred"
        ]:
            if field in chunk:
                record[field] = chunk[field]

        trace["candidates"].append(record)

    trace["latency"] = time.perf_counter() - start_time

    return {"chunks": candidates[:RAG_TOP_CHUNKS], "trace": trace}

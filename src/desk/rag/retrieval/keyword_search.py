import math
import re

from desk.constants import RAG_BM25_B, RAG_BM25_K1, RAG_RRF_CONSTANT, RAG_WORD_PATTERN


def keyword_tokens(text):
    return re.findall(RAG_WORD_PATTERN, text.casefold())


def score_keywords(question, chunks, top_count):
    query_terms = set(keyword_tokens(question))
    records = []
    document_frequency = {}
    total_length = 0
    for chunk in chunks:
        tokens = keyword_tokens(chunk["text"])
        frequencies = {}
        for token in tokens:
            frequencies[token] = frequencies.get(token, 0) + 1
        for token in frequencies:
            document_frequency[token] = document_frequency.get(token, 0) + 1
        records.append({"chunk": chunk, "frequencies": frequencies, "length": len(tokens)})
        total_length = total_length + len(tokens)
    average_length = total_length / max(1, len(chunks))
    scored = []
    for record in records:
        score = 0.0
        for term in query_terms:
            frequency = record["frequencies"].get(term, 0)
            if frequency == 0:
                continue
            document_count = document_frequency[term]
            inverse_frequency = math.log(1 + (len(chunks) - document_count + 0.5) / (document_count + 0.5))
            length_factor = record["length"] / max(1, average_length)
            denominator = frequency + RAG_BM25_K1 * (1 - RAG_BM25_B + RAG_BM25_B * length_factor)
            score = score + inverse_frequency * frequency * (RAG_BM25_K1 + 1) / denominator
        if score > 0:
            chunk = dict(record["chunk"])
            chunk["keyword_score"] = score
            scored.append(chunk)
    scored.sort(key=keyword_sort_key)
    return scored[:top_count]


def keyword_sort_key(chunk):
    return (-chunk["keyword_score"], chunk["id"])


def fused_sort_key(chunk):
    return (-chunk["fusion_score"], chunk["id"])


def reciprocal_rank_fusion(dense_chunks, keyword_chunks):
    fused = {}
    for ranking_name in ["dense", "keyword"]:
        ranking = dense_chunks
        if ranking_name == "keyword":
            ranking = keyword_chunks
        rank = 1
        for chunk in ranking:
            chunk_id = chunk["id"]
            if chunk_id not in fused:
                fused[chunk_id] = dict(chunk)
                fused[chunk_id]["fusion_score"] = 0.0
            fused[chunk_id].update(chunk)
            fused[chunk_id][ranking_name + "_rank"] = rank
            fused[chunk_id]["fusion_score"] = fused[chunk_id]["fusion_score"] + 1 / (RAG_RRF_CONSTANT + rank)
            rank = rank + 1
    results = list(fused.values())
    results.sort(key=fused_sort_key)
    return results

from desk.constants import RAG_TOP_CHUNKS


def score_retrieval(expected_ids, chunks):
    retrieved_ids = []
    for chunk in chunks[:RAG_TOP_CHUNKS]:
        retrieved_ids.append(chunk["id"])
    matched = len(set(expected_ids).intersection(retrieved_ids))
    reciprocal_rank = 0.0
    rank = 1
    for chunk_id in retrieved_ids:
        if chunk_id in expected_ids:
            reciprocal_rank = 1 / rank
            break
        rank = rank + 1
    return {"recall_at_5": matched / len(expected_ids), "reciprocal_rank_at_5": reciprocal_rank,
            "retrieved_chunks": retrieved_ids}

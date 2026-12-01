from desk.errors import DataError
from desk.rag.shared.artifacts import content_hash, read_json


def load_golden(file_path, documents):
    payload = read_json(file_path)
    if not isinstance(payload, dict) or payload.get("version") != 2:
        raise DataError("Expected version 2 source-anchored golden questions")
    questions = payload.get("questions")
    if not isinstance(questions, list) or len(questions) == 0:
        raise DataError("Golden questions must be a nonempty list")
    sources = {}
    for document in documents:
        sources[document["source"]] = document["text"]
    seen_ids = set()
    for question in questions:
        question_id = question.get("id")
        if not isinstance(question_id, str) or question_id in seen_ids:
            raise DataError("Golden IDs must be unique strings")
        seen_ids.add(question_id)
        if not isinstance(question.get("question"), str) or question["question"].strip() == "":
            raise DataError("Each golden question needs text")
        evidence = question.get("evidence")
        if not isinstance(evidence, list) or len(evidence) == 0:
            raise DataError("Each golden question needs source evidence")
        for anchor in evidence:
            source_name = anchor.get("source")
            quote = anchor.get("quote")
            if source_name not in sources or not isinstance(quote, str) or quote.strip() == "":
                raise DataError(question_id + ": invalid source evidence")
            if quote not in sources[source_name]:
                raise DataError(question_id + ": quote absent from source " + source_name)
        history = question.get("history", [])
        if not isinstance(history, list):
            raise DataError("Golden history must be a message list")
        for message in history:
            if message.get("role") not in ["user", "assistant"] or not isinstance(message.get("content"), str):
                raise DataError("Invalid golden history message")
    return {"questions": questions, "fingerprint": content_hash(payload)}


def materialize_relevance(question, chunks, documents):
    source_texts = {}
    for document in documents:
        source_texts[document["source"]] = document["text"]
    expected_ids = set()
    for anchor in question["evidence"]:
        source_name = anchor["source"]
        quote_start = source_texts[source_name].index(anchor["quote"])
        quote_end = quote_start + len(anchor["quote"])
        found = False
        for chunk in chunks:
            if chunk["source"] != source_name:
                continue
            overlap_start = max(quote_start, chunk["source_start"])
            overlap_end = min(quote_end, chunk["source_end"])
            if overlap_end > overlap_start:
                overlap = source_texts[source_name][overlap_start:overlap_end]
                if overlap.strip() != "":
                    expected_ids.add(chunk["id"])
                    found = True
        if not found:
            raise DataError(question["id"] + ": source evidence does not map to indexed chunks")
    return sorted(expected_ids)

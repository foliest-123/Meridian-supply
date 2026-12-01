
import datetime
import os
import statistics
import time

from desk.constants import RAG_NO_ANSWER, RAG_TOP_CHUNKS
from desk.errors import DataError, DeskError
from desk.client import ollama_model_digest
from desk.constants import RAG_HELPER_BASE_URL, RAG_REWRITE_MODEL, RAG_RERANK_MODEL, RAG_JUDGE_MODEL
from desk.rag.evaluation.answer_assessment import cached_answer, judge_faithfulness
from desk.rag.shared.artifacts import content_hash, measurement_code_hash, read_json, write_json
from desk.rag.ingestion.index_builder import load_corpus
from desk.rag.evaluation.relevance import load_golden, materialize_relevance
from desk.rag.evaluation.retrieval_metrics import score_retrieval
from desk.rag.retrieval.search_pipeline import retrieve_with_details
from desk.rag.retrieval.vector_store import load_index
from desk.rag.ingestion.text_embeddings import cached_embeddings
from desk.rag.retrieval.query_rewriting import rewrite_query


def benchmark_question(question, expected_ids, index_folder, profile, config):
    start_time = time.perf_counter()

    history = question.get("history", [])

    row = {
        "id": question["id"],
        "question": question["question"],
        "history": history,
        "category": question["category"],
        "expected_chunks": expected_ids,
        "retrieved_chunks": [],
        "recall_at_5": 0.0,
        "reciprocal_rank_at_5": 0.0,
        "errors": [],
        "answer": None,
        "assessment": {
            "claim_count": 0,
            "supported": 0,
            "judged": 0,
            "judgments": []
        }
    }

    try:
        retrieved = retrieve_with_details(question["question"], index_folder,
                                          history, profile)

        chunks = retrieved["chunks"]

        row["trace"] = retrieved["trace"]
        row["errors"].extend(retrieved["trace"]["errors"])

        retrieval_scores = score_retrieval(expected_ids, chunks)
        row.update(retrieval_scores)

        evidence = []

        for chunk in chunks:
            evidence.append({
                "id": chunk["id"],
                "text": chunk["text"]
            })

        row["evidence"] = evidence

        answer = cached_answer(config, question["question"], chunks, history)

        row["answer"] = answer

        try:
            assessment = judge_faithfulness(answer, chunks)
            row["assessment"] = assessment

        except DeskError as error:
            row["assessment"]["claim_count"] = len(answer["claims"])
            row["errors"].append("Judge failed: " + str(error))

    except DeskError as error:
        row["errors"].append(str(error))

    row["wall_latency"] = time.perf_counter() - start_time

    return row


def summarize_benchmark(rows):
    recall_total = 0.0
    reciprocal_rank_total = 0.0
    supported = 0
    claim_count = 0
    judged = 0
    answered = 0
    error_count = 0

    latencies = []

    helper_calls = 0
    helper_cache_hits = 0
    logical_tokens = 0
    new_tokens = 0

    for row in rows:
        recall_total = recall_total + row["recall_at_5"]
        reciprocal_rank_total = reciprocal_rank_total + row["reciprocal_rank_at_5"]

        assessment = row["assessment"]

        supported = supported + assessment["supported"]
        claim_count = claim_count + assessment["claim_count"]
        judged = judged + assessment["judged"]

        error_count = error_count + len(row["errors"])

        retrieval_latency = row.get("trace", {}).get("latency", 0.0)
        latencies.append(retrieval_latency)

        answer = row["answer"]

        if answer is not None:
            if answer["answer"] != RAG_NO_ANSWER:
                answered = answered + 1

        records = []

        if answer is not None:
            records.append(answer)

        helpers = row.get("trace", {}).get("helpers", [])

        for helper in helpers:
            records.append(helper)
            helper_calls = helper_calls + 1

            if helper["cache_hit"]:
                helper_cache_hits = helper_cache_hits + 1

        judge_helper = assessment.get("helper")

        if judge_helper is not None:
            records.append(judge_helper)

        for record in records:
            tokens = record["input_tokens"] + record["output_tokens"]

            logical_tokens = logical_tokens + tokens

            if not record["cache_hit"]:
                new_tokens = new_tokens + tokens

    faithfulness = None

    if claim_count > 0:
        faithfulness = supported / claim_count

    return {
        "questions": len(rows),
        "recall_at_5": recall_total / len(rows),
        "mrr_at_5": reciprocal_rank_total / len(rows),
        "faithfulness": faithfulness,
        "supported_claims": supported,
        "claim_count": claim_count,
        "judged_claims": judged,
        "answer_coverage": answered / len(rows),
        "answered_questions": answered,
        "errors": error_count,
        "median_retrieval_seconds": statistics.median(latencies),
        "logical_reported_tokens": logical_tokens,
        "new_reported_tokens": new_tokens,
        "retrieval_helper_calls": helper_calls,
        "retrieval_helper_cache_hits": helper_cache_hits,
        "hosted_estimated_cost": None
    }


def run_benchmark(questions_path, input_folder, index_folder, output_folder, config,
                  profile, progress_function=None):
    
    documents = load_corpus(input_folder)
    golden = load_golden(questions_path, documents)
    stored_index = load_index(index_folder)
    if stored_index["manifest"]["settings"].get("version") != 2:
        raise DataError("This benchmark requires the version 2 catalog/provenance index. Run desk ingest.")
    if profile is None:
        profile = stored_index["manifest"]["settings"]["profile"]
    helper_digests = {}
    for model_name in [RAG_REWRITE_MODEL, RAG_RERANK_MODEL, RAG_JUDGE_MODEL]:
        helper_digests[model_name] = ollama_model_digest(model_name, RAG_HELPER_BASE_URL)

    identity = {
        "golden": golden["fingerprint"],
        "index": stored_index["manifest"]["fingerprint"],
        "profile": profile,
        "provider": config.provider,
        "model": config.model_name,
        "base_url": config.base_url,
        "version": 2,
        "code_hash": measurement_code_hash(),
        "reference_date": datetime.date.today().isoformat(),
        "helper_digests": helper_digests
    }

    fingerprint = content_hash(identity)
    warmup_start = time.perf_counter()
    warmup_helpers = []
    warmup_errors = []
    query_texts = []
    for question in golden["questions"]:
        query = question["question"]
        if profile is not None and profile["rewrite"]:
            try:
                rewritten = rewrite_query(query, question.get("history", []))
                query = rewritten["query"]
                if rewritten["helper"] is not None:
                    warmup_helpers.append(rewritten["helper"])
            except DeskError as rewrite_error:
                warmup_errors.append({"id": question["id"], "error": str(rewrite_error)})
        query_texts.append(query)
    settings = stored_index["manifest"]["settings"]
    cached_embeddings(query_texts, settings["embedding_model"], settings["embedding_url"])
    warmup = {"seconds": time.perf_counter() - warmup_start, "helpers": warmup_helpers, "errors": warmup_errors}
    rows = []

    total_questions = len(golden["questions"])

    for question in golden["questions"]:
        row_path = os.path.join(
            output_folder,
            "questions",
            question["id"] + ".json"
        )

        row = None

        if os.path.exists(row_path):
            row = read_json(row_path)

            if row.get("benchmark_fingerprint") != fingerprint:
                row = None

        if row is None:
            if progress_function is not None:
                progress_function(
                    question["id"],
                    len(rows) + 1,
                    total_questions,
                    None
                )

            expected_ids = materialize_relevance(
                question,
                stored_index["chunks"],
                documents
            )

            row = benchmark_question(
                question,
                expected_ids,
                index_folder,
                profile,
                config
            )

            row["benchmark_fingerprint"] = fingerprint

            write_json(row_path, row)

        rows.append(row)

        if progress_function is not None:
            progress_function(
                question["id"],
                len(rows),
                total_questions,
                row
            )

    report = {
        "version": 2,
        "identity": identity,
        "fingerprint": fingerprint,
        "summary": summarize_benchmark(rows),
        "rows": rows,
        "warmup": warmup
    }

    report_path = os.path.join(output_folder, "report.json")

    write_json(report_path, report)

    return report

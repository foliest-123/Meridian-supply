import json
import re
import sys

from desk.pricing import estimate_cost_text, format_dollars
from desk.constants import PROVIDER_OLLAMA, TOOL_CALL_CITATION_PATTERN


def format_tool_answer(text, debug=False):
    if debug:
        return text
    return re.sub(TOOL_CALL_CITATION_PATTERN, "", text)


def print_retry_notice(attempt_number, wait_seconds, error):
    print(
        "Attempt " + str(attempt_number) + " failed: " + str(error)
        + " Retrying in " + str(round(wait_seconds, 1)) + " seconds...",
        file=sys.stderr,
    )


def build_footer_text(config, result):
    cost_text = estimate_cost_text(
        config.provider,
        config.model_name,
        result.input_tokens,
        result.output_tokens,
    )
    if hasattr(result, "agent_cost_dollars") and config.provider != PROVIDER_OLLAMA:
        cost_text = format_dollars(result.agent_cost_dollars)
    footer_text = (
        "--- model: " + config.model_name
        + " | input tokens: " + str(result.input_tokens)
        + " | output tokens: " + str(result.output_tokens)
        + " | latency: " + format(result.latency_seconds, ".2f") + "s"
        + " | est. cost: " + cost_text
        + " ---"
    )
    return footer_text


def print_agent_notice(message):
    print(message, file=sys.stderr, flush=True)


def print_agent_step(record):
    usage = record["usage"]
    prefix = "[agent step " + str(record["step"]) + "] "
    event = record["event"]
    if event == "tool":
        text = (str(record["tool"]) + " arguments=" + str(record["arguments"])
                + " result=" + str(record["result_size_bytes"]) + " bytes"
                + " ok=" + str(record["ok"]))
    elif event == "decision":
        text = record["status"] + ": " + record["message"]
    elif event == "discovery":
        text = "discovered " + str(record["tool_count"]) + " capabilities; schema/catalog tokens=" + str(record["discovery_tokens"])
    elif event == "end":
        text = record["status"] + ": " + record["reason"] + " | trace=" + record["trace_path"]
    else:
        text = "started run " + record["run_id"]
    print(prefix + text + " | tokens=" + str(usage["total_tokens"])
          + " | cost=" + format_dollars(usage["estimated_cost_dollars"]), file=sys.stderr, flush=True)


def print_retrieved_chunks(chunks):
    if len(chunks) > 0 and "retrieval_trace" in chunks[0]:
        trace = chunks[0]["retrieval_trace"]
        print("Original query: " + trace["original_query"], file=sys.stderr)
        print("Search query: " + trace["query"], file=sys.stderr)
        print("Retrieval trace: " + json.dumps(trace, ensure_ascii=False), file=sys.stderr)
    for chunk in chunks:
        print("[" + chunk["id"] + "] cosine=" + str(chunk.get("score", "not in dense shortlist")), file=sys.stderr)
        print(chunk["text"], file=sys.stderr)
        print(file=sys.stderr)


def print_benchmark_progress(question_id, completed, total, row):
    prefix = question_id + " " + str(completed) + "/" + str(total)
    if row is None:
        print(prefix + " started", file=sys.stderr, flush=True)
        return
    print(prefix + " Recall@5=" + format(row["recall_at_5"], ".3f")
          + " errors=" + str(len(row["errors"])), file=sys.stderr, flush=True)


def print_extraction_progress(email_id, status):
    print(email_id + ": " + status, file=sys.stderr)


def print_accuracy_report(report):
    for field_name in report["fields"]:
        field_report = report["fields"][field_name]
        print(field_name + ": " + str(field_report["correct"]) + "/" + str(field_report["denominator"])
              + " accuracy=" + str(field_report["accuracy"]))
    print("Line items: precision=" + str(report["line_precision"]) + " recall=" + str(report["line_recall"])
          + " F1=" + str(report["line_f1"]))
    print("Line denominators: predicted=" + str(report["line_predicted"]) + " expected=" + str(report["line_expected"])
          + " matches=" + str(report["line_matches"]))
    print("Whole email: " + str(report["whole_email_correct"]) + "/" + str(report["labeled_emails"])
          + " accuracy=" + str(report["whole_email_accuracy"]))
    print("Labeled needs review=" + str(report["needs_review"]) + " missing results=" + str(report["missing_results"]))
    print("Batch needs review=" + str(report["total_needs_review"]) + "/" + str(report["total_results"]))
    for group_name in report["confidence"]:
        group_report = report["confidence"][group_name]
        print("Mean confidence " + group_name + "=" + str(group_report["mean"])
              + " denominator=" + str(group_report["denominator"]))


def print_token_totals(conversation, result):
    turn_tokens = result.input_tokens + result.output_tokens
    session_tokens = conversation.input_tokens + conversation.output_tokens
    print(
        "Turn tokens: " + str(turn_tokens)
        + " | session input: " + str(conversation.input_tokens)
        + " | session output: " + str(conversation.output_tokens)
        + " | session total: " + str(session_tokens),
        file=sys.stderr,
    )

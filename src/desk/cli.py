import argparse
import json
import os
import sys

from desk.structured.batch import load_emails, read_jsonl, run_batch, verify_results
from desk.chat import run_chat_loop
from desk.config import load_config
from desk.constants import EXIT_CODE_FAILURE, OLLAMA_DEFAULT_BASE_URL, \
    RAG_DEFAULT_EMBEDDING_MODEL, RAG_DEFAULT_INDEX_FOLDER, RAG_DEFAULT_POLICY_FOLDER

from desk.display import build_footer_text
from desk.errors import DataError, DeskError

from desk.structured.evaluation import evaluate_results
from desk.structured.sku_check import check_skus, read_catalog_skus
from desk.structured.labeling import create_label_template, load_labels
from desk.settings import run_init_command

from desk.rag.grounded_answers import answer_from_documents, stream_answer_from_documents
from desk.rag.retrieval_metrics import evaluate_retrieval, load_retrieval_questions
from desk.rag.policy_retrieval import ingest_documents, retrieve_chunks
from desk.rag.vector_store import load_index


def add_model_options(command_parser):
    command_parser.add_argument(
        "--model", default=None, help="Model name for this run"
    )
    command_parser.add_argument(
        "--provider", default=None, help="ollama, bedrock or azure, for this run"
    )
    command_parser.add_argument(
        "--temperature", type=float, default=None,
        help="0.0 to 1.0. Lower is more predictable, higher is more varied.",
    )


def add_retrieval_options(command_parser):
    command_parser.add_argument("--index", default=RAG_DEFAULT_INDEX_FOLDER)
    command_parser.add_argument("--debug", action="store_true", help="Print retrieved chunks and cosine scores to stderr")


def build_argument_parser():
    argument_parser = argparse.ArgumentParser(prog="desk")
    subcommands = argument_parser.add_subparsers(dest="command", required=True)

    ask_command = subcommands.add_parser("ask", help="Ask a single question")
    ask_command.add_argument("question", help="Your question, in quotes")
    add_model_options(ask_command)
    add_retrieval_options(ask_command)

    chat_command = subcommands.add_parser("chat", help="Start an interactive chat")
    add_model_options(chat_command)
    add_retrieval_options(chat_command)

    subcommands.add_parser("init", help="Set up saved provider and model details")

    extract_command = subcommands.add_parser("extract", help="Extract structured email requests")
    extract_command.add_argument("--input", required=True)
    extract_command.add_argument("--output", default=os.path.join("runs", "latest", "results.jsonl"))
    extract_command.add_argument("--limit", type=int)
    extract_command.add_argument("--provider")
    extract_command.add_argument("--model")

    verify_command = subcommands.add_parser("verify-results", help="Validate every result row")
    verify_command.add_argument("--results", required=True)
    verify_command.add_argument("--input", help="Also verify that every selected input email has exactly one row")
    verify_command.add_argument("--limit", type=int, help="Check the first N input emails, matching extract --limit")

    label_command = subcommands.add_parser("label-template", help="Choose 15 emails and write blank hand labels")
    label_command.add_argument("--input", default=os.path.join("data", "emails"))
    label_command.add_argument("--output", default=os.path.join("", "labels", "labels.jsonl"))
    label_command.add_argument("--ids", default=os.path.join("", "labels", "email_ids.json"))

    evaluation_command = subcommands.add_parser("eval", help="Evaluate against hand labels")
    evaluation_command.add_argument("--results", required=True)
    evaluation_command.add_argument("--labels", required=True)

    sku_command = subcommands.add_parser("check-skus", help="Check extracted SKUs against the catalog")
    sku_command.add_argument("--results", required=True)
    sku_command.add_argument("--catalog", required=True)
    sku_command.add_argument("--input", default=os.path.join("data", "emails"))

    ingest_command = subcommands.add_parser("ingest", help="Embed Markdown policies into a local FAISS index")
    ingest_command.add_argument("--input", default=RAG_DEFAULT_POLICY_FOLDER)
    ingest_command.add_argument("--index", default=RAG_DEFAULT_INDEX_FOLDER)
    ingest_command.add_argument("--embedding-model", default=RAG_DEFAULT_EMBEDDING_MODEL)
    ingest_command.add_argument("--embedding-url", default=OLLAMA_DEFAULT_BASE_URL)
    ingest_command.add_argument("--force", action="store_true", help="Rebuild even when source documents are unchanged")

    retrieval_evaluation = subcommands.add_parser("retrieval-eval", help="Measure retrieval against known relevant chunks")
    retrieval_evaluation.add_argument("--questions", default=os.path.join("data", "retrieval_questions.json"))
    retrieval_evaluation.add_argument("--index", default=RAG_DEFAULT_INDEX_FOLDER)
    retrieval_evaluation.add_argument("--output", default=os.path.join("runs", "rag", "retrieval_report.json"))

    return argument_parser


def print_retrieved_chunks(chunks):
    for chunk in chunks:
        print("[" + chunk["id"] + "] cosine=" + format(chunk["score"], ".4f"), file=sys.stderr)
        print(chunk["text"], file=sys.stderr)
        print(file=sys.stderr)


def run_ask_command(question_text, model_override, provider_override, temperature_override,
                    index_folder=RAG_DEFAULT_INDEX_FOLDER, debug=False):
    config = load_config(model_override=model_override, provider_override=provider_override,
                         temperature_override=temperature_override)

    chunks = retrieve_chunks(question_text, index_folder)

    if debug:
        print_retrieved_chunks(chunks)

    result = answer_from_documents(config, question_text, chunks)
    print(result.answer_text)
    print(build_footer_text(config, result), file=sys.stderr)


def run_chat_command(model_override, provider_override, temperature_override,
                     index_folder=RAG_DEFAULT_INDEX_FOLDER, debug=False):
    config = load_config(model_override=model_override, provider_override=provider_override,
                         temperature_override=temperature_override)

    def stream_with_documents(configuration, messages):
        question = messages[-1]["content"]
        chunks = retrieve_chunks(question, index_folder)
        if debug:
            print_retrieved_chunks(chunks)
        events = stream_answer_from_documents(configuration, question, chunks, history=messages[:-1])
        try:
            for event in events:
                yield event
        finally:
            events.close()

    run_chat_loop(config, stream_function=stream_with_documents)


def run_ingest_command(arguments):
    result = ingest_documents(arguments.input, arguments.index, arguments.embedding_model,
                              arguments.embedding_url, force=arguments.force)
    print(json.dumps(result, indent=2))


def run_retrieval_evaluation(arguments):
    questions = load_retrieval_questions(arguments.questions)
    stored_index = load_index(arguments.index)
    available_chunk_ids = set()
    for chunk in stored_index["chunks"]:
        available_chunk_ids.add(chunk["id"])
    for question in questions:
        for expected_chunk in question["expected_chunks"]:
            if expected_chunk not in available_chunk_ids:
                raise DataError("Benchmark expects a missing chunk: " + expected_chunk)
    report = evaluate_retrieval(questions, arguments.index)
    report["index_fingerprint"] = stored_index["manifest"]["fingerprint"]
    report["index_settings"] = stored_index["manifest"]["settings"]
    output_folder = os.path.dirname(os.path.abspath(arguments.output))
    try:
        os.makedirs(output_folder, exist_ok=True)
        with open(arguments.output, "w", encoding="utf-8") as report_file:
            json.dump(report, report_file, indent=2)
    except OSError as write_error:
        raise DataError("Could not write retrieval report: " + str(write_error))
    print("Mean Recall@4: " + format(report["mean_recall_at_4"], ".2%"))
    print("Hit@4: " + format(report["hit_at_4"], ".2%"))
    print("MRR@4: " + format(report["mean_reciprocal_rank_at_4"], ".4f"))
    print("Answerable questions: " + str(report["answerable_questions"]))
    print("Details saved to " + arguments.output)


def print_extraction_progress(email_id, status):
    print(email_id + ": " + status, file=sys.stderr)


def run_extract_command(arguments):
    config = load_config(model_override=arguments.model, provider_override=arguments.provider)
    emails = load_emails(arguments.input, arguments.limit)
    counts = run_batch(emails, config, arguments.output, progress_function=print_extraction_progress)
    print(str(counts), file=sys.stderr)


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


def main():
    argument_parser = build_argument_parser()
    parsed_arguments = argument_parser.parse_args()

    try:
        if parsed_arguments.command == "ingest":
            run_ingest_command(parsed_arguments)
        if parsed_arguments.command == "retrieval-eval":
            run_retrieval_evaluation(parsed_arguments)
        if parsed_arguments.command == "check-skus":
            sku_report = check_skus(read_jsonl(parsed_arguments.results),
                                    read_catalog_skus(parsed_arguments.catalog),
                                    load_emails(parsed_arguments.input))
            print(json.dumps(sku_report, indent=2))

        if parsed_arguments.command == "label-template":
            selected_ids = create_label_template(parsed_arguments.input, parsed_arguments.output, parsed_arguments.ids)
            print("Blank labels written for " + str(len(selected_ids)) + " emails: " + parsed_arguments.output)

        if parsed_arguments.command == "eval":
            report = evaluate_results(read_jsonl(parsed_arguments.results), load_labels(parsed_arguments.labels))
            print_accuracy_report(report)

        if parsed_arguments.command == "extract":
            run_extract_command(parsed_arguments)

        if parsed_arguments.command == "verify-results":
            expected_ids = None
            if parsed_arguments.limit is not None and parsed_arguments.input is None:
                argument_parser.error("verify-results --limit requires --input")
            if parsed_arguments.input is not None:
                expected_ids = []
                for email in load_emails(parsed_arguments.input, parsed_arguments.limit):
                    expected_ids.append(email["email_id"])
            total = verify_results(read_jsonl(parsed_arguments.results), expected_ids)
            print(str(total) + " rows verified: every row is valid or needs_review")

        if parsed_arguments.command == "init":
            run_init_command()

        if parsed_arguments.command == "ask":
            run_ask_command(parsed_arguments.question, parsed_arguments.model,
                            parsed_arguments.provider, parsed_arguments.temperature,
                            parsed_arguments.index, parsed_arguments.debug)

        if parsed_arguments.command == "chat":
            run_chat_command(parsed_arguments.model, parsed_arguments.provider,
                             parsed_arguments.temperature, parsed_arguments.index,
                             parsed_arguments.debug)

    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.", file=sys.stderr)
        sys.exit(EXIT_CODE_FAILURE)

    except DeskError as desk_error:
        print("Error: " + str(desk_error), file=sys.stderr)
        sys.exit(EXIT_CODE_FAILURE)


if __name__ == "__main__":
    main()

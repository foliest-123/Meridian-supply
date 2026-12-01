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

from desk.rag.generation.grounded_answers import answer_from_documents, stream_answer_from_documents
from desk.rag.ingestion.index_builder import ingest_documents
from desk.rag.retrieval.search_pipeline import retrieve_with_details
from desk.rag.retrieval.vector_store import load_index
from desk.constants import RAG_ABLATION_FOLDER, RAG_GOLDEN_FILE, RAG_HELPER_MODEL, RAG_BENCHMARK_REQUEST_TIMEOUT_SECONDS
from desk.rag.evaluation.ablation import run_ablation
from desk.rag.shared.artifacts import write_json
from desk.rag.evaluation.benchmark import run_benchmark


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
    retrieval_evaluation.add_argument("--questions", default=RAG_GOLDEN_FILE)
    retrieval_evaluation.add_argument("--index", default=RAG_DEFAULT_INDEX_FOLDER)
    retrieval_evaluation.add_argument("--output", default=os.path.join("runs", "rag", "retrieval_report.json"))
    retrieval_evaluation.add_argument("--input", default=RAG_DEFAULT_POLICY_FOLDER)
    retrieval_evaluation.add_argument("--model")
    retrieval_evaluation.add_argument("--provider")
    
    ablation_command = subcommands.add_parser("rag-ablation", help="Measure each retrieval technique against the frozen golden set")
    ablation_command.add_argument("--questions", default=RAG_GOLDEN_FILE)
    ablation_command.add_argument("--input", default=RAG_DEFAULT_POLICY_FOLDER)
    ablation_command.add_argument("--output-dir", default=RAG_ABLATION_FOLDER)
    ablation_command.add_argument("--model")
    ablation_command.add_argument("--provider")

    return argument_parser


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


def run_ask_command(question_text, model_override, provider_override, temperature_override,
                    index_folder=RAG_DEFAULT_INDEX_FOLDER, debug=False):
    config = load_config(model_override=model_override, provider_override=provider_override,
                         temperature_override=temperature_override)

    retrieval = retrieve_with_details(question_text, index_folder)
    chunks = retrieval["chunks"]

    if debug:
        print("Retrieval trace: " + json.dumps(retrieval["trace"], ensure_ascii=False), file=sys.stderr)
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
        retrieval = retrieve_with_details(question, index_folder, history=messages[:-1])
        chunks = retrieval["chunks"]
        if debug:
            print("Retrieval trace: " + json.dumps(retrieval["trace"], ensure_ascii=False), file=sys.stderr)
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


def benchmark_configuration(arguments):
    provider = arguments.provider
    if provider is None:
        provider = "ollama"
    model = arguments.model
    if model is None and provider == "ollama":
        model = RAG_HELPER_MODEL
    configuration = load_config(model_override=model, provider_override=provider)
    configuration.request_timeout_seconds = RAG_BENCHMARK_REQUEST_TIMEOUT_SECONDS
    return configuration


def print_benchmark_progress(question_id, completed, total, row):
    prefix = question_id + " " + str(completed) + "/" + str(total)
    if row is None:
        print(prefix + " started", file=sys.stderr, flush=True)
        return
    print(prefix + " Recall@5=" + format(row["recall_at_5"], ".3f")
          + " errors=" + str(len(row["errors"])), file=sys.stderr, flush=True)


def run_retrieval_evaluation(arguments):
    stored_index = load_index(arguments.index)
    profile = stored_index["manifest"]["settings"].get("profile")
    output_folder = os.path.dirname(os.path.abspath(arguments.output))
    report = run_benchmark(arguments.questions, arguments.input, arguments.index, output_folder,
                           benchmark_configuration(arguments), profile, print_benchmark_progress)
    write_json(arguments.output, report)
    print(json.dumps(report["summary"], indent=2))
    print("Report saved to " + arguments.output)


def run_ablation_command(arguments):
    result = run_ablation(arguments.questions, arguments.input, arguments.output_dir,
                          benchmark_configuration(arguments), print_benchmark_progress)
    print(json.dumps(result["selected"], indent=2))
    print("Ablation table: " + os.path.join(arguments.output_dir, "ablation.md"))
    selected = result["selected"]
    if selected["deployment_ready"]:
        ingest_documents(arguments.input, RAG_DEFAULT_INDEX_FOLDER,
                         RAG_DEFAULT_EMBEDDING_MODEL, OLLAMA_DEFAULT_BASE_URL, profile=selected["profile"])
        print("Selected measured profile deployed to the default index.")
    else:
        print("Evaluation is incomplete or contains errors; the active profile and default index were not replaced.")
    if not selected["target_met"]:
        print("Recall@5 target 0.85 was not reached. See the ablation report; do not mark this target complete.")
    print("Human review file: " + selected["manual_spot_check"])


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
        if parsed_arguments.command == "rag-ablation":
            run_ablation_command(parsed_arguments)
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

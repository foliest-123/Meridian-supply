import argparse
import json
import os
import sys

from desk.structured.batch import load_emails, read_jsonl, run_batch, verify_results
from desk.chat import run_chat_loop
from desk.config import load_config
from desk.constants import *
from desk.display import build_footer_text, print_accuracy_report, \
                         print_benchmark_progress, print_extraction_progress
from desk.errors import DataError, DeskError

from desk.structured.evaluation import evaluate_results
from desk.structured.sku_check import check_skus, read_catalog_skus
from desk.structured.labeling import create_label_template, load_labels
from desk.settings import run_init_command

from desk.tools.tool_workflow import answer_with_tools, stream_tool_answer
from desk.mcp.mcp_client import MCPClient
from desk.tokenization import count_text_tokens
from desk.rag.ingestion.index_builder import ingest_documents
from desk.rag.retrieval.vector_store import load_index
from desk.rag.evaluation.ablation import run_ablation
from desk.rag.shared.artifacts import default_profile, write_json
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


def add_agent_options(command_parser):
    command_parser.add_argument("--mcp-config", help="MCP server configuration file")
    command_parser.add_argument("--debug", action="store_true", help="Include full tool results and retrieval details in the agent trace")
    command_parser.add_argument("--max-steps", type=int, default=AGENT_MAX_STEPS, help="Maximum agent decisions per turn")
    command_parser.add_argument("--max-tokens", type=int, default=AGENT_MAX_TOKENS, help="Total model token budget per turn")
    command_parser.add_argument("--max-cost", type=float, default=AGENT_MAX_COST_DOLLARS, help="Estimated model cost limit in USD per turn")
    command_parser.add_argument("--timeout", type=float, default=AGENT_TIMEOUT_SECONDS, help="Agent wall-clock limit in seconds per turn")


def build_argument_parser():
    argument_parser = argparse.ArgumentParser(prog="desk")
    subcommands = argument_parser.add_subparsers(dest="command", required=True)

    ask_command = subcommands.add_parser("ask", help="Ask a single question")
    ask_command.add_argument("question", help="Your question, in quotes")
    add_model_options(ask_command)
    add_agent_options(ask_command)

    chat_command = subcommands.add_parser("chat", help="Start an interactive chat")
    add_model_options(chat_command)
    add_agent_options(chat_command)

    mcp_list_command = subcommands.add_parser("mcp-list", help="Discover MCP tools, resources, prompts and schema token overhead without a model call")
    mcp_list_command.add_argument("--mcp-config")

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

    ingest_command = subcommands.add_parser("ingest", help="Embed Markdown and PDF policies into a local FAISS index")
    ingest_command.add_argument("--input", default=os.path.join(*RAG_DEFAULT_POLICY_FOLDER_PARTS))
    ingest_command.add_argument("--index", default=os.path.join(*RAG_DEFAULT_INDEX_FOLDER_PARTS))
    ingest_command.add_argument("--embedding-model", default=RAG_DEFAULT_EMBEDDING_MODEL)
    ingest_command.add_argument("--embedding-url", default=OLLAMA_DEFAULT_BASE_URL)
    ingest_command.add_argument("--force", action="store_true", help="Rebuild even when source documents are unchanged")

    retrieval_evaluation = subcommands.add_parser("retrieval-eval", help="Measure retrieval against known relevant chunks")
    retrieval_evaluation.add_argument("--questions", default=os.path.join(*RAG_GOLDEN_FILE_PARTS))
    retrieval_evaluation.add_argument("--index", default=os.path.join(*RAG_DEFAULT_INDEX_FOLDER_PARTS))
    retrieval_evaluation.add_argument("--output", default=os.path.join("runs", "rag", "retrieval_report.json"))
    retrieval_evaluation.add_argument("--input", default=os.path.join(*RAG_DEFAULT_POLICY_FOLDER_PARTS))
    retrieval_evaluation.add_argument("--model")
    retrieval_evaluation.add_argument("--provider")
    
    ablation_command = subcommands.add_parser("rag-ablation", help="Measure each retrieval technique against the frozen golden set")
    ablation_command.add_argument("--questions", default=os.path.join(*RAG_GOLDEN_FILE_PARTS))
    ablation_command.add_argument("--input", default=os.path.join(*RAG_DEFAULT_POLICY_FOLDER_PARTS))
    ablation_command.add_argument("--output-dir", default=os.path.join(*RAG_ABLATION_FOLDER_PARTS))
    ablation_command.add_argument("--model")
    ablation_command.add_argument("--provider")

    return argument_parser


def run_ask_command(question_text, model_override, provider_override, temperature_override,
                    mcp_config=None, debug=False,
                    max_steps=AGENT_MAX_STEPS, max_tokens=AGENT_MAX_TOKENS,
                    max_cost=AGENT_MAX_COST_DOLLARS, timeout=AGENT_TIMEOUT_SECONDS):
    config = load_config(model_override=model_override, provider_override=provider_override,
                         temperature_override=temperature_override)

    result = answer_with_tools(config, question_text, mcp_config, debug=debug,
                               max_steps=max_steps, max_tokens=max_tokens, max_cost=max_cost, timeout=timeout)
    print(result.answer_text)
    print(build_footer_text(config, result), file=sys.stderr)


def run_chat_command(model_override, provider_override, temperature_override,
                     mcp_config=None, debug=False,
                     max_steps=AGENT_MAX_STEPS, max_tokens=AGENT_MAX_TOKENS,
                     max_cost=AGENT_MAX_COST_DOLLARS, timeout=AGENT_TIMEOUT_SECONDS):
    config = load_config(model_override=model_override, provider_override=provider_override,
                         temperature_override=temperature_override)

    def stream_with_tools(configuration, messages):
        question = messages[-1]["content"]
        events = stream_tool_answer(configuration, question, mcp_config, history=messages[:-1],
                                    mcp_client=mcp_client, debug=debug, max_steps=max_steps,
                                    max_tokens=max_tokens, max_cost=max_cost, timeout=timeout)
        try:
            for event in events:
                yield event
        finally:
            events.close()

    with MCPClient(mcp_config) as mcp_client:
        run_chat_loop(config, stream_function=stream_with_tools)


def run_mcp_list(arguments):
    with MCPClient(arguments.mcp_config) as client:
        catalog = {"tools": client.describe_tools(), "catalog": client.describe_servers()}
        catalog["discovery_tokens"] = count_text_tokens(json.dumps(catalog))
        print(json.dumps(catalog, ensure_ascii=False, indent=2))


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


def run_retrieval_evaluation(arguments):
    stored_index = load_index(arguments.index)
    profile = default_profile()
    profile["structure"] = stored_index["manifest"]["settings"]["profile"]["structure"]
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
    print("Ablation is measurement-only. Normal Ask and Chat settings were not changed.")
    if not selected["target_met"]:
        print("Recall@5 target 0.85 was not reached. See the ablation report; do not mark this target complete.")
    print("Human review file: " + selected["manual_spot_check"])


def run_extract_command(arguments):
    config = load_config(model_override=arguments.model, provider_override=arguments.provider)
    emails = load_emails(arguments.input, arguments.limit)
    counts = run_batch(emails, config, arguments.output, progress_function=print_extraction_progress)
    print(str(counts), file=sys.stderr)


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
                            parsed_arguments.mcp_config, parsed_arguments.debug,
                            max_steps=parsed_arguments.max_steps, max_tokens=parsed_arguments.max_tokens,
                            max_cost=parsed_arguments.max_cost, timeout=parsed_arguments.timeout)

        if parsed_arguments.command == "chat":
            run_chat_command(parsed_arguments.model, parsed_arguments.provider,
                             parsed_arguments.temperature, parsed_arguments.mcp_config,
                             parsed_arguments.debug,
                             max_steps=parsed_arguments.max_steps, max_tokens=parsed_arguments.max_tokens,
                             max_cost=parsed_arguments.max_cost, timeout=parsed_arguments.timeout)

        if parsed_arguments.command == "mcp-list":
            run_mcp_list(parsed_arguments)

    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.", file=sys.stderr)
        sys.exit(EXIT_CODE_FAILURE)

    except DeskError as desk_error:
        print("Error: " + str(desk_error), file=sys.stderr)
        sys.exit(EXIT_CODE_FAILURE)


if __name__ == "__main__":
    main()

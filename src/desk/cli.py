import argparse
import sys

from desk.batch import load_emails, read_jsonl, run_batch, verify_results
from desk.chat import run_chat_loop
from desk.client import ask_model
from desk.config import load_config
from desk.constants import EXIT_CODE_FAILURE
from desk.display import build_footer_text, print_retry_notice
from desk.errors import DeskError
from desk.evaluation import create_label_template, evaluate_results, load_labels
import os
from desk.retry import call_with_retry
from desk.settings import run_init_command
from desk.sku_check import check_skus, read_catalog_skus
import json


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


def build_argument_parser():
    argument_parser = argparse.ArgumentParser(prog="desk")
    subcommands = argument_parser.add_subparsers(dest="command", required=True)

    ask_command = subcommands.add_parser("ask", help="Ask a single question")
    ask_command.add_argument("question", help="Your question, in quotes")
    add_model_options(ask_command)

    chat_command = subcommands.add_parser("chat", help="Start an interactive chat")
    add_model_options(chat_command)

    subcommands.add_parser("init", help="Set up saved provider and model details")

    extract_command = subcommands.add_parser("extract", help="Extract structured email requests")
    extract_command.add_argument("--input", required=True)
    extract_command.add_argument("--output", default="results.jsonl")
    extract_command.add_argument("--limit", type=int)
    extract_command.add_argument("--provider")
    extract_command.add_argument("--model")
    verify_command = subcommands.add_parser("verify-results", help="Validate every result row")
    verify_command.add_argument("--results", required=True)

    label_command = subcommands.add_parser("label-template", help="Choose 15 emails and write blank hand labels")
    label_command.add_argument("--input", default=os.path.join("data", "emails"))
    label_command.add_argument("--output", default=os.path.join("data", "labels.jsonl"))
    label_command.add_argument("--ids", default=os.path.join("data", "label_ids.json"))
    evaluation_command = subcommands.add_parser("eval", help="Evaluate against hand labels")
    evaluation_command.add_argument("--results", required=True)
    evaluation_command.add_argument("--labels", required=True)

    sku_command = subcommands.add_parser("check-skus", help="Check extracted SKUs against the catalog")
    sku_command.add_argument("--results", required=True)
    sku_command.add_argument("--catalog", required=True)
    sku_command.add_argument("--input", default=os.path.join("data", "emails"))

    return argument_parser


def run_ask_command(question_text, model_override, provider_override, temperature_override):
    config = load_config(model_override=model_override, provider_override=provider_override,
                         temperature_override=temperature_override)
    def make_one_request():
        return ask_model(config, question_text)

    result = call_with_retry(make_one_request, notify_function=print_retry_notice)

    print(result.answer_text)
    print(build_footer_text(config, result), file=sys.stderr)


def run_chat_command(model_override, provider_override, temperature_override):
    config = load_config(model_override=model_override, provider_override=provider_override,
                         temperature_override=temperature_override)
    
    run_chat_loop(config)


def print_extraction_progress(email_id, status):
    print(email_id + ": " + status, file=sys.stderr)


def run_extract_command(arguments):
    config = load_config(model_override=arguments.model, provider_override=arguments.provider)
    emails = load_emails(arguments.input, arguments.limit)
    counts = run_batch(emails, config, arguments.output, progress_function=print_extraction_progress)
    print(str(counts), file=sys.stderr)


def print_accuracy_report(report):
    for field_name, field_report in report["fields"].items():
        print(field_name + ": " + str(field_report["correct"]) + "/" + str(field_report["denominator"])
              + " accuracy=" + str(field_report["accuracy"]))
    print("Line items: precision=" + str(report["line_precision"]) + " recall=" + str(report["line_recall"])
          + " F1=" + str(report["line_f1"]))
    print("Line denominators: predicted=" + str(report["line_predicted"]) + " expected=" + str(report["line_expected"])
          + " matches=" + str(report["line_matches"]))
    print("Whole email: " + str(report["whole_email_correct"]) + "/" + str(report["labeled_emails"])
          + " accuracy=" + str(report["whole_email_accuracy"]))
    print("Needs review=" + str(report["needs_review"]) + " missing results=" + str(report["missing_results"]))
    for group_name, group_report in report["confidence"].items():
        print("Mean confidence " + group_name + "=" + str(group_report["mean"])
              + " denominator=" + str(group_report["denominator"]))


def main():
    argument_parser = build_argument_parser()
    parsed_arguments = argument_parser.parse_args()

    try:
        if parsed_arguments.command == "check-skus":
            sku_report = check_skus(
                read_jsonl(parsed_arguments.results), read_catalog_skus(parsed_arguments.catalog),
                load_emails(parsed_arguments.input),
            )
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
            total = verify_results(read_jsonl(parsed_arguments.results))
            print(str(total) + " rows verified: every row is valid or needs_review")
        if parsed_arguments.command == "init":
            run_init_command()
        
        if parsed_arguments.command == "ask":
            run_ask_command(parsed_arguments.question, parsed_arguments.model,
                            parsed_arguments.provider, parsed_arguments.temperature)
        
        if parsed_arguments.command == "chat":
            run_chat_command(parsed_arguments.model, parsed_arguments.provider,
                             parsed_arguments.temperature)
            
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.", file=sys.stderr)
        sys.exit(EXIT_CODE_FAILURE)

    except DeskError as desk_error:
        print("Error: " + str(desk_error), file=sys.stderr)
        sys.exit(EXIT_CODE_FAILURE)


if __name__ == "__main__":
    main()

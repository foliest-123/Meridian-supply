import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src"))

from desk.structured.batch import load_emails, read_jsonl, run_batch
from desk.structured.comparison import summarize_model_run
from desk.config import load_config
from desk.errors import DeskError
from desk.structured.labeling import load_labels


def display_value(value):
    if value is None:
        return "n/a"
    return str(round(value, 6))


def main():
    parser = argparse.ArgumentParser(description="Run the same emails with selected models")
    parser.add_argument("--provider", default="ollama")
    parser.add_argument("--models", nargs="+", required=True)
    parser.add_argument("--input", default=os.path.join("data", "emails"))
    parser.add_argument("--output-dir", default=os.path.join("runs", "comparison"))
    parser.add_argument("--labels")
    parser.add_argument("--limit", type=int)
    arguments = parser.parse_args()
    try:
        labels = None
        if arguments.labels is not None:
            labels = load_labels(arguments.labels)
        emails = load_emails(arguments.input, arguments.limit)
        print("model | valid % | repaired % | needs review | accuracy | avg tokens | cost/email")
        model_index = 0
        for model_name in arguments.models:
            model_index = model_index + 1
            configuration = load_config(model_override=model_name, provider_override=arguments.provider)
            output_path = os.path.join(arguments.output_dir, "model_" + str(model_index), "results.jsonl")
            run_batch(emails, configuration, output_path)
            summary = summarize_model_run(read_jsonl(output_path), labels)
            display_fields = [model_name]
            for field_name in ["valid_percent", "repaired_percent", "needs_review", "accuracy", "average_tokens", "cost_per_email"]:
                display_fields.append(display_value(summary[field_name]))
            print(" | ".join(display_fields))
    except DeskError as error:
        print("Error: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

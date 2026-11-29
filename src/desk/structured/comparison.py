
from desk.structured.evaluation import evaluate_results


def summarize_model_run(rows, labels=None):
    total_emails = len(rows)

    status_counts = {
        "valid": 0,
        "repaired": 0,
        "needs_review": 0
    }

    total_tokens = 0
    total_cost = 0.0
    all_costs_available = True

    for result in rows:
        status = result["status"]
        status_counts[status] += 1

        input_tokens = result["input_tokens"]
        output_tokens = result["output_tokens"]

        total_tokens += input_tokens + output_tokens

        estimated_cost = result["estimated_cost"]

        if estimated_cost is None:
            all_costs_available = False
        else:
            total_cost += estimated_cost

    summary = {
        "valid_percent": None,
        "repaired_percent": None,
        "needs_review": status_counts["needs_review"],
        "accuracy": None,
        "average_tokens": None,
        "cost_per_email": None
    }

    if total_emails > 0:
        summary["valid_percent"] = (
            100 * status_counts["valid"] / total_emails
        )

        summary["repaired_percent"] = (
            100 * status_counts["repaired"] / total_emails
        )

        summary["average_tokens"] = total_tokens / total_emails

        if all_costs_available:
            summary["cost_per_email"] = total_cost / total_emails

    if labels is not None:
        evaluation_results = evaluate_results(rows, labels)

        summary["accuracy"] = evaluation_results["whole_email_accuracy"]

    return summary

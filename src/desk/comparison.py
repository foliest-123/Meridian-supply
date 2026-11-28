from desk.evaluation import evaluate_results


def summarize_model_run(rows, labels=None):
    total = len(rows)
    counts = {"valid": 0, "repaired": 0, "needs_review": 0}
    total_tokens = 0
    total_cost = 0.0
    known_costs = True
    for row in rows:
        counts[row["status"]] = counts[row["status"]] + 1
        total_tokens = total_tokens + row["input_tokens"] + row["output_tokens"]
        if row["estimated_cost"] is None:
            known_costs = False
        else:
            total_cost = total_cost + row["estimated_cost"]
    summary = {"valid_percent": None, "repaired_percent": None, "needs_review": counts["needs_review"],
               "accuracy": None, "average_tokens": None, "cost_per_email": None}
    if total > 0:
        summary["valid_percent"] = 100 * counts["valid"] / total
        summary["repaired_percent"] = 100 * counts["repaired"] / total
        summary["average_tokens"] = total_tokens / total
        if known_costs:
            summary["cost_per_email"] = total_cost / total
    if labels is not None:
        summary["accuracy"] = evaluate_results(rows, labels)["whole_email_accuracy"]
    return summary


import json

from desk.structured.batch import verify_results
from desk.constants import EVALUATION_FIELDS


def normalize_text(value):
    if value is None:
        return None

    return " ".join(value.casefold().split())


def get_field_value(data, field_name):
    if field_name.startswith("customer."):
        customer_field_name = field_name.split(".")[1]

        return normalize_text(data["customer"][customer_field_name])

    if field_name == "secondary_intents":
        return set(data[field_name])

    return data[field_name]


def create_line_item_key(line_item):
    result = {}
    sku = normalize_text(line_item["sku"])
    description = normalize_text(line_item["description"])
    quantity = float(line_item["quantity"])
    order_unit = line_item["unit"]

    result["sku"] = sku
    result["description"] = description
    result["quantity"] = quantity
    result["unit"] = order_unit
    result = json.dumps(result, sort_keys=True)

    return result


def count_line_item_matches(expected_items, actual_items):
    unmatched_actual_items = []

    for actual_item in actual_items:
        unmatched_actual_items.append(
            create_line_item_key(actual_item)
        )

    matching_item_count = 0

    for expected_item in expected_items:
        expected_item_key = create_line_item_key(expected_item)

        if expected_item_key in unmatched_actual_items:
            matching_item_count += 1
            unmatched_actual_items.remove(expected_item_key)

    return matching_item_count


def calculate_ratio(numerator, denominator):
    if denominator == 0:
        return None

    return numerator / denominator


def create_field_counts(label_count):
    field_counts = {}

    for field_name in EVALUATION_FIELDS:
        field_counts[field_name] = {
            "correct": 0,
            "denominator": label_count
        }

    return field_counts


def create_evaluation_totals(results, labels):
    needs_review_count = 0

    for result in results:
        if result["status"] == "needs_review":
            needs_review_count += 1

    return {
        "total_results": len(results),
        "total_needs_review": needs_review_count,
        "labeled_emails": len(labels),
        "needs_review": 0,
        "missing_results": 0,
        "whole_email_correct": 0,
        "line_matches": 0,
        "line_predicted": 0,
        "line_expected": 0,
    }


def create_results_by_id(results):
    results_by_id = {}

    for result in results:
        results_by_id[result["email_id"]] = result

    return results_by_id


def compare_email_fields(expected_data, actual_data, field_counts):
    whole_email_matches = True

    for field_name in EVALUATION_FIELDS:
        expected_value = get_field_value(expected_data, field_name)
        actual_value = get_field_value(actual_data, field_name)

        if expected_value == actual_value:
            field_counts[field_name]["correct"] += 1
        else:
            whole_email_matches = False

    return whole_email_matches


def evaluate_line_items(expected_data, actual_data, totals):
    expected_items = expected_data["line_items"]
    actual_items = actual_data["line_items"]

    matching_item_count = count_line_item_matches(expected_items, actual_items)

    totals["line_matches"] += matching_item_count
    totals["line_predicted"] += len(actual_items)

    if matching_item_count != len(expected_items):
        return False

    if matching_item_count != len(actual_items):
        return False

    return True


def evaluate_single_label(label, results_by_id, field_counts, totals, confidence_sums, confidence_counts):
    expected_data = label["data"]

    totals["line_expected"] += len(expected_data["line_items"])

    email_id = label["email_id"]
    result = results_by_id.get(email_id)

    if result is None:
        totals["missing_results"] += 1
        return

    if result["status"] == "needs_review":
        totals["needs_review"] += 1
        return

    actual_data = result["data"]

    whole_email_matches = compare_email_fields(expected_data, actual_data, field_counts)

    line_items_match = evaluate_line_items(expected_data, actual_data, totals)

    if not line_items_match:
        whole_email_matches = False

    confidence_group = "incorrect"

    if whole_email_matches:
        totals["whole_email_correct"] += 1
        confidence_group = "correct"

    confidence_sums[confidence_group] += actual_data["confidence"]
    confidence_counts[confidence_group] += 1


def calculate_field_accuracies(field_counts, label_count):
    for field_name in field_counts:
        correct_count = field_counts[field_name]["correct"]
        field_counts[field_name]["accuracy"] = calculate_ratio(correct_count, label_count)

    return field_counts


def calculate_evaluation_metrics(totals, label_count):
    totals["line_precision"] = calculate_ratio(totals["line_matches"], totals["line_predicted"])

    totals["line_recall"] = calculate_ratio(totals["line_matches"], totals["line_expected"])

    totals["line_f1"] = calculate_ratio(2 * totals["line_matches"],
                                        totals["line_predicted"] + totals["line_expected"])

    totals["whole_email_accuracy"] = calculate_ratio(totals["whole_email_correct"], label_count)


def calculate_confidence_metrics(confidence_sums, confidence_counts):
    confidence_results = {}

    for confidence_group in confidence_counts:
        confidence_results[confidence_group] = {
            "mean": calculate_ratio(
                confidence_sums[confidence_group],
                confidence_counts[confidence_group]
            ),
            "denominator": confidence_counts[confidence_group]
        }

    return confidence_results


def evaluate_results(results, labels):
    if results:
        verify_results(results)

    label_count = len(labels)

    results_by_id = create_results_by_id(results)

    field_counts = create_field_counts(label_count)

    totals = create_evaluation_totals(results, labels)

    confidence_sums = {
        "correct": 0.0,
        "incorrect": 0.0
    }

    confidence_counts = {
        "correct": 0,
        "incorrect": 0
    }

    for label in labels:
        evaluate_single_label(label, results_by_id, field_counts, totals, confidence_sums,
                              confidence_counts)

    calculate_field_accuracies(field_counts, label_count)

    totals["fields"] = field_counts

    calculate_evaluation_metrics(totals, label_count)

    totals["confidence"] = calculate_confidence_metrics(confidence_sums, confidence_counts)

    return totals

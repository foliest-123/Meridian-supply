import json
import os
import random

from pydantic import ValidationError

from desk.batch import load_emails, read_jsonl, verify_results, write_json_line
from desk.constants import EVALUATION_FIELDS, LABEL_RANDOM_SEED, LABEL_SAMPLE_SIZE
from desk.errors import DataError
from desk.order_schema import OrderRequest


def blank_label_data():
    return {
        "customer": {"name": None, "email": None, "company": None},
        "intent": None, "secondary_intents": [], "line_items": [],
        "requested_date": None, "urgency": None, "confidence": None,
    }


def create_label_template(input_folder, labels_path, ids_path):
    emails = load_emails(input_folder)
    if len(emails) < LABEL_SAMPLE_SIZE:
        raise DataError("At least " + str(LABEL_SAMPLE_SIZE) + " emails are required")
    if os.path.abspath(labels_path) == os.path.abspath(ids_path):
        raise DataError("Labels and ID manifest need different paths")
    if os.path.exists(labels_path) or os.path.exists(ids_path):
        raise DataError("Label files already exist; choose new paths to avoid replacing hand labels")
    all_email_ids = []
    for email in emails:
        all_email_ids.append(email["email_id"])
    selected_ids = sorted(random.Random(LABEL_RANDOM_SEED).sample(all_email_ids, LABEL_SAMPLE_SIZE))
    try:
        for output_path in [labels_path, ids_path]:
            folder_path = os.path.dirname(os.path.abspath(output_path))
            os.makedirs(folder_path, exist_ok=True)
        with open(ids_path, "x", encoding="utf-8") as ids_file:
            json.dump({"seed": LABEL_RANDOM_SEED, "email_ids": selected_ids}, ids_file, indent=2)
        with open(labels_path, "x", encoding="utf-8") as labels_file:
            for email_id in selected_ids:
                write_json_line(labels_file, {"email_id": email_id, "data": blank_label_data()})
    except OSError as write_error:
        raise DataError("Could not write labeling files: " + str(write_error))
    return selected_ids


def load_labels(labels_path):
    labels = read_jsonl(labels_path)
    if len(labels) == 0:
        raise DataError("No labels in " + labels_path)
    for label in labels:
        try:
            validated_data = OrderRequest.model_validate(label.get("data"))
        except ValidationError as validation_error:
            raise DataError(labels_path + " line " + str(label["_line_number"]) + ": " + str(validation_error))
        label["data"] = validated_data.model_dump()
    return labels


def normalize_text(value):
    if value is None:
        return None
    return " ".join(value.casefold().split())


def field_value(data, field_name):
    if field_name.startswith("customer."):
        customer_field = field_name.split(".")[1]
        return normalize_text(data["customer"][customer_field])
    if field_name == "secondary_intents":
        return set(data[field_name])
    return data[field_name]


def line_item_key(line_item):
    normalized_item = {
        "sku": normalize_text(line_item["sku"]),
        "description": normalize_text(line_item["description"]),
        "quantity": float(line_item["quantity"]),
        "unit": line_item["unit"],
    }
    return json.dumps(normalized_item, sort_keys=True)


def count_line_item_matches(expected_items, actual_items):
    remaining_keys = []
    for actual_item in actual_items:
        remaining_keys.append(line_item_key(actual_item))
    matches = 0
    for expected_item in expected_items:
        expected_key = line_item_key(expected_item)
        if expected_key in remaining_keys:
            matches = matches + 1
            remaining_keys.remove(expected_key)
    return matches


def calculate_ratio(numerator, denominator):
    if denominator == 0:
        return None
    return numerator / denominator


def evaluate_results(results, labels):
    verify_results(results)
    results_by_id = {}
    for result in results:
        results_by_id[result["email_id"]] = result
    field_counts = {}
    for field_name in EVALUATION_FIELDS:
        field_counts[field_name] = {"correct": 0, "denominator": len(labels)}
    totals = {
        "labeled_emails": len(labels), "needs_review": 0, "missing_results": 0,
        "whole_email_correct": 0, "line_matches": 0, "line_predicted": 0, "line_expected": 0,
    }
    confidence_sums = {"correct": 0.0, "incorrect": 0.0}
    confidence_counts = {"correct": 0, "incorrect": 0}
    for label in labels:
        expected_data = label["data"]
        totals["line_expected"] = totals["line_expected"] + len(expected_data["line_items"])
        result = results_by_id.get(label["email_id"])
        if result is None:
            totals["missing_results"] = totals["missing_results"] + 1
            continue
        if result["status"] == "needs_review":
            totals["needs_review"] = totals["needs_review"] + 1
            continue
        actual_data = result["data"]
        whole_email_matches = True
        for field_name in EVALUATION_FIELDS:
            if field_value(expected_data, field_name) == field_value(actual_data, field_name):
                field_counts[field_name]["correct"] = field_counts[field_name]["correct"] + 1
            else:
                whole_email_matches = False
        item_matches = count_line_item_matches(expected_data["line_items"], actual_data["line_items"])
        totals["line_matches"] = totals["line_matches"] + item_matches
        totals["line_predicted"] = totals["line_predicted"] + len(actual_data["line_items"])
        if item_matches != len(expected_data["line_items"]) or item_matches != len(actual_data["line_items"]):
            whole_email_matches = False
        confidence_group = "incorrect"
        if whole_email_matches:
            totals["whole_email_correct"] = totals["whole_email_correct"] + 1
            confidence_group = "correct"
        confidence_sums[confidence_group] = confidence_sums[confidence_group] + actual_data["confidence"]
        confidence_counts[confidence_group] = confidence_counts[confidence_group] + 1
    for field_name in field_counts:
        field_counts[field_name]["accuracy"] = calculate_ratio(field_counts[field_name]["correct"], len(labels))
    totals["fields"] = field_counts
    totals["line_precision"] = calculate_ratio(totals["line_matches"], totals["line_predicted"])
    totals["line_recall"] = calculate_ratio(totals["line_matches"], totals["line_expected"])
    totals["line_f1"] = calculate_ratio(2 * totals["line_matches"], totals["line_predicted"] + totals["line_expected"])
    totals["whole_email_accuracy"] = calculate_ratio(totals["whole_email_correct"], len(labels))
    totals["confidence"] = {}
    for confidence_group in confidence_counts:
        totals["confidence"][confidence_group] = {
            "mean": calculate_ratio(confidence_sums[confidence_group], confidence_counts[confidence_group]),
            "denominator": confidence_counts[confidence_group],
        }
    return totals

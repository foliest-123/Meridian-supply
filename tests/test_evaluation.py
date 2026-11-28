import copy
import json

import pytest

from desk.errors import DataError
from desk.evaluation import count_line_item_matches, create_label_template, evaluate_results, load_labels


def test_all_metrics_and_review_denominators(good_order):
    labels = [{"email_id": "one", "data": good_order}, {"email_id": "two", "data": good_order}]
    predicted = copy.deepcopy(good_order)
    predicted["customer"]["email"] = "  BUYER@example.test  "
    results = [{"email_id": "one", "status": "valid", "data": predicted},
               {"email_id": "two", "status": "needs_review", "data": None}]
    report = evaluate_results(results, labels)
    for field_report in report["fields"].values():
        assert field_report["correct"] == 1
        assert field_report["denominator"] == 2
    assert report["line_precision"] == 1
    assert report["line_recall"] == 0.5
    assert report["line_f1"] == pytest.approx(2 / 3)
    assert report["whole_email_accuracy"] == 0.5
    assert report["confidence"]["correct"]["mean"] == 0.9
    assert report["confidence"]["incorrect"]["mean"] is None
    assert report["needs_review"] == 1


def test_wrong_fields_and_secondary_set_match(good_order):
    predicted = copy.deepcopy(good_order)
    predicted["intent"] = "complaint"
    predicted["urgency"] = "urgent"
    predicted["requested_date"] = "2026-12-01"
    predicted["customer"] = {"name": "Wrong", "email": "wrong@example.test", "company": "Wrong"}
    predicted["secondary_intents"] = ["status", "return"]
    expected = copy.deepcopy(good_order)
    expected["secondary_intents"] = ["return", "status"]
    report = evaluate_results([{"email_id": "one", "status": "repaired", "data": predicted}], [{"email_id": "one", "data": expected}])
    for field_name in ["intent", "urgency", "requested_date", "customer.name", "customer.email", "customer.company"]:
        assert report["fields"][field_name]["correct"] == 0
    assert report["fields"]["secondary_intents"]["correct"] == 1
    assert report["whole_email_correct"] == 0
    assert report["confidence"]["incorrect"]["denominator"] == 1


def test_line_items_are_exact_multiset_matches(good_order):
    item = good_order["line_items"][0]
    assert count_line_item_matches([item, item], [item]) == 1
    wrong_item = dict(item)
    wrong_item["quantity"] = 13
    assert count_line_item_matches([item], [wrong_item]) == 0
    wrong_item = dict(item)
    wrong_item["sku"] = "207"
    assert count_line_item_matches([item], [wrong_item]) == 0


def test_missing_result_is_wrong(good_order):
    report = evaluate_results([], [{"email_id": "missing", "data": good_order}])
    assert report["whole_email_accuracy"] == 0
    assert report["missing_results"] == 1


def test_blank_labels_rejected_with_line(tmp_path):
    input_folder = tmp_path / "emails"
    input_folder.mkdir()
    for email_number in range(30):
        (input_folder / (str(email_number) + ".md")).write_text("Fixture email")
    labels_path = str(tmp_path / "labels.jsonl")
    ids_path = str(tmp_path / "ids.json")
    first_ids = create_label_template(str(input_folder), labels_path, ids_path)
    second_ids = create_label_template(str(input_folder), str(tmp_path / "second.jsonl"), str(tmp_path / "second_ids.json"))
    assert first_ids == second_ids
    assert len(first_ids) == 15
    with pytest.raises(DataError, match="line 1"):
        load_labels(labels_path)
    with pytest.raises(DataError, match="already exist"):
        create_label_template(str(input_folder), labels_path, ids_path)

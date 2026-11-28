import copy
import json
import os

import pytest
from pydantic import ValidationError

from desk.order_schema import OrderRequest


@pytest.fixture
def good_order():
    with open(os.path.join(os.path.dirname(__file__), "fixtures", "order.json")) as fixture_file:
        return json.load(fixture_file)


def test_good_order(good_order):
    assert OrderRequest.model_validate(good_order).line_items[0].quantity == 12


@pytest.mark.parametrize("field_name,bad_value", [
    ("intent", "quote"), ("secondary_intents", ["order"]),
    ("secondary_intents", ["status", "status"]), ("confidence", 1.1),
    ("confidence", float("nan")), ("confidence", -0.1),
    ("requested_date", "2026-02-30"), ("requested_date", "2026-1-01"),
    ("urgency", "ASAP"),
])
def test_bad_order(good_order, field_name, bad_value):
    good_order[field_name] = bad_value
    with pytest.raises(ValidationError):
        OrderRequest.model_validate(good_order)


@pytest.mark.parametrize("field_name,bad_value", [
    ("quantity", 0), ("quantity", -1), ("quantity", "12"),
    ("quantity", True), ("unit", "boxes"), ("unit", "Each"), ("sku", ""),
])
def test_bad_line_item(good_order, field_name, bad_value):
    good_order["line_items"][0][field_name] = bad_value
    with pytest.raises(ValidationError):
        OrderRequest.model_validate(good_order)


def test_missing_identity_and_extra_fields(good_order):
    good_order["line_items"][0]["sku"] = None
    with pytest.raises(ValidationError):
        OrderRequest.model_validate(good_order)
    good_order["line_items"] = []
    good_order["email_id"] = "not-a-model-field"
    with pytest.raises(ValidationError):
        OrderRequest.model_validate(good_order)


def test_multi_intent_and_units(good_order):
    good_order["intent"] = "status"
    good_order["secondary_intents"] = ["order", "complaint"]
    good_order["line_items"][0]["unit"] = "box"
    assert OrderRequest.model_validate(good_order).secondary_intents == ["order", "complaint"]

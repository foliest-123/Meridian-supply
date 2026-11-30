import json
from unittest.mock import Mock, patch

import pytest

from desk.client import Result
from desk.config import Config
from desk.errors import ApiError, NetworkError
from desk.structured.extraction import extract_email


def make_email():
    return {"email_id": "fixture", "sent_date": None, "text": "Please quote a dozen valves, SKU 0207, and check my order."}


@pytest.mark.parametrize("failures,expected_status", [(0, "valid"), (1, "repaired"), (2, "repaired"), (3, "needs_review")])
def test_repair_limit(good_order, failures, expected_status):
    replies = []
    for attempt_number in range(failures):
        replies.append(Result("not JSON", 2, 3, 0.1))
    replies.append(Result(json.dumps(good_order), 2, 3, 0.1))
    request = Mock(side_effect=replies)
    with patch('desk.structured.extraction.ask_structured', request), patch("desk.retry.time.sleep"):
        row = extract_email(make_email(), Config('ollama', 'test'))
    assert row["status"] == expected_status
    assert len(row["attempts"]) <= 3
    assert row["input_tokens"] == len(row["attempts"]) * 2
    if failures > 0:
        assert "Validation errors" in request.call_args.args[1][-1]["content"]


def test_business_error_in_repair_prompt(good_order):
    invalid_order = json.loads(json.dumps(good_order))
    invalid_order["line_items"][0]["quantity"] = -1
    request = Mock(side_effect=[Result(json.dumps(invalid_order), 1, 1, 0), Result(json.dumps(good_order), 1, 1, 0)])
    with patch('desk.structured.extraction.ask_structured', request), patch("desk.retry.time.sleep"):
        row = extract_email(make_email(), Config('ollama', 'test'))
    assert row["status"] == "repaired"
    assert "line_items.0.quantity" in row["errors"][0]


def test_permanent_error_becomes_review():
    request = Mock(side_effect=ApiError("bad request", status_code=400))
    with patch('desk.structured.extraction.ask_structured', request), patch("desk.retry.time.sleep"):
        row = extract_email(make_email(), Config('azure', 'test'))
    assert row["status"] == "needs_review"
    assert request.call_count == 1
    assert row["attempts"][0]["raw_output"] is None
    assert row["estimated_cost"] is None


def test_transient_error_retries_without_using_repair(good_order):
    request = Mock(side_effect=[NetworkError("offline"), Result(json.dumps(good_order), 1, 1, 0)])
    with patch('desk.structured.extraction.ask_structured', request), patch("desk.retry.time.sleep"):
        row = extract_email(make_email(), Config('ollama', 'test'))
    assert row["status"] == "valid"
    assert request.call_count == 2
    assert len(row["attempts"]) == 1


def test_exhausted_network_retries_become_review():
    request = Mock(side_effect=NetworkError("offline"))
    with patch('desk.structured.extraction.ask_structured', request), patch("desk.retry.time.sleep"):
        row = extract_email(make_email(), Config('ollama', 'test'))
    assert row["status"] == "needs_review"
    assert request.call_count == 3
    assert "Giving up" in row["errors"][0]


def test_repair_preserves_invalid_output_and_messages(good_order):
    captured_messages = []
    def answer_request(configuration, messages, schema_name, schema):
        captured_messages.append(list(messages))
        if len(captured_messages) == 1:
            return Result("{invalid}", 2, 3, 0)
        return Result(json.dumps(good_order), 5, 7, 0)
    with patch('desk.structured.extraction.ask_structured', answer_request), patch("desk.retry.time.sleep"):
        row = extract_email(make_email(), Config('ollama', 'test'))
    assert captured_messages[1][-2] == {"role": "assistant", "content": "{invalid}"}
    assert "Sent date: unknown" in captured_messages[0][1]["content"]
    assert row["attempts"][0]["raw_output"] == "{invalid}"
    assert row["input_tokens"] == 7
    assert row["output_tokens"] == 10

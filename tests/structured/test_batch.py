import json
import os
from unittest.mock import Mock, patch

import pytest

from desk.structured.batch import load_emails, read_jsonl, run_batch, verify_results
from desk.config import Config
from desk.errors import DataError
from desk.structured.extraction import make_result_row


def test_email_dates_and_limit(tmp_path):
    (tmp_path / "a.md").write_text("**Received:** 2026-10-01 10:00 UTC\nnext Friday")
    (tmp_path / "b.md").write_text("**Sent:** 2026-10-02 10:00 UTC\nnext Friday")
    emails = load_emails(str(tmp_path))
    assert emails[0]["sent_date"] is None
    assert emails[1]["sent_date"] == "2026-10-02"
    assert len(load_emails(str(tmp_path), 1)) == 1
    with pytest.raises(DataError):
        load_emails(str(tmp_path), 0)


def test_batch_writes_review_and_verifies(tmp_path, good_order):
    configuration = Config("ollama", "test")
    email = {"email_id": "one", "text": "email", "sent_date": None}
    valid_row = make_result_row(email, configuration)
    valid_row["status"] = "valid"
    valid_row["data"] = good_order
    failed_email = dict(email)
    failed_email["email_id"] = "two"
    failed_row = make_result_row(failed_email, configuration)
    failed_row["attempts"] = [{"raw_output": "broken"}]
    request = Mock(side_effect=[valid_row, failed_row])
    output_path = os.path.join(str(tmp_path), "results.jsonl")
    with patch('desk.structured.batch.extract_email', request):
        counts = run_batch([email, failed_email], configuration, output_path)
    assert counts["needs_review"] == 1
    rows = read_jsonl(output_path)
    assert verify_results(rows) == 2
    review = read_jsonl(os.path.join(str(tmp_path), "needs_review.jsonl"))
    assert review[0]["last_raw_output"] == "broken"
    assert review[0]["email"]["text"] == "email"
    rows[0]["data"]["confidence"] = 2
    with pytest.raises(DataError):
        verify_results(rows)


def test_jsonl_error_has_line_number(tmp_path):
    file_path = tmp_path / "invalid.jsonl"
    file_path.write_text('{"email_id":"one"}\ninvalid\n')
    with pytest.raises(DataError, match="line 2"):
        read_jsonl(str(file_path))


def test_verification_rejects_empty_duplicate_and_missing_input(good_order):
    with pytest.raises(DataError, match="No result"):
        verify_results([])
    row = {"email_id": "one", "status": "valid", "data": good_order}
    with pytest.raises(DataError, match="unique"):
        verify_results([row, row])
    with pytest.raises(DataError, match="input emails"):
        verify_results([row], ["one", "two"])

import datetime
import json
import os
import re

from pydantic import ValidationError

from desk.constants import EMAIL_FILE_EXTENSION, REVIEW_FILE_NAME, RESULT_STATUSES, SENT_DATE_PATTERN
from desk.errors import DataError
from desk.extraction import extract_email
from desk.order_schema import OrderRequest


def load_emails(input_folder, limit=None):
    if limit is not None and limit <= 0:
        raise DataError("Limit must be greater than zero")
    emails = []
    try:
        file_names = sorted(os.listdir(input_folder))
        for file_name in file_names:
            if not file_name.endswith(EMAIL_FILE_EXTENSION):
                continue
            email_path = os.path.join(input_folder, file_name)
            with open(email_path, encoding="utf-8-sig") as email_file:
                email_text = email_file.read()
            sent_date = None
            sent_match = re.search(SENT_DATE_PATTERN, email_text)
            if sent_match is not None:
                sent_date = sent_match.group(1)
                datetime.date.fromisoformat(sent_date)
            emails.append({"email_id": os.path.splitext(file_name)[0], "text": email_text, "sent_date": sent_date})
            if limit is not None and len(emails) >= limit:
                break
    except (OSError, UnicodeError, ValueError) as read_error:
        raise DataError("Could not read emails in " + input_folder + ": " + str(read_error))
    if len(emails) == 0:
        raise DataError("No Markdown emails found in " + input_folder)
    return emails


def read_jsonl(file_path):
    rows = []
    seen_ids = set()
    try:
        with open(file_path, encoding="utf-8-sig") as input_file:
            for line_number, line in enumerate(input_file, start=1):
                if line.strip() == "":
                    continue
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("Expected a JSON object")
                    email_id = row.get("email_id")
                    if not isinstance(email_id, str) or email_id.strip() == "":
                        raise ValueError("email_id must be a nonempty string")
                    if email_id in seen_ids:
                        raise ValueError("Duplicate email_id: " + email_id)
                except ValueError as parse_error:
                    raise DataError(file_path + " line " + str(line_number) + ": " + str(parse_error))
                seen_ids.add(email_id)
                row = dict(row)
                row["_line_number"] = line_number
                rows.append(row)
    except (OSError, UnicodeError) as read_error:
        raise DataError("Could not read " + file_path + ": " + str(read_error))
    return rows


def write_json_line(output_file, row):
    output_file.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    output_file.flush()


def run_batch(emails, config, output_path, extract_function=extract_email, progress_function=None):
    output_folder = os.path.dirname(os.path.abspath(output_path))
    review_path = os.path.join(output_folder, REVIEW_FILE_NAME)
    if os.path.normcase(os.path.abspath(output_path)) == os.path.normcase(review_path):
        raise DataError("Results output must have a different name from " + REVIEW_FILE_NAME)
    counts = {"valid": 0, "repaired": 0, "needs_review": 0}
    try:
        os.makedirs(output_folder, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as output_file, open(review_path, "w", encoding="utf-8") as review_file:
            for email in emails:
                row = extract_function(email, config)
                write_json_line(output_file, row)
                counts[row["status"]] = counts[row["status"]] + 1
                if row["status"] == "needs_review":
                    review_row = dict(row)
                    review_row["email"] = email
                    review_row["last_raw_output"] = None
                    if len(row["attempts"]) > 0:
                        review_row["last_raw_output"] = row["attempts"][-1]["raw_output"]
                    write_json_line(review_file, review_row)
                if progress_function is not None:
                    progress_function(email["email_id"], row["status"])
    except OSError as write_error:
        raise DataError("Could not write batch output: " + str(write_error))
    return counts


def verify_results(rows):
    for row in rows:
        status = row.get("status")
        if status not in RESULT_STATUSES:
            raise DataError(row["email_id"] + ": invalid result status")
        if status == "needs_review":
            if row.get("data") is not None:
                raise DataError(row["email_id"] + ": needs_review must have null data")
            continue
        try:
            OrderRequest.model_validate(row.get("data"))
        except ValidationError as validation_error:
            raise DataError(row["email_id"] + ": " + str(validation_error))
    return len(rows)

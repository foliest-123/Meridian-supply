import datetime
import json
import os
import re

from pydantic import ValidationError
from desk.errors import DataError

from desk.constants import EMAIL_FILE_EXTENSION, REVIEW_FILE_NAME, RESULT_STATUSES, SENT_DATE_PATTERN
from desk.structured.extraction import extract_email
from desk.structured.schema import OrderRequest


def validate_email_limit(limit):
    if limit is not None and limit <= 0:
        raise DataError("Limit must be greater than zero")


def get_email_sent_date(email_text):
    sent_match = re.search(SENT_DATE_PATTERN, email_text)

    if sent_match is None:
        return None

    sent_date = sent_match.group(1)
    datetime.date.fromisoformat(sent_date)

    return sent_date


def load_emails(input_folder, limit=None):
    validate_email_limit(limit)

    emails = []

    try:
        file_names = sorted(os.listdir(input_folder))

        for file_name in file_names:
            if not file_name.endswith(EMAIL_FILE_EXTENSION):
                continue

            email_path = os.path.join(input_folder, file_name)

            with open(email_path, encoding="utf-8-sig") as email_file:
                email_text = email_file.read()

            sent_date = get_email_sent_date(email_text)

            email = {
                "email_id": os.path.splitext(file_name)[0],
                "text": email_text,
                "sent_date": sent_date,
            }

            emails.append(email)

            if limit is not None and len(emails) >= limit:
                break

    except (OSError, UnicodeError, ValueError) as error:
        raise DataError(
            "Could not read emails in " + input_folder + ": " + str(error)
        )

    if len(emails) == 0:
        raise DataError("No Markdown emails found in " + input_folder)

    return emails


def parse_jsonl_row(line, file_path, line_number, seen_ids):
    try:
        row = json.loads(line)

        if not isinstance(row, dict):
            raise ValueError("Expected a JSON object")

        email_id = row.get("email_id")

        if not isinstance(email_id, str) or email_id.strip() == "":
            raise ValueError("email_id must be a nonempty string")

        if email_id in seen_ids:
            raise ValueError("Duplicate email_id: " + email_id)

    except ValueError as error:
        raise DataError(
            file_path + " line " + str(line_number) + ": " + str(error)
        )

    seen_ids.add(email_id)
    row["_line_number"] = line_number

    return row


def read_jsonl(file_path):
    rows = []
    seen_ids = set()

    try:
        with open(file_path, encoding="utf-8-sig") as input_file:
            for line_number, line in enumerate(input_file, start=1):
                if line.strip() == "":
                    continue

                row = parse_jsonl_row(
                    line, file_path, line_number, seen_ids
                )

                rows.append(row)

    except (OSError, UnicodeError) as error:
        raise DataError("Could not read " + file_path + ": " + str(error))

    return rows


def write_json_line(output_file, row):
    json_line = json.dumps(row, ensure_ascii=False, allow_nan=False)
    output_file.write(json_line + "\n")
    output_file.flush()


def validate_batch_output_path(output_path):
    output_folder = os.path.dirname(os.path.abspath(output_path))
    review_path = os.path.join(output_folder, REVIEW_FILE_NAME)

    if os.path.normcase(os.path.abspath(output_path)) == os.path.normcase(review_path):
        raise DataError(
            "Results output must have a different name from " + REVIEW_FILE_NAME
        )

    return output_folder, review_path


def get_last_raw_output(attempts):
    last_raw_output = None

    for attempt in attempts:
        if attempt["raw_output"] is not None:
            last_raw_output = attempt["raw_output"]

    return last_raw_output


def create_review_row(row, email):
    review_row = dict(row)
    review_row["email"] = email
    review_row["last_raw_output"] = get_last_raw_output(row["attempts"])

    return review_row


def run_batch(emails, config, output_path, extract_function=extract_email, progress_function=None):
    output_folder, review_path = validate_batch_output_path(output_path)

    counts = {
        "valid": 0,
        "repaired": 0,
        "needs_review": 0,
    }

    try:
        os.makedirs(output_folder, exist_ok=True)

        with open(output_path, "w", encoding="utf-8") as output_file:
            with open(review_path, "w", encoding="utf-8") as review_file:

                for email in emails:
                    row = extract_function(email, config)

                    write_json_line(output_file, row)
                    counts[row["status"]] += 1

                    if row["status"] == "needs_review":
                        review_row = create_review_row(row, email)
                        write_json_line(review_file, review_row)

                    if progress_function is not None:
                        progress_function(email["email_id"], row["status"])

    except OSError as error:
        raise DataError("Could not write batch output: " + str(error))

    return counts


def validate_result_row(row, result_ids):
    email_id = row.get("email_id")
    if not isinstance(email_id, str) or email_id == "" or email_id in result_ids:
        raise DataError("Result IDs must be nonempty and unique")

    result_ids.add(email_id)

    status = row.get("status")

    if status not in RESULT_STATUSES:
        raise DataError(email_id + ": invalid result status")

    if status == "needs_review":
        if row.get("data") is not None:
            raise DataError(email_id + ": needs_review must have null data")

        return

    try:
        OrderRequest.model_validate(row.get("data"))
    except ValidationError as error:
        raise DataError(email_id + ": " + str(error))


def verify_results(rows, expected_email_ids=None):
    if len(rows) == 0:
        raise DataError("No result rows to verify")

    result_ids = set()
    for row in rows:
        validate_result_row(row, result_ids)

    if expected_email_ids is not None:

        if result_ids != set(expected_email_ids):
            raise DataError("Result IDs do not match the input emails")

    return len(rows)
import json
import time

from pydantic import ValidationError

from desk.client import ask_structured
from desk.constants import EXTRACTION_SYSTEM_PROMPT, MAXIMUM_REPAIR_ATTEMPTS, STRUCTURED_SCHEMA_NAME
from desk.errors import DeskError
from desk.order_schema import OrderRequest, make_provider_schema
from desk.pricing import estimate_cost_dollars
from desk.retry import call_with_retry


def build_extraction_messages(email):
    sent_date_text = "unknown"
    if email["sent_date"] is not None:
        sent_date_text = email["sent_date"]
    return [
        {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
        {"role": "user", "content": "Sent date: " + sent_date_text + "\nEmail:\n" + email["text"]},
    ]


def readable_validation_errors(validation_error):
    error_messages = []
    for error_detail in validation_error.errors():
        field_parts = []
        for path_part in error_detail["loc"]:
            field_parts.append(str(path_part))
        field_path = ".".join(field_parts)
        if field_path == "":
            field_path = "document"
        error_messages.append(field_path + ": " + error_detail["msg"])
    return error_messages


def make_result_row(email, config):
    return {
        "email_id": email["email_id"], "status": "needs_review", "attempts": [],
        "data": None, "errors": [], "provider": config.provider, "model": config.model_name,
        "input_tokens": 0, "output_tokens": 0, "estimated_cost": None, "latency": 0.0,
    }


def validate_answer(answer_text):
    try:
        parsed_answer = json.loads(answer_text)
    except ValueError as parse_error:
        return {"data": None, "errors": ["document: invalid JSON: " + str(parse_error)]}
    try:
        order_request = OrderRequest.model_validate(parsed_answer)
    except ValidationError as validation_error:
        return {"data": None, "errors": readable_validation_errors(validation_error)}
    return {"data": order_request.model_dump(), "errors": []}


def extract_email(email, config, ask_function=ask_structured, retry_function=call_with_retry):
    row = make_result_row(email, config)
    messages = build_extraction_messages(email)
    json_schema = make_provider_schema()
    start_time = time.perf_counter()

    def make_one_request():
        return ask_function(config, messages, STRUCTURED_SCHEMA_NAME, json_schema)

    for attempt_number in range(MAXIMUM_REPAIR_ATTEMPTS + 1):
        attempt = {"raw_output": None, "errors": [], "input_tokens": 0, "output_tokens": 0, "latency": 0.0}
        try:
            result = retry_function(make_one_request)
        except DeskError as request_error:
            attempt["errors"] = [str(request_error)]
            row["attempts"].append(attempt)
            row["errors"].extend(attempt["errors"])
            break
        attempt["raw_output"] = result.answer_text
        attempt["input_tokens"] = result.input_tokens
        attempt["output_tokens"] = result.output_tokens
        attempt["latency"] = result.latency_seconds
        row["input_tokens"] = row["input_tokens"] + result.input_tokens
        row["output_tokens"] = row["output_tokens"] + result.output_tokens
        validation = validate_answer(result.answer_text)
        attempt["errors"] = validation["errors"]
        row["attempts"].append(attempt)
        row["errors"].extend(validation["errors"])
        if validation["data"] is not None:
            row["data"] = validation["data"]
            row["status"] = "valid"
            if attempt_number > 0:
                row["status"] = "repaired"
            break
        if attempt_number < MAXIMUM_REPAIR_ATTEMPTS:
            messages.append({"role": "assistant", "content": result.answer_text})
            messages.append({"role": "user", "content":
                "Correct the JSON only. Validation errors:\n" + "\n".join(validation["errors"])})
    row["latency"] = time.perf_counter() - start_time
    row["estimated_cost"] = estimate_cost_dollars(
        config.provider, config.model_name, row["input_tokens"], row["output_tokens"]
    )
    return row


import json
import time

from pydantic import ValidationError

from desk.client import ask_structured
from desk.constants import (
    EXTRACTION_SYSTEM_PROMPT,
    MAXIMUM_REPAIR_ATTEMPTS,
    STRUCTURED_SCHEMA_NAME,
)
from desk.errors import DeskError
from desk.structured.schema import OrderRequest, make_provider_schema
from desk.pricing import estimate_cost_dollars
from desk.retry import call_with_retry
from desk.structured.sku_evidence import find_explicit_skus, remove_unsupported_skus


def build_extraction_messages(email):
    sent_date = email["sent_date"]

    if sent_date is None:
        sent_date = "unknown"

    explicit_skus = find_explicit_skus(email["text"])
    sku_instruction = "No explicit product SKUs are present. Every sku must be null."
    if len(explicit_skus) > 0:
        sku_instruction = "Only these product SKUs are explicitly present: " + json.dumps(explicit_skus)

    user_message = (
        "Sent date: " + sent_date +
        "\n" + sku_instruction + "\nEmail:\n" + email["text"]
    )

    return [
        {
            "role": "system",
            "content": EXTRACTION_SYSTEM_PROMPT
        },
        {
            "role": "user",
            "content": user_message
        }
    ]


def readable_validation_errors(validation_error):
    error_messages = []

    for error_detail in validation_error.errors():
        field_path_parts = []

        for path_part in error_detail["loc"]:
            field_path_parts.append(str(path_part))

        field_path = ".".join(field_path_parts)

        if not field_path:
            field_path = "document"

        error_message = field_path + ": " + error_detail["msg"]
        error_messages.append(error_message)

    return error_messages


def make_result_row(email, config):
    return {
        "email_id": email["email_id"],
        "status": "needs_review",
        "attempts": [],
        "data": None,
        "errors": [],
        "provider": config.provider,
        "model": config.model_name,
        "input_tokens": 0,
        "output_tokens": 0,
        "estimated_cost": None,
        "latency": 0.0,
    }


def validate_answer(answer_text, explicit_skus=None):
    try:
        parsed_answer = json.loads(answer_text)

    except ValueError as error:
        return {
            "data": None,
            "errors": ["document: invalid JSON: " + str(error)]
        }

    if explicit_skus is not None:
        remove_unsupported_skus(parsed_answer, explicit_skus)

    try:
        validated_order = OrderRequest.model_validate(parsed_answer)

    except ValidationError as error:
        return {
            "data": None,
            "errors": readable_validation_errors(error)
        }

    return {
        "data": validated_order.model_dump(),
        "errors": []
    }


def create_attempt_record():
    return {
        "raw_output": None,
        "errors": [],
        "input_tokens": 0,
        "output_tokens": 0,
        "latency": 0.0
    }


def update_usage_details(result_row, attempt_record, llm_result):
    attempt_record["raw_output"] = llm_result.answer_text
    attempt_record["input_tokens"] = llm_result.input_tokens
    attempt_record["output_tokens"] = llm_result.output_tokens
    attempt_record["latency"] = llm_result.latency_seconds

    result_row["input_tokens"] = result_row["input_tokens"] + llm_result.input_tokens
    result_row["output_tokens"] = result_row["output_tokens"] + llm_result.output_tokens


def add_validation_errors(result_row, attempt_record, validation_errors):
    attempt_record["errors"] = validation_errors

    result_row["attempts"].append(attempt_record)
    result_row["errors"].extend(validation_errors)


def prepare_repair_messages(messages, answer_text, validation_errors):
    messages.append({
        "role": "assistant",
        "content": answer_text
    })

    correction_message = (
        "Correct the JSON only. Validation errors:\n" +
        "\n".join(validation_errors)
    )

    messages.append({
        "role": "user",
        "content": correction_message
    })


def update_extraction_status(result_row, validated_data, attempt_number):
    result_row["data"] = validated_data
    result_row["status"] = "valid"

    if attempt_number > 0:
        result_row["status"] = "repaired"


def calculate_extraction_cost(result_row, config):
    result_row["estimated_cost"] = estimate_cost_dollars(
        config.provider,
        config.model_name,
        result_row["input_tokens"],
        result_row["output_tokens"]
    )


def extract_email(email, config, ask_function=ask_structured, retry_function=call_with_retry):
    result_row = make_result_row(email, config)
    messages = build_extraction_messages(email)
    provider_schema = make_provider_schema()
    explicit_skus = find_explicit_skus(email["text"])

    start_time = time.perf_counter()

    def make_one_request():
        return ask_function(config, messages, STRUCTURED_SCHEMA_NAME, provider_schema)

    for attempt_number in range(MAXIMUM_REPAIR_ATTEMPTS + 1):

        attempt_record = create_attempt_record()

        try:
            llm_result = retry_function(make_one_request)

        except DeskError as error:
            request_error = str(error)

            attempt_record["errors"] = [request_error]

            result_row["attempts"].append(attempt_record)
            result_row["errors"].append(request_error)

            break

        update_usage_details(result_row, attempt_record, llm_result)

        validation_result = validate_answer(llm_result.answer_text, explicit_skus)

        add_validation_errors(result_row, attempt_record, validation_result["errors"])

        if validation_result["data"] is not None:
            update_extraction_status(result_row, validation_result["data"], attempt_number)
            break

        if attempt_number < MAXIMUM_REPAIR_ATTEMPTS:
            prepare_repair_messages(messages, llm_result.answer_text, validation_result["errors"])

    result_row["latency"] = time.perf_counter() - start_time

    calculate_extraction_cost(result_row, config)

    return result_row

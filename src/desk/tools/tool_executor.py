from desk.constants import TOOL_LOG_FOLDER_PARTS, MAXIMUM_TOOL_CALLS
import datetime
import json
import sqlite3
import sys
import time
from pathlib import Path

from pydantic import ValidationError

from desk.errors import DeskError
from desk.tools.tool_definitions import get_argument_models
from desk.tools.tool_handlers import calculate, check_stock, get_order, search_catalog, search_policies


def run_tool(name, arguments, index_folder, history, rerank):
    if name == "check_stock":
        return check_stock(arguments.sku)

    if name == "get_order":
        return get_order(arguments.order_id)

    if name == "search_catalog":
        return search_catalog(arguments.query, arguments.filters)

    if name == "calculate":
        return calculate(arguments.expression)

    if name == "search_policies":
        return search_policies(arguments.query, index_folder, history, rerank)

    raise ValueError("Unknown tool: " + str(name))


def error_result(code, message):
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": message
        }
    }


def log_call(record):
    try:
        log_folder = Path(*TOOL_LOG_FOLDER_PARTS)
        log_folder.mkdir(parents=True, exist_ok=True)

        log_file_path = log_folder / (record["turn_id"] + ".jsonl")

        with open(log_file_path, "a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(record, ensure_ascii=False) + "\n")

    except OSError as error:
        print(
            "Could not write tool-call log: " + str(error),
            file=sys.stderr
        )


def execute_call(call, call_number, turn_id, index_folder, history, rerank):
    started = time.perf_counter()
    name = None
    arguments_text = None

    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()

    try:
        if not isinstance(call, dict) or set(call) != {"name", "arguments"}:
            raise ValueError("Each call must contain name and arguments")

        name = call["name"]
        arguments_text = call["arguments"]

        argument_models = get_argument_models()
        if call_number > MAXIMUM_TOOL_CALLS:
            result = error_result(
                "call_limit",
                "Only eight calls can run in one batch"
            )

        elif not isinstance(name, str) or name not in argument_models:
            result = error_result(
                "unknown_tool",
                "Unknown tool: " + str(name)
            )

        else:
            if not isinstance(arguments_text, str):
                raise ValueError(
                    "arguments must be a JSON object encoded as a string"
                )

            arguments = argument_models[name].model_validate_json(
                arguments_text
            )

            data = run_tool(name, arguments, index_folder, history, rerank)
            result = {
                "ok": True,
                "data": data
            }

    except LookupError as error:
        result = error_result("not_found", str(error))

    except (ValidationError, ValueError, SyntaxError, ArithmeticError) as error:
        result = error_result("invalid_arguments", str(error))

    except sqlite3.Error as error:
        result = error_result("database_error", str(error))

    except (OSError, DeskError) as error:
        result = error_result("tool_unavailable", str(error))

    except Exception as error:
        # Isolate unexpected tool failures so the remaining batch can complete.
        result = error_result("execution_error", str(error))

    record = {
        "turn_id": turn_id,
        "call_id": "call-" + str(call_number),
        "tool": name,
        "arguments": arguments_text,
        "timestamp": timestamp,
        "duration_seconds": time.perf_counter() - started,
        "result": result
    }

    log_call(record)

    return record

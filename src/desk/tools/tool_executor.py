import datetime
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

from pydantic import ValidationError

from desk.errors import DeskError, AgentStopped, RepeatedToolCall
from desk.tools.agent_budget import active_agent_budget
from desk.tools.tool_definitions import get_argument_models
from desk.tools.tool_handlers import calculate, check_stock, get_order, search_catalog, \
                                     search_policies, search_orders, draft_email

from desk.constants import TOOL_LOG_FOLDER_PARTS, MAXIMUM_TOOL_CALLS, RAG_CITATION_PATTERN, \
                           AGENT_POLICY_QUOTE_MIN_LENGTH


def run_tool(name, arguments, index_folder, history, rerank, data_root=None):
    if name == "check_stock":
        return check_stock(arguments.sku, data_root=data_root)

    if name == "get_order":
        return get_order(arguments.order_id, data_root=data_root)

    if name == "search_catalog":
        return search_catalog(arguments.query, arguments.filters, data_root=data_root)

    if name == "calculate":
        return calculate(arguments.expression)

    if name == "search_policies":
        return search_policies(arguments.query, index_folder, history, rerank)

    if name == "search_orders":
        return search_orders(arguments, data_root=data_root)

    if name == "draft_email":
        return draft_email(arguments.to, arguments.subject, arguments.body, data_root=data_root)

    raise ValueError("Unknown tool: " + str(name))


def error_result(code, message):
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": message
        }
    }


def log_call(record, data_root=None):
    try:
        log_folder = Path(*TOOL_LOG_FOLDER_PARTS)
        if data_root is not None:
            log_folder = Path(data_root).joinpath(*TOOL_LOG_FOLDER_PARTS)
        log_folder.mkdir(parents=True, exist_ok=True)

        log_file_path = log_folder / (record["turn_id"] + ".jsonl")

        with open(log_file_path, "a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(record, ensure_ascii=False) + "\n")

    except OSError as error:
        print(
            "Could not write tool-call log: " + str(error),
            file=sys.stderr
        )

def execute_call(call, call_number, turn_id, index_folder, history, rerank, \
                 seen_calls=None, step_number=1, batch_call_number=1, policy_chunks=None, data_root=None):
    started = time.perf_counter()
    name = None
    arguments_text = None

    timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()

    try:
        if isinstance(call, dict):
            name = call.get("name")
            arguments_text = call.get("arguments")

        if seen_calls is not None:
            request_key = "request:" + json.dumps(call, sort_keys=True)

            if request_key in seen_calls:
                raise RepeatedToolCall(
                    "The same tool request was already attempted; "
                    "reuse its earlier result"
                )

            seen_calls.add(request_key)

        if not isinstance(call, dict) or set(call) != {"name", "arguments"}:
            raise ValueError("Each call must contain name and arguments")

        name = call["name"]
        arguments_text = call["arguments"]

        argument_models = get_argument_models()

        if batch_call_number > MAXIMUM_TOOL_CALLS:
            result = error_result("call_limit", "The batch exceeds the tool-call limit")

        elif not isinstance(name, str) or name not in argument_models:
            result = error_result("unknown_tool", "Unknown tool: " + str(name))

        else:
            if not isinstance(arguments_text, str):
                raise ValueError("arguments must be a JSON object encoded as a string")

            arguments = argument_models[name].model_validate_json(arguments_text)

            call_key = name + ":" + json.dumps(
                arguments.model_dump(),
                sort_keys=True
            )

            if seen_calls is not None and call_key in seen_calls:
                result = error_result(
                    "repeated_call",
                    "The same tool and arguments were already attempted; "
                    "reuse its earlier result"
                )

            else:
                if seen_calls is not None:
                    seen_calls.add(call_key)

                budget = active_agent_budget.get()

                if budget is not None:
                    budget.check()

                if name == "draft_email":
                    validate_draft_citations(arguments.body, policy_chunks)

                data = run_tool(name, arguments, index_folder, history, rerank, data_root=data_root)

                result = {
                    "ok": True,
                    "data": data
                }

    except AgentStopped as error:
        result = error_result("agent_stopped", error.reason)

    except RepeatedToolCall as error:
        result = error_result("repeated_call", str(error))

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
        "step": step_number,
        "tool": name,
        "arguments": arguments_text,
        "timestamp": timestamp,
        "duration_seconds": time.perf_counter() - started,
        "result": result
    }

    log_call(record, data_root=data_root)

    return record


def validate_draft_citations(body, policy_chunks):
    if policy_chunks is None:
        policy_chunks = {}

    for citation in re.findall(RAG_CITATION_PATTERN, body):
        if citation not in policy_chunks:
            raise ValueError(
                "Draft cites a policy chunk that was not retrieved: " + citation
            )

        source_text = " ".join(policy_chunks[citation].split())
        supported_quote = False

        for quote in re.findall(r'["“]([^"”]+)["”]', body):
            normalized_quote = " ".join(quote.split())
            
            is_quote_long_enough = len(normalized_quote) >= AGENT_POLICY_QUOTE_MIN_LENGTH
            is_quote_in_source = normalized_quote in source_text

            if is_quote_long_enough and is_quote_in_source:

                supported_quote = True
                break

        if not supported_quote:
            raise ValueError(
                "Include an exact policy excerpt in double quotation marks "
                "for citation " + citation
            )
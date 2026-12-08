import datetime
import json
import time
from pathlib import Path

from desk.constants import MAXIMUM_TOOL_CALLS, TOOL_LOG_FOLDER_PARTS
from desk.display import print_agent_notice
from desk.errors import AgentStopped, RepeatedToolCall
from desk.tools.agent_budget import active_agent_budget


def execute_mcp_call(client, call, call_number, run_id, seen_calls, step, batch_number):
    started = time.perf_counter()
    name = None
    arguments_text = None
    server_name = None
    remote_name = None
    try:
        request_key = "request:" + json.dumps(call, sort_keys=True, allow_nan=False)
        if request_key in seen_calls:
            raise RepeatedToolCall("The same MCP request was already attempted; reuse its recorded result")
        seen_calls.add(request_key)
        if not isinstance(call, dict) or set(call) != {"name", "arguments"}:
            raise ValueError("Each call must contain name and arguments")
        name = call["name"]
        arguments_text = call["arguments"]
        if not isinstance(name, str) or not isinstance(arguments_text, str):
            raise ValueError("Tool name and encoded arguments must be strings")
        arguments = json.loads(arguments_text)
        if not isinstance(arguments, dict):
            raise ValueError("Tool arguments must decode to an object")
        definition = client.validate_arguments(name, arguments)
        server_name = definition.get("server", arguments.get("server"))
        remote_name = definition.get("remote_name", name)
        key = name + ":" + json.dumps(arguments, sort_keys=True, allow_nan=False)
        if batch_number > MAXIMUM_TOOL_CALLS:
            result = {"ok": False, "error": {"code": "call_limit", "message": "The batch exceeds the call limit"}}
        elif key in seen_calls:
            result = {"ok": False, "error": {"code": "repeated_call", "message": "The same capability and arguments were already attempted; reuse its recorded result"}}
        else:
            seen_calls.add(key)
            budget = active_agent_budget.get()
            budget.check()
            timeout = budget.timeout - (time.perf_counter() - budget.started)
            result = client.call(name, arguments, timeout)
    except AgentStopped as error:
        result = {"ok": False, "error": {"code": "agent_stopped", "message": error.reason}}
    except RepeatedToolCall as error:
        result = {"ok": False, "error": {"code": "repeated_call", "message": str(error)}}
    except (TypeError, ValueError) as error:
        result = {"ok": False, "error": {"code": "invalid_arguments", "message": str(error)}}
    record = {"turn_id": run_id, "call_id": "call-" + str(call_number), "step": step,
              "tool": name, "server": server_name, "remote_tool": remote_name,
              "arguments": arguments_text, "result": result,
              "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "duration_seconds": time.perf_counter() - started}
    try:
        log_folder = Path(*TOOL_LOG_FOLDER_PARTS)
        log_folder.mkdir(parents=True, exist_ok=True)
        with open(log_folder / (run_id + ".jsonl"), "a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as error:
        print_agent_notice("Could not write MCP call log: " + str(error))
    return record

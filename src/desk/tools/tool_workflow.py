import datetime
import json
import time
import uuid
from pathlib import Path

from desk.client import Result, ask_structured
from desk.constants import (
    PLANNING_PROMPT, TOOL_ANSWER_RULE, TOOL_EVIDENCE_TOKEN_LIMIT, TOOL_PLAN_SCHEMA,
    CHAT_CONTEXT_TOKEN_LIMIT, CHAT_OUTPUT_TOKEN_RESERVE, RAG_NO_ANSWER,
    AGENT_MAX_STEPS, AGENT_MAX_TOKENS, AGENT_MAX_COST_DOLLARS, AGENT_TIMEOUT_SECONDS,
    AGENT_TRACE_FOLDER_PARTS, AGENT_OBSERVATION_TOKEN_LIMIT,
    MCP_OBSERVATION_STRING_LIMIT, MCP_OBSERVATION_LIST_LIMIT, MCP_OBSERVATION_DEPTH_LIMIT,
)
from desk.display import print_agent_step, print_agent_notice, format_tool_answer
from desk.errors import AgentStopped, DeskError
from desk.rag.generation.grounded_answers import stream_answer_from_documents
from desk.tokenization import count_message_tokens, count_text_tokens
from desk.tools.agent_budget import AgentBudget, active_agent_budget
from desk.mcp.mcp_client import MCPClient
from desk.mcp.mcp_execution import execute_mcp_call


def summarize_call(record):
    result = record["result"]
    if not result["ok"]:
        return str(record["tool"]) + ": " + result["error"]["message"]
    return str(record["tool"]) + ": " + result.get("summary", "MCP request completed")


def compact_value(value, depth=0):
    if depth > MCP_OBSERVATION_DEPTH_LIMIT:
        return "[nested content omitted; full result is in the call log]"
    if isinstance(value, str) and len(value) > MCP_OBSERVATION_STRING_LIMIT:
        return value[:MCP_OBSERVATION_STRING_LIMIT] + " [truncated]"
    if isinstance(value, list):
        result = []
        for item in value[:MCP_OBSERVATION_LIST_LIMIT]:
            result.append(compact_value(item, depth + 1))
        if len(value) > MCP_OBSERVATION_LIST_LIMIT:
            result.append({"omitted_items": len(value) - MCP_OBSERVATION_LIST_LIMIT})
        return result
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            result[key] = compact_value(item, depth + 1)
        return result
    return value


def observation_for(record):
    return {
        "call_id": record["call_id"], "server": record.get("server"),
        "tool": record["tool"], "remote_tool": record.get("remote_tool"),
        "arguments": record["arguments"], "result": record["result"]
    }


def plan_calls(config, question, history, mcp_client, records=None, previous_message=""):
    if records is None:
        records = []
    summaries = []
    for record in records:
        summaries.append({"call_id": record["call_id"], "tool": record["tool"],
                          "arguments": compact_value(record["arguments"]), "summary": summarize_call(record)})
    observations = []
    used_tokens = 0
    for record in reversed(records):
        observation = compact_value(observation_for(record))
        size = count_text_tokens(json.dumps(observation))
        if used_tokens + size <= AGENT_OBSERVATION_TOKEN_LIMIT:
            observations.insert(0, observation)
            used_tokens = used_tokens + size
    retained_history = list(history)
    system_prompt = PLANNING_PROMPT + "\nAvailable tools:\n" + json.dumps(mcp_client.describe_tools())
    system_prompt = system_prompt + "\nDiscovered servers, resources and prompts:\n" + json.dumps(mcp_client.describe_servers())
    while True:
        messages = [{"role": "system", "content": system_prompt}]
        for message in retained_history:
            messages.append(dict(message))
        messages.append({"role": "user", "content": json.dumps({
            "current_date": datetime.date.today().isoformat(), "request": question,
            "previous_agent_message": previous_message, "completed_calls": summaries,
            "observations": observations,
            "omitted_observations": len(records) - len(observations)
        }, ensure_ascii=False)})
        request_tokens = count_message_tokens(messages) + count_text_tokens(json.dumps(TOOL_PLAN_SCHEMA))
        if request_tokens <= CHAT_CONTEXT_TOKEN_LIMIT - CHAT_OUTPUT_TOKEN_RESERVE:
            break
        if len(retained_history) > 0:
            retained_history = retained_history[2:]
        elif len(observations) > 0:
            observations.pop(0)
        else:
            raise AgentStopped("MCP capabilities and retained history exceed the model context budget; narrow configured tool allowlists. Full results remain in the call log")
    result = ask_structured(config, messages, "desk_agent_step", TOOL_PLAN_SCHEMA)
    try:
        plan = json.loads(result.answer_text)
    except ValueError:
        plan = None

    error = agent_decision_error(plan)
    if error is not None:
        return {
            "status": "invalid_decision",
            "message": "The previous decision was invalid: " + error
                       + ". No calls from that response were executed. Return a corrected decision using the discovered tool aliases.",
            "calls": [],
            "invalid_response": result.answer_text,
            "usage": result
        }
    plan["usage"] = result
    return plan


def agent_decision_error(plan):
    
    if not isinstance(plan, dict) or set(plan) != {"status", "message", "calls"}:
        return "Return a JSON object containing exactly status, message and calls"
    
    if plan["status"] not in ["continue", "finished", "needs_input"]:
        return "status must be continue, finished or needs_input"
    
    if not isinstance(plan["calls"], list) or not isinstance(plan["message"], str):
        return "message must be a string and calls must be an array"
    
    if plan["status"] == "continue" and len(plan["calls"]) == 0:
        return "continue needs at least one actual tool call, not just a progress message"
    
    if plan["status"] != "continue" and len(plan["calls"]) > 0:
        return "finished and needs_input require an empty calls array; use continue to request tools"
    return None


def make_tool_evidence(records, run_state):
    evidence = []
    used_tokens = 0
    seen_ids = set()
    omitted = 0
    for record in reversed(records):
        result = record["result"]
        sources = list(result.get("sources", []))
        sources.append({"id": "tool:" + record["call_id"],
                        "text": json.dumps(observation_for(record), ensure_ascii=False)})
        for source in sources:
            if source["id"] in seen_ids:
                continue
            size = count_text_tokens(source["text"])
            if used_tokens + size > TOOL_EVIDENCE_TOKEN_LIMIT:
                omitted = omitted + 1
                continue
            evidence.append(source)
            seen_ids.add(source["id"])
            used_tokens = used_tokens + size
    run_state["omitted_evidence_sources"] = omitted
    evidence.append({"id": "agent:run", "text": json.dumps(run_state, ensure_ascii=False)})
    return evidence


def write_agent_trace(trace_path, event, budget, debug=False):
    record = dict(event)
    record["timestamp"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    record["usage"] = budget.snapshot()
    try:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with open(trace_path, "a", encoding="utf-8") as trace_file:
            trace_file.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as error:
        print_agent_notice("Could not write agent trace: " + str(error))
    print_agent_step(record)


def build_partial_answer(reason, records, message, trace_path, budget):
    if reason == "needs_input":
        lines = ["More information is needed to continue."]
    elif reason == "finished":
        lines = ["The agent finished, but its final response could not be validated. Here are the recorded results."]
    else:
        lines = ["Run stopped: " + reason + "."]
    if message:
        lines.append("Agent's last progress/blocker note: " + message)
    if len(records) == 0:
        lines.append("No tools completed. Please provide the missing details or adjust the run limits before trying again.")
    else:
        lines.append("Recorded tool outcomes:")
        for record in records:
            lines.append("- " + summarize_call(record))
        lines.append("Any requested work not confirmed above remains incomplete. Interrupted write outcomes may be unknown; do not assume they failed or retry them automatically.")
    lines.append("Trace: " + str(trace_path))
    if budget.uncertain_requests > 0:
        lines.append("Token and cost totals include conservative reservations for interrupted model requests.")
    return "\n".join(lines)


def stream_tool_answer(config, question, mcp_config=None, history=None, debug=False,
                       max_steps=AGENT_MAX_STEPS, max_tokens=AGENT_MAX_TOKENS,
                       max_cost=AGENT_MAX_COST_DOLLARS, timeout=AGENT_TIMEOUT_SECONDS, mcp_client=None):
    if history is None:
        history = []
    budget = AgentBudget(max_steps, max_tokens, max_cost, timeout)
    context_token = active_agent_budget.set(budget)
    run_id = uuid.uuid4().hex
    trace_path = Path(*AGENT_TRACE_FOLDER_PARTS) / (run_id + ".jsonl")
    records = []
    seen_calls = set()
    owned_client = None
    message = ""
    reason = "maximum steps reached"
    status = "stopped"
    steps_completed = 0
    answer_text = ""
    try:
        write_agent_trace(trace_path, {"event": "start", "step": 0, "run_id": run_id,
                          "limits": {"max_steps": max_steps, "max_tokens": max_tokens,
                                     "max_cost_dollars": max_cost, "timeout_seconds": timeout}}, budget, debug=debug)
        try:
            if mcp_client is None:
                owned_client = MCPClient(mcp_config)
                mcp_client = owned_client.__enter__()
            discovery = json.dumps({"tools": mcp_client.describe_tools(), "catalog": mcp_client.describe_servers()})
            write_agent_trace(trace_path, {"event": "discovery", "step": 0,
                              "tool_count": len(mcp_client.definitions),
                              "discovery_tokens": count_text_tokens(discovery),
                              "servers": list(mcp_client.connections)}, budget, debug=debug)
            for step in range(1, max_steps + 1):
                budget.check()
                plan = plan_calls(config, question, history, mcp_client, records, message)
                steps_completed = step
                message = plan["message"]
                write_agent_trace(trace_path, {"event": "decision", "step": step,
                                  "status": plan["status"], "message": message,
                                  "requested_calls": len(plan["calls"]), "calls": plan["calls"],
                                  "invalid_response": plan.get("invalid_response")}, budget, debug=debug)
                if plan["status"] == "invalid_decision":
                    continue
                if plan["status"] != "continue":
                    status = plan["status"]
                    reason = status
                    break
                batch_call_number = 1
                for call in plan["calls"]:
                    budget.check()
                    record = execute_mcp_call(mcp_client, call, len(records) + 1, run_id,
                                              seen_calls, step, batch_call_number)
                    records.append(record)
                    result = record["result"]
                    event = {"event": "tool", "step": step, "call_id": record["call_id"],
                             "tool": record["tool"], "server": record.get("server"),
                             "remote_tool": record.get("remote_tool"), "arguments": record["arguments"],
                             "ok": result["ok"], "result_size_bytes": len(json.dumps(result).encode("utf-8")),
                             "summary": summarize_call(record)}
                    if debug:
                        event["result"] = result
                    write_agent_trace(trace_path, event, budget, debug=debug)
                    if not result["ok"] and result["error"]["code"] in ["repeated_call", "agent_stopped", "call_limit"]:
                        raise AgentStopped(result["error"]["message"])
                    if not result["ok"] and result["error"].get("outcome_unknown"):
                        raise AgentStopped("A remote write may have completed; inspect its server before retrying. " + result["error"]["message"])
                    batch_call_number = batch_call_number + 1
        except (AgentStopped, DeskError, TimeoutError) as error:
            reason = str(error)
            status = "stopped"

        run_state = {"status": status, "stop_reason": reason, "agent_note": message,
                     "steps_completed": steps_completed, "tool_calls": len(records),
                     "trace_path": str(trace_path),
                     "usage_scope": "Model tokens and costs cover Desk's own model calls; remote server internal usage is not included."}
        evidence = make_tool_evidence(records, run_state)
        fallback = build_partial_answer(reason, records, message, trace_path, budget)
        if status in ["finished", "needs_input"]:
            events = stream_answer_from_documents(config, question, evidence, history=history,
                                                  answer_rules=TOOL_ANSWER_RULE)
            displayed_text = False
            try:
                for event in events:
                    if event["type"] == "text":
                        if event["text"] != RAG_NO_ANSWER:
                            displayed_text = True
                            yield {"type": "text", "text": format_tool_answer(event["text"], debug=debug)}
                    elif event["type"] == "result":
                        answer_text = event["result"].answer_text
            except (AgentStopped, DeskError, TimeoutError) as error:
                reason = str(error)
                status = "stopped"
                fallback = build_partial_answer(reason, records, message, trace_path, budget)
                answer_text = ""
                if displayed_text:
                    yield {"type": "text", "text": "\nFinal response interrupted; verified run summary follows.\n"}
            finally:
                events.close()
        if answer_text == "" or answer_text == RAG_NO_ANSWER:
            answer_text = fallback
            yield {"type": "text", "text": format_tool_answer(answer_text, debug=debug)}
        write_agent_trace(trace_path, {"event": "end", "step": steps_completed,
                          "status": status, "reason": reason, "trace_path": str(trace_path)}, budget, debug=debug)
        result = Result(format_tool_answer(answer_text, debug=debug), budget.input_tokens, budget.output_tokens,
                        time.perf_counter() - budget.started)
        result.raw_answer_text = answer_text
        result.agent_trace_path = str(trace_path)
        result.agent_stop_reason = reason
        result.agent_cost_dollars = budget.cost
        yield {"type": "result", "result": result}
    finally:
        if owned_client is not None:
            owned_client.__exit__(None, None, None)
        active_agent_budget.reset(context_token)


def answer_with_tools(config, question, mcp_config=None, debug=False,
                      max_steps=AGENT_MAX_STEPS, max_tokens=AGENT_MAX_TOKENS,
                      max_cost=AGENT_MAX_COST_DOLLARS, timeout=AGENT_TIMEOUT_SECONDS):
    result = None
    events = stream_tool_answer(config, question, mcp_config, debug=debug,
                               max_steps=max_steps, max_tokens=max_tokens, max_cost=max_cost, timeout=timeout)
    try:
        for event in events:
            if event["type"] == "result":
                result = event["result"]
    finally:
        events.close()
    if result is None:
        raise DeskError("The agent response did not complete")
    return result

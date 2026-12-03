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
)
from desk.display import print_agent_step, print_agent_notice, format_tool_answer
from desk.errors import AgentStopped, DeskError
from desk.rag.generation.grounded_answers import stream_answer_from_documents
from desk.tokenization import count_message_tokens, count_text_tokens
from desk.tools.agent_budget import AgentBudget, active_agent_budget
from desk.tools.tool_definitions import describe_tools
from desk.tools.tool_executor import execute_call


def summarize_call(record):
    result = record["result"]
    name = record["tool"]
    if not result["ok"]:
        return str(name) + ": " + result["error"]["code"] + " - " + result["error"]["message"]
    data = result["data"]
    if name == "get_order":
        order = data["order"]
        return "Order " + order["id"] + ": recorded status " + order["status"]
    if name == "check_stock":
        product = data["product"]
        return "SKU " + product["sku"] + ": catalog snapshot stock " + str(product["stock"])
    if name == "calculate":
        return data["expression"] + " = " + data["value"]
    if name == "search_orders":
        order_ids = []
        for order in data["orders"]:
            order_ids.append(order["id"])
        return ("Order search for " + data["customer"] + ": " + str(data["total_matches"])
                + " matches; this page " + ", ".join(order_ids)
                + "; next_offset=" + str(data["next_offset"]))
    if name == "search_policies":
        chunk_ids = []
        for chunk in data["chunks"]:
            chunk_ids.append(chunk["id"])
        return "Policy chunks: " + ", ".join(chunk_ids)
    if name == "draft_email":
        return ("Saved draft " + data["path"] + " to " + data["to"] + "; not sent; "
                + "needs_recipient_email=" + str(data["needs_recipient_email"]))
    if name == "search_catalog":
        return "Catalog search: " + str(data["total_matches"]) + " matches; truncated=" + str(data["truncated"])
    return str(name) + " completed"


def observation_for(record):
    result = record["result"]
    if result["ok"] and record["tool"] == "search_policies":
        result = {"ok": True, "data": {"chunks": result["data"]["chunks"]}}
    return {"call_id": record["call_id"], "tool": record["tool"],
            "arguments": observation_arguments(record), "result": result}


def observation_arguments(record):
    if record["tool"] != "draft_email":
        return record["arguments"]
    try:
        arguments = json.loads(record["arguments"])
    except (TypeError, ValueError):
        return record["arguments"]
    body = arguments.pop("body", "")
    arguments["body_characters"] = len(body)
    return arguments


def remembered_order_items(record):
    items = []
    if record["tool"] != "search_orders" or not record["result"]["ok"]:
        return items
    for order in record["result"]["data"]["orders"]:
        lines = []
        for line in order["line_items"]:
            lines.append({"sku": line["sku"], "quantity": line["quantity"]})
        items.append({"order_id": order["id"], "status": order["status"],
                      "estimated_dispatch_delay_days": order.get("estimated_dispatch_delay_days"),
                      "line_items": lines})
    return items


def plan_calls(config, question, history, records=None, previous_message=""):
    if records is None:
        records = []
    summaries = []
    for record in records:
        summaries.append({"call_id": record["call_id"], "tool": record["tool"],
                          "arguments": observation_arguments(record), "summary": summarize_call(record),
                          "remembered_order_items": remembered_order_items(record)})
    observations = []
    used_tokens = 0
    for record in reversed(records):
        observation = observation_for(record)
        size = count_text_tokens(json.dumps(observation))
        if used_tokens + size <= AGENT_OBSERVATION_TOKEN_LIMIT:
            observations.insert(0, observation)
            used_tokens = used_tokens + size
    retained_history = list(history)
    system_prompt = PLANNING_PROMPT + "\nAvailable tools:\n" + json.dumps(describe_tools())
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
            raise AgentStopped("agent history exceeds the model context budget; retained results are in the trace")
    result = ask_structured(config, messages, "desk_agent_step", TOOL_PLAN_SCHEMA)
    try:
        plan = json.loads(result.answer_text)
    except ValueError:
        raise DeskError("The model returned invalid agent JSON")
    if not isinstance(plan, dict) or set(plan) != {"status", "message", "calls"}:
        raise DeskError("The model returned an invalid agent decision")
    if plan["status"] not in ["continue", "finished", "needs_input"]:
        raise DeskError("The model returned an unknown agent status")
    if not isinstance(plan["calls"], list) or not isinstance(plan["message"], str):
        raise DeskError("The agent decision must contain a message and call list")
    if (plan["status"] == "continue") != (len(plan["calls"]) > 0):
        raise DeskError("Continue needs tool calls; finished and needs_input must have none")
    plan["usage"] = result
    return plan


def make_tool_evidence(records, run_state):
    evidence = []
    used_tokens = 0
    seen_ids = set()
    omitted = 0
    for record in reversed(records):
        result = record["result"]
        if result["ok"] and record["tool"] == "search_policies":
            sources = result["data"]["chunks"]
        else:
            sources = [{"id": "tool:" + record["call_id"],
                        "text": json.dumps(observation_for(record), ensure_ascii=False)}]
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
        lines.append("Any requested work not confirmed above remains incomplete. Draft files were saved locally; nothing was sent.")
    lines.append("Trace: " + str(trace_path))
    if budget.uncertain_requests > 0:
        lines.append("Token and cost totals include conservative reservations for interrupted model requests.")
    return "\n".join(lines)


def stream_tool_answer(config, question, index_folder, history=None, rerank=False, debug=False,
                       max_steps=AGENT_MAX_STEPS, max_tokens=AGENT_MAX_TOKENS,
                       max_cost=AGENT_MAX_COST_DOLLARS, timeout=AGENT_TIMEOUT_SECONDS):
    if history is None:
        history = []
    budget = AgentBudget(max_steps, max_tokens, max_cost, timeout)
    context_token = active_agent_budget.set(budget)
    run_id = uuid.uuid4().hex
    trace_path = Path(*AGENT_TRACE_FOLDER_PARTS) / (run_id + ".jsonl")
    records = []
    seen_calls = set()
    policy_chunks = {}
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
            for step in range(1, max_steps + 1):
                budget.check()
                plan = plan_calls(config, question, history, records, message)
                steps_completed = step
                message = plan["message"]
                write_agent_trace(trace_path, {"event": "decision", "step": step,
                                  "status": plan["status"], "message": message,
                                  "requested_calls": len(plan["calls"]), "calls": plan["calls"]}, budget, debug=debug)
                if plan["status"] != "continue":
                    status = plan["status"]
                    reason = status
                    break
                batch_call_number = 1
                for call in plan["calls"]:
                    budget.check()
                    record = execute_call(call, len(records) + 1, run_id, index_folder, history, rerank,
                                          seen_calls=seen_calls, step_number=step,
                                          batch_call_number=batch_call_number, policy_chunks=policy_chunks)
                    records.append(record)
                    result = record["result"]
                    if result["ok"] and record["tool"] == "search_policies":
                        for chunk in result["data"]["chunks"]:
                            policy_chunks[chunk["id"]] = chunk["text"]
                    event = {"event": "tool", "step": step, "call_id": record["call_id"],
                             "tool": record["tool"], "arguments": record["arguments"],
                             "ok": result["ok"], "result_size_bytes": len(json.dumps(result).encode("utf-8")),
                             "summary": summarize_call(record)}
                    if debug:
                        event["result"] = result
                    write_agent_trace(trace_path, event, budget, debug=debug)
                    if not result["ok"] and result["error"]["code"] in ["repeated_call", "agent_stopped", "call_limit"]:
                        raise AgentStopped(result["error"]["message"])
                    batch_call_number = batch_call_number + 1
        except (AgentStopped, DeskError) as error:
            reason = str(error)
            status = "stopped"

        run_state = {"status": status, "stop_reason": reason, "agent_note": message,
                     "steps_completed": steps_completed, "tool_calls": len(records),
                     "trace_path": str(trace_path), "nothing_sent": True,
                     "delay_basis": "Dispatch-delay estimates, not confirmed delivery delays; missing recipient emails may use customer-name placeholders."}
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
            except (AgentStopped, DeskError) as error:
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
        active_agent_budget.reset(context_token)


def answer_with_tools(config, question, index_folder, rerank=False, debug=False,
                      max_steps=AGENT_MAX_STEPS, max_tokens=AGENT_MAX_TOKENS,
                      max_cost=AGENT_MAX_COST_DOLLARS, timeout=AGENT_TIMEOUT_SECONDS):
    result = None
    events = stream_tool_answer(config, question, index_folder, rerank=rerank, debug=debug,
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

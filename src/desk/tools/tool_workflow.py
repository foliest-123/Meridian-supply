from desk.constants import PLANNING_PROMPT, TOOL_ANSWER_RULE, TOOL_EVIDENCE_TOKEN_LIMIT, TOOL_PLAN_SCHEMA
import json
import sys
import time
import uuid

from desk.client import ask_structured
from desk.constants import CHAT_CONTEXT_TOKEN_LIMIT, CHAT_OUTPUT_TOKEN_RESERVE
from desk.errors import ConfigError, DeskError
from desk.rag.generation.grounded_answers import stream_answer_from_documents
from desk.retry import call_with_retry
from desk.tokenization import count_message_tokens, count_text_tokens
from desk.tools.tool_definitions import describe_tools
from desk.tools.tool_executor import execute_call


def plan_calls(config, question, history):
    retained_history = list(history)

    system_prompt = (PLANNING_PROMPT + "\nAvailable tools:\n" + json.dumps(describe_tools()))

    while True:
        messages = [
            {"role": "system", "content": system_prompt}
        ]

        for message in retained_history:
            messages.append(dict(message))

        messages.append({
            "role": "user",
            "content": question
        })

        request_tokens = (
            count_message_tokens(messages)
            + count_text_tokens(json.dumps(TOOL_PLAN_SCHEMA))
        )

        if request_tokens <= CHAT_CONTEXT_TOKEN_LIMIT - CHAT_OUTPUT_TOKEN_RESERVE:
            break

        if len(retained_history) == 0:
            raise ConfigError(
                "The question and tool descriptions exceed the context budget"
            )

        retained_history = retained_history[2:]

    def request_plan():
        return ask_structured(config, messages, "desk_tool_calls", TOOL_PLAN_SCHEMA)

    result = call_with_retry(request_plan)

    try:
        plan = json.loads(result.answer_text)

    except ValueError as error:
        raise DeskError(
            "The model returned an invalid tool plan: " + str(error)
        )

    if not isinstance(plan, dict):
        raise DeskError("The model returned an invalid tool-call list")

    if set(plan) != {"calls"}:
        raise DeskError("The model returned an invalid tool-call list")

    if not isinstance(plan["calls"], list):
        raise DeskError("The model returned an invalid tool-call list")

    return {
        "calls": plan["calls"],
        "usage": result
    }


def make_tool_evidence(records):
    evidence = []
    summaries = []
    used_tokens = 0

    for record in records:
        result = record["result"]

        summary = {
            "call_id": record["call_id"],
            "tool": record["tool"],
            "arguments": record["arguments"],
            "ok": result["ok"]
        }

        sources = []

        if result["ok"] and record["tool"] == "search_policies":
            sources = result["data"]["chunks"]
            summary["retrieved_chunks"] = len(sources)

        else:
            source = {
                "id": "tool:" + record["call_id"],
                "text": json.dumps(
                    {
                        "tool": record["tool"],
                        "result": result
                    },
                    ensure_ascii=False
                )
            }

            sources = [source]

        omitted = 0

        for source in sources:
            source_tokens = count_text_tokens(source["text"])

            if used_tokens + source_tokens > TOOL_EVIDENCE_TOKEN_LIMIT:
                omitted = omitted + 1
                continue

            evidence.append(source)
            used_tokens = used_tokens + source_tokens

        summary["omitted_sources"] = omitted
        summaries.append(summary)

    batch_summary = {
        "rounds_executed": 1,
        "additional_rounds_available": False,
        "limitations": [
            "Order lookup requires an exact order ID; searching all orders by customer is unavailable.",
            "Dependent tool calls need another turn; only one independent batch runs per turn.",
            "Tools cannot change orders or send messages."
        ],
        "calls": summaries
    }   

    evidence.append({
        "id": "tool:batch",
        "text": json.dumps(batch_summary, ensure_ascii=False)
    })

    return evidence


def stream_tool_answer( config, question, index_folder, history=None, rerank=False, debug=False):
    started = time.perf_counter()

    if history is None:
        history = []

    plan = plan_calls(config, question, history)

    turn_id = uuid.uuid4().hex
    records = []
    call_number = 1

    for call in plan["calls"]:
        record = execute_call(call, call_number, turn_id, index_folder, history, rerank)

        records.append(record)

        if debug:
            print(
                "Tool call: " + json.dumps(record, ensure_ascii=False),
                file=sys.stderr
            )

        call_number = call_number + 1

    evidence = make_tool_evidence(records)

    events = stream_answer_from_documents(config, question, evidence, history=history,
                                          answer_rules=TOOL_ANSWER_RULE)

    try:
        for event in events:
            if event["type"] == "result":
                result = event["result"]

                result.input_tokens = (result.input_tokens + plan["usage"].input_tokens)

                result.output_tokens = (result.output_tokens + plan["usage"].output_tokens)

                result.latency_seconds = time.perf_counter() - started

            yield event

    finally:
        events.close()


def answer_with_tools(config, question, index_folder, rerank=False, debug=False):
    result = None

    events = stream_tool_answer(config, question, index_folder, rerank=rerank, debug=debug)

    try:
        for event in events:
            if event["type"] == "result":
                result = event["result"]

    finally:
        events.close()

    if result is None:
        raise DeskError("The tool response did not complete")

    return result

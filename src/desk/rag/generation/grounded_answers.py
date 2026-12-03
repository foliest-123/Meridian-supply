
import copy
import datetime
import json
import time

from desk.client import Result, ask_structured, stream_structured
from desk.constants import RAG_ANSWER_SCHEMA, RAG_ANSWER_SCHEMA_NAME, RAG_NO_ANSWER,\
                           RAG_SYSTEM_PROMPT
from desk.retry import call_with_retry
from desk.constants import CHAT_CONTEXT_TOKEN_LIMIT, CHAT_OUTPUT_TOKEN_RESERVE, CHAT_HISTORY_RULE
from desk.errors import ConfigError, DeskError
from desk.rag.generation.claim_stream import ClaimStream
from desk.tokenization import count_message_tokens, count_text_tokens


def build_document_context(chunks):
    context_parts = []

    for chunk in chunks:
        context = "[" + chunk["id"] + "]\n" + chunk["text"]
        context_parts.append(context)

    return "\n\n".join(context_parts)


def build_grounded_messages(question, chunks, history, system_prompt=RAG_SYSTEM_PROMPT):
    document_context = build_document_context(chunks)
    current_date = datetime.date.today().isoformat()

    messages = []

    system_message = {
        "role": "system",
        "content": system_prompt
    }

    messages.append(system_message)

    for message in history:
        messages.append(dict(message))

    user_message = (
        "Current date: " + current_date
        + "\nEvidence sources (document chunks or tool results):\n" + document_context
        + "\n\nQuestion: " + question
    )

    messages.append({
        "role": "user",
        "content": user_message
    })
    return messages


def parse_answer(answer_text):
    try:
        answer = json.loads(answer_text)
        return answer

    except ValueError:
        return None


def create_chunks_by_id(chunks):
    chunks_by_id = {}

    for chunk in chunks:
        chunk_id = chunk["id"]
        chunk_text = chunk["text"]

        chunks_by_id[chunk_id] = chunk_text

    return chunks_by_id


def normalize_evidence_text(text):
    text = text.replace("**", "")
    normalized_text = " ".join(text.split())

    return normalized_text


def validate_claim(claim, chunks_by_id, history_ids=None):
    if not isinstance(claim, dict):
        return None

    claim_text = claim.get("text")
    citation = claim.get("citation")
    quote = claim.get("quote")

    if not isinstance(claim_text, str) or claim_text.strip() == "":
        return None

    if "[" in claim_text or "]" in claim_text:
        return None

    if not isinstance(citation, str):
        return None

    if citation not in chunks_by_id:
        return None

    if not isinstance(quote, str) or quote.strip() == "":
        return None

    normalized_quote = normalize_evidence_text(quote)
    source_text = chunks_by_id[citation]
    normalized_source = normalize_evidence_text(source_text)

    if normalized_quote not in normalized_source:
        return None

    if history_ids is not None and citation in history_ids:
        return claim_text.strip()

    rendered_claim = claim_text.strip() + " [" + citation + "]"

    return rendered_claim


def build_answer_schema(chunks, include_history=False):
    schema = copy.deepcopy(RAG_ANSWER_SCHEMA)

    citation_ids = []

    for chunk in chunks:
        citation_ids.append(chunk["id"])

    claim_schema = schema["properties"]["claims"]["items"]
    fields = claim_schema["properties"]
    fields["citation"]["enum"] = citation_ids
    claim_schema["properties"] = {
        "citation": fields["citation"],
        "quote": fields["quote"],
        "text": fields["text"]
    }
    claim_schema["required"] = ["citation", "quote", "text"]

    if include_history:
        schema["properties"]["missing_source"] = {
            "type": "string", "enum": ["none", "conversation", "documents"]
        }
        schema["required"].append("missing_source")
        if len(citation_ids) == 0:
            fields["citation"]["enum"] = ["unavailable"]

    return schema


def render_grounded_answer(answer_text, chunks, history_ids=None):
    answer = parse_answer(answer_text)
    if not isinstance(answer, dict):
        return RAG_NO_ANSWER

    if answer.get("answerable") is not True:
        return RAG_NO_ANSWER

    claims = answer.get("claims")

    if not isinstance(claims, list) or len(claims) == 0:
        return RAG_NO_ANSWER

    chunks_by_id = create_chunks_by_id(chunks)

    rendered_claims = []

    for claim in claims:
        rendered_claim = validate_claim(claim, chunks_by_id, history_ids)

        if rendered_claim is None:
            return RAG_NO_ANSWER

        rendered_claims.append(rendered_claim)

    return "\n".join(rendered_claims)


def answer_from_documents(config, question, chunks, history=None):
    start_time = time.perf_counter()

    if len(chunks) == 0:
        return Result(RAG_NO_ANSWER, 0, 0, 0.0)

    if history is None:
        history = []

    messages = build_grounded_messages(question, chunks, history)
    answer_schema = build_answer_schema(chunks)

    def make_one_request():
        return ask_structured(config, messages, RAG_ANSWER_SCHEMA_NAME, answer_schema)

    result = call_with_retry(make_one_request)
    result.raw_answer_text = result.answer_text
    grounded_answer = render_grounded_answer(result.answer_text, chunks)
    result.answer_text = grounded_answer
    result.latency_seconds = time.perf_counter() - start_time

    return result



def build_chat_request(question, chunks, history, answer_rules=""):
    retained_history = []

    for message in history:
        retained_history.append(dict(message))

    while True:
        evidence = list(chunks)
        history_ids = set()
        annotated_history = []
        message_number = 1

        for message in retained_history:
            reference_id = "history-" + message["role"] + "-" + str(message_number)
            history_ids.add(reference_id)
            evidence.append({"id": reference_id, "text": message["content"]})
            annotated_history.append({
                "role": message["role"],
                "content": "[" + reference_id + "]\n" + message["content"]
            })
            message_number = message_number + 1

        system_prompt = RAG_SYSTEM_PROMPT + "\n" + CHAT_HISTORY_RULE
        
        if answer_rules:
            system_prompt = system_prompt + "\n" + answer_rules
        
        messages = build_grounded_messages(question, chunks, annotated_history, system_prompt)
        schema = build_answer_schema(evidence, include_history=True)

        message_tokens = count_message_tokens(messages)
        schema_tokens = count_text_tokens(json.dumps(schema))

        request_tokens = message_tokens + schema_tokens
        available_tokens = CHAT_CONTEXT_TOKEN_LIMIT - CHAT_OUTPUT_TOKEN_RESERVE

        if request_tokens <= available_tokens:
            return {
                "messages": messages,
                "schema": schema,
                "evidence": evidence,
                "evidence_by_id": create_chunks_by_id(evidence),
                "history_ids": history_ids
            }

        if not retained_history:
            raise ConfigError(
                "The question and retrieved documents exceed the chat context budget. "
                "Please shorten the question."
            )

        retained_history = retained_history[2:]


def stream_answer_from_documents(config, question, chunks, history=None, answer_rules=""):
    if history is None:
        history = []

    request = build_chat_request(question, chunks, history, answer_rules=answer_rules)
    evidence_by_id = request["evidence_by_id"]
    history_ids = request["history_ids"]

    claim_stream = ClaimStream()

    shown_prefix = ""
    rendered_claims = []
    emitted_text = False
    invalid_claim = False
    result = None

    events = stream_structured(config, request["messages"], RAG_ANSWER_SCHEMA_NAME,
                               request["schema"])

    try:
        for event in events:
            if event["type"] == "result":
                result = event["result"]
                continue

            updates = claim_stream.feed(event["text"])

            for update in updates:
                claim = update["values"]

                rendered_claim = validate_claim(claim, evidence_by_id, history_ids)

                if rendered_claim is None:
                    if update["complete"]:
                        invalid_claim = True

                    continue

                if invalid_claim:
                    continue

                current_text = claim["text"].strip()

                if not current_text.startswith(shown_prefix):
                    raise DeskError(
                        "The streamed claim changed after it was displayed."
                    )

                text_delta = current_text[len(shown_prefix):]

                if text_delta:
                    emitted_text = True
                    yield {"type": "text", "text": text_delta}

                shown_prefix = current_text

                if update["complete"]:
                    citation_text = " [" + claim["citation"] + "]\n"

                    if claim["citation"] in history_ids:
                        citation_text = "\n"

                    yield {"type": "text", "text": citation_text}

                    rendered_claims.append(rendered_claim)
                    shown_prefix = ""

    finally:
        events.close()

    if result is None:
        raise DeskError("The grounded response did not complete.")

    validated_answer = render_grounded_answer(result.answer_text, request["evidence"], history_ids)

    if emitted_text:
        if invalid_claim:
            raise DeskError(
                "The streamed response did not pass final validation. "
                "Its partial output was not saved to history."
            )

        if shown_prefix != "":
            raise DeskError(
                "The streamed response did not pass final validation. "
                "Its partial output was not saved to history."
            )

        if validated_answer != "\n".join(rendered_claims):
            raise DeskError(
                "The streamed response did not pass final validation. "
                "Its partial output was not saved to history."
            )

    else:
        yield {"type": "text", "text": validated_answer}

    result.answer_text = validated_answer

    yield {"type": "result", "result": result}

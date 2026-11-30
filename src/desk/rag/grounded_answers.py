
import copy
import datetime
import json
import time

from desk.client import Result, ask_structured
from desk.constants import RAG_ANSWER_SCHEMA, RAG_ANSWER_SCHEMA_NAME, RAG_NO_ANSWER,\
                           RAG_SYSTEM_PROMPT
from desk.retry import call_with_retry


def build_document_context(chunks):
    context_parts = []

    for chunk in chunks:
        context = "[" + chunk["id"] + "]\n" + chunk["text"]
        context_parts.append(context)

    return "\n\n".join(context_parts)


def build_grounded_messages(question, chunks, history):
    document_context = build_document_context(chunks)
    current_date = datetime.date.today().isoformat()

    messages = []

    system_message = {
        "role": "system",
        "content": RAG_SYSTEM_PROMPT
    }

    messages.append(system_message)

    for message in history:
        messages.append(dict(message))

    user_message = (
        "Current date: " + current_date
        + "\nRetrieved documents:\n" + document_context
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


def validate_claim(claim, chunks_by_id):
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

    rendered_claim = claim_text.strip() + " [" + citation + "]"

    return rendered_claim


def build_answer_schema(chunks):
    schema = copy.deepcopy(RAG_ANSWER_SCHEMA)

    citation_ids = []

    for chunk in chunks:
        citation_ids.append(chunk["id"])

    citation_field = schema["properties"]["claims"]["items"]["properties"]["citation"]

    citation_field["enum"] = citation_ids

    return schema


def render_grounded_answer(answer_text, chunks):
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
        rendered_claim = validate_claim(claim, chunks_by_id)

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
    grounded_answer = render_grounded_answer(result.answer_text, chunks)
    result.answer_text = grounded_answer
    result.latency_seconds = time.perf_counter() - start_time

    return result

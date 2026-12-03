
import datetime
import json
import os

from desk.client import ollama_model_digest
from desk.constants import RAG_ANSWER_SCHEMA, RAG_CACHE_FOLDER_PARTS, RAG_JUDGE_MODEL, \
                           RAG_SYSTEM_PROMPT
from desk.errors import DataError
from desk.rag.shared.artifacts import content_hash, read_json, write_json
from desk.rag.generation.grounded_answers import answer_from_documents
from desk.rag.shared.helper_models import helper_request


def cached_answer(config, question, chunks, history):
    identity = {
        "provider": config.provider,
        "model": config.model_name,
        "base_url": config.base_url,
        "question": question,
        "history": history,
        "context": [],
        "system": RAG_SYSTEM_PROMPT,
        "schema": RAG_ANSWER_SCHEMA,
        "version": 2,
        "reference_date": datetime.date.today().isoformat()
    }

    if config.provider == "ollama":
        endpoint = config.base_url

        if endpoint is None:
            endpoint = "http://localhost:11434"

        identity["model_digest"] = ollama_model_digest(config.model_name, endpoint)

    for chunk in chunks:
        context = {
            "id": chunk["id"],
            "text": chunk["text"]
        }

        identity["context"].append(context)

    cache_hash = content_hash(identity)

    file_path = os.path.join(
        *RAG_CACHE_FOLDER_PARTS,
        "answers",
        cache_hash + ".json"
    )

    if os.path.exists(file_path):
        record = read_json(file_path)
        record["cache_hit"] = True

        return record

    result = answer_from_documents(config, question, chunks, history=history)

    raw = getattr(result, "raw_answer_text", "")
    claims = []

    if raw:
        parsed = json.loads(raw)

        if isinstance(parsed, dict):
            if isinstance(parsed.get("claims"), list):
                claims = parsed["claims"]

    record = {
        "answer": result.answer_text,
        "raw": raw,
        "claims": claims,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "latency": result.latency_seconds,
        "cache_hit": False,
        "reference_date": identity["reference_date"]
    }

    write_json(file_path, record)

    return record


def judge_faithfulness(answer, chunks):
    if not answer["claims"] or answer["answer"] == "not in the documents":
        return {
            "claim_count": 0,
            "supported": 0,
            "judged": 0,
            "helper": None,
            "judgments": []
        }

    claim_ids = list(range(len(answer["claims"])))

    judgment_properties = {}
    numbered_claims = []
    for claim_number in claim_ids:
        judgment_properties[str(claim_number)] = {"type": "string", "enum": ["supported", "unsupported", "unclear"]}
        numbered_claims.append({"claim_id": str(claim_number), "claim": answer["claims"][claim_number]})
    schema = {"type": "object", "additionalProperties": False,
              "properties": {"judgments": {"type": "object", "additionalProperties": False,
                  "properties": judgment_properties, "required": list(judgment_properties)}},
              "required": ["judgments"]}
    evidence = []

    for chunk in chunks:
        evidence.append({
            "id": chunk["id"],
            "text": chunk["text"]
        })

    instruction = (
        "Judge each numbered answer claim against only the supplied retrieved documents. "
        "Do not assume the answer or its quote is correct. Check numeric ranges, units, dates, "
        "negation, product identity, policy precedence and whether the cited source actually entails "
        "the entire claim. supported=fully supported; unsupported=contradicted or absent; unclear=not "
        "enough evidence. Never use training facts. Use each provided claim_id exactly once as a judgments key. Return labels only, without explanations."
    )

    helper = helper_request(
        RAG_JUDGE_MODEL,
        instruction,
        {
            "claims": numbered_claims,
            "evidence": evidence,
            "current_date": datetime.date.today().isoformat()
        },
        "faithfulness",
        schema
    )

    data = helper["data"]

    if not isinstance(data, dict) or not isinstance(data.get("judgments"), dict):
        raise DataError("Faithfulness judge did not return keyed judgments")
    if set(data["judgments"]) != set(judgment_properties):
        raise DataError("Faithfulness judge omitted or invented claim IDs")
    supported = 0
    judgments = []
    for claim_id in judgment_properties:
        label = data["judgments"][claim_id]
        if label not in ["supported", "unsupported", "unclear"]:
            raise DataError("Invalid faithfulness judgment")
        judgments.append({"claim": int(claim_id), "label": label})
        if label == "supported":
            supported = supported + 1
    return {"claim_count": len(claim_ids), "supported": supported, "judged": len(judgments),
            "helper": helper, "judgments": judgments}

import re

from desk.constants import RAG_EXACT_SKU_PATTERN, RAG_REWRITE_MODEL
from desk.errors import DataError
from desk.rag.shared.helper_models import helper_request


REWRITE_SCHEMA = {"type": "object", "additionalProperties": False,
                  "properties": {"query": {"type": "string"}}, "required": ["query"]}


def rewrite_query(question, history):
    if len(history) == 0:
        return {"query": question, "helper": None}
    instruction = (
        "Rewrite the latest user question as one standalone search query using conversation history. "
        "Do not answer it. Resolve pronouns and ordered references such as the second one. Preserve "
        "exact identifiers including leading zeros, all relevant numbers, negation and dates. "
        "Do not switch topics: bulk after a returns question means bulk returns, not bulk pricing. "
        "Never invent a product identifier or an unstated fact. Return only the search query in query."
    )
    result = helper_request(RAG_REWRITE_MODEL, instruction, {"question": question, "history": history}, "search_query", REWRITE_SCHEMA)
    data = result["data"]
    if not isinstance(data, dict) or not isinstance(data.get("query"), str) or data["query"].strip() == "":
        raise DataError("Rewriter did not return a nonempty search query")
    query = data["query"].strip()
    source_text = question
    for message in history:
        source_text = source_text + "\n" + message["content"]
    allowed_identifiers = set(re.findall(RAG_EXACT_SKU_PATTERN, source_text))
    for identifier in re.findall(RAG_EXACT_SKU_PATTERN, query):
        if identifier not in allowed_identifiers:
            raise DataError("Rewriter invented a SKU: " + identifier)
    for identifier in re.findall(RAG_EXACT_SKU_PATTERN, question):
        if identifier not in query:
            raise DataError("Rewriter dropped an explicit SKU: " + identifier)
    source_numbers = set(re.findall(r"\d+(?:[.,]\d+)*", source_text))
    query_numbers = set(re.findall(r"\d+(?:[.,]\d+)*", query))
    original_numbers = set(re.findall(r"\d+(?:[.,]\d+)*", question))
    if not query_numbers.issubset(source_numbers):
        raise DataError("Rewriter introduced numbers not present in the conversation")
    if not original_numbers.issubset(query_numbers):
        raise DataError("Rewriter dropped numbers from the current question")
    return {"query": query, "helper": result}

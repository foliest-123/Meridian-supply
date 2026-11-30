
import datetime
import hashlib
import json
import os
import re

import requests

from desk.constants import (
    RAG_CHUNK_TOKENS,
    RAG_EFFECTIVE_DATE_PATTERN,
    RAG_INDEX_VERSION,
    RAG_OVERLAP_TOKENS,
    RAG_TOKENIZER,
)
from desk.errors import ConfigError, DataError


def load_policy_documents(input_folder):
    documents = []

    try:
        for folder_path, folder_names, file_names in os.walk(input_folder):
            folder_names.sort()

            for file_name in sorted(file_names):
                if not file_name.lower().endswith(".md"):
                    continue

                file_path = os.path.join(folder_path, file_name)

                with open(file_path, "r", encoding="utf-8-sig") as source_file:
                    text = source_file.read()

                if text.strip() == "":
                    continue

                source_name = os.path.relpath(file_path, input_folder).replace(os.sep, "/")

                effective_date = None

                date_match = re.search(RAG_EFFECTIVE_DATE_PATTERN, text)

                if date_match is not None:
                    effective_date = date_match.group(1)
                    datetime.date.fromisoformat(effective_date)

                document = {
                    "source": source_name,
                    "text": text,
                    "effective_date": effective_date
                }

                documents.append(document)

    except (OSError, UnicodeError, ValueError) as error:
        raise DataError("Could not read policy documents: " + str(error))

    if len(documents) == 0:
        raise DataError(
            "No nonempty Markdown policy documents found in " + input_folder
        )

    return documents


def get_tokenizer():
    try:
        import tiktoken

    except ImportError:
        raise ConfigError('Install dependencies first: pip install -e ".[dev]"')

    try:
        tokenizer = tiktoken.get_encoding(RAG_TOKENIZER)
        return tokenizer

    except (OSError, requests.exceptions.RequestException) as error:
        raise ConfigError(
            "Could not load the tokenizer vocabulary. First use needs network access: "
            + str(error)
        )


def split_documents(documents, tokenizer=None):
    if RAG_CHUNK_TOKENS <= 0:
        raise ConfigError(
            "Chunk size must be positive and overlap must be smaller than chunk size"
        )

    if RAG_OVERLAP_TOKENS < 0 or RAG_OVERLAP_TOKENS >= RAG_CHUNK_TOKENS:
        raise ConfigError(
            "Chunk size must be positive and overlap must be smaller than chunk size"
        )

    if tokenizer is None:
        tokenizer = get_tokenizer()

    chunks = []

    for document in documents:
        token_ids = tokenizer.encode(document["text"], disallowed_special=())

        start_position = 0
        chunk_number = 1

        while start_position < len(token_ids):
            end_position = start_position + RAG_CHUNK_TOKENS

            if end_position > len(token_ids):
                end_position = len(token_ids)

            chunk_text = tokenizer.decode(token_ids[start_position:end_position])

            chunk = {
                "id": document["source"] + "#" + str(chunk_number),
                "source": document["source"],
                "number": chunk_number,
                "effective_date": document["effective_date"],
                "text": chunk_text,
                "start_token": start_position,
                "end_token": end_position
            }

            chunks.append(chunk)

            if end_position == len(token_ids):
                break

            start_position = end_position - RAG_OVERLAP_TOKENS
            chunk_number = chunk_number + 1

    return chunks


def document_fingerprint(documents, settings):
    payload = {
        "version": RAG_INDEX_VERSION,
        "documents": documents,
        "settings": settings
    }
    serialized_payload = json.dumps(payload, sort_keys=True, ensure_ascii=False)

    fingerprint = hashlib.sha256(serialized_payload.encode("utf-8")).hexdigest()
    return fingerprint

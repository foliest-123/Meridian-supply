
import math
import os

from desk.client import PreparedRequest, read_error_message, read_retry_after_seconds, \
                                        send_request, ollama_model_digest
from desk.config import Config
from desk.constants import OLLAMA_DEFAULT_BASE_URL, PROVIDER_OLLAMA, RAG_EMBEDDING_PATH, \
                            RAG_CACHE_FOLDER_PARTS, RAG_EMBEDDING_BATCH_SIZE
from desk.errors import ApiError, DataError
from desk.retry import call_with_retry
from desk.rag.shared.artifacts import content_hash, read_json, write_json


def embed_texts(texts, model_name, base_url=OLLAMA_DEFAULT_BASE_URL):
    if len(texts) == 0:
        return []

    configuration = Config(PROVIDER_OLLAMA, model_name, base_url=base_url)
    embedding_url = base_url.rstrip("/") + RAG_EMBEDDING_PATH

    headers = {
        "content-type": "application/json"
    }

    request_data = {
        "model": model_name,
        "input": texts,
        "truncate": False
    }

    prepared_request = PreparedRequest(embedding_url, headers, request_data)

    def make_embedding_request():
        response = send_request(configuration, prepared_request)

        if response.status_code != 200:
            error_message = read_error_message(response)

            raise ApiError(
                "Embedding request failed: " + error_message
                + ". Ensure Ollama is running and run: ollama pull " + model_name,
                status_code=response.status_code,
                retry_after_seconds=read_retry_after_seconds(response)
            )

        try:
            response_data = response.json()

        except ValueError as error:
            raise DataError("Embedding response is not JSON: " + str(error))

        if not isinstance(response_data, dict):
            raise DataError("Embedding response must be an object")

        return response_data.get("embeddings")

    vectors = call_with_retry(make_embedding_request)

    validate_vectors(vectors, len(texts))
    return vectors


def validate_vectors(vectors, expected_count):
    if not isinstance(vectors, list):
        raise DataError("Embedding count does not match the number of input texts")

    if len(vectors) != expected_count:
        raise DataError("Embedding count does not match the number of input texts")

    dimensions = None

    for vector in vectors:
        if not isinstance(vector, list) or len(vector) == 0:
            raise DataError("Embedding vectors must be nonempty numeric lists")

        if dimensions is None:
            dimensions = len(vector)

        if len(vector) != dimensions:
            raise DataError("Embedding vectors have inconsistent dimensions")

        squared_length = 0.0

        for coordinate in vector:
            if isinstance(coordinate, bool):
                raise DataError("Embedding vectors must contain finite numbers")

            if not isinstance(coordinate, (int, float)):
                raise DataError("Embedding vectors must contain finite numbers")

            if not math.isfinite(coordinate):
                raise DataError("Embedding vectors must contain finite numbers")

            squared_length = squared_length + coordinate * coordinate

        if squared_length == 0:
            raise DataError("An embedding vector has zero length")



def cached_embeddings(texts, model_name, base_url):

    digest = ollama_model_digest(model_name, base_url)

    vectors = []
    missing_positions = []
    missing_texts = []
    paths = []

    for text in texts:
        identity = {
            "text": text,
            "model": model_name,
            "digest": digest,
            "url": base_url
        }

        file_path = os.path.join(*RAG_CACHE_FOLDER_PARTS, "embeddings",
                                 content_hash(identity) + ".json")

        paths.append(file_path)

        if os.path.exists(file_path):
            vector = read_json(file_path)
            validate_vectors([vector], 1)
            vectors.append(vector)

        else:
            missing_positions.append(len(vectors))
            missing_texts.append(text)
            vectors.append(None)

    batch_start = 0

    while batch_start < len(missing_texts):
        batch_texts = missing_texts[
            batch_start:batch_start + RAG_EMBEDDING_BATCH_SIZE
        ]

        batch_vectors = embed_texts(batch_texts, model_name, base_url)

        for offset in range(len(batch_vectors)):
            position = missing_positions[batch_start + offset]

            vectors[position] = batch_vectors[offset]

            write_json(paths[position], vectors[position])

        batch_start = batch_start + len(batch_texts)

    validate_vectors(vectors, len(texts))

    return vectors



import os

from desk.constants import RAG_CHUNK_TOKENS, RAG_OVERLAP_TOKENS, RAG_TOKENIZER, RAG_TOP_CHUNKS
from desk.errors import DataError
from desk.rag.policy_documents import document_fingerprint, load_policy_documents,\
                                      split_documents
from desk.rag.text_embeddings import embed_texts, validate_vectors
from desk.rag.vector_store import index_file_path, load_index, read_manifest, save_index,\
                                  search_index


def ingest_documents(input_folder, index_folder, model_name, base_url, force=False):
    documents = load_policy_documents(input_folder)

    settings = {
        "embedding_model": model_name,
        "embedding_url": base_url.rstrip("/"),
        "chunk_tokens": RAG_CHUNK_TOKENS,
        "overlap_tokens": RAG_OVERLAP_TOKENS,
        "tokenizer": RAG_TOKENIZER
    }

    fingerprint = document_fingerprint(documents, settings)
    previous_manifest = read_manifest(index_folder)

    # Prevent duplicate embeddings
    if not force and previous_manifest is not None:
        if previous_manifest["fingerprint"] == fingerprint:
            stored_index = load_index(index_folder)

            return {
                "status": "unchanged",
                "documents": len(documents),
                "chunks": len(stored_index["chunks"])
            }

    chunks = split_documents(documents)

    texts = []

    for chunk in chunks:
        chunk_text = chunk["source"] + "\n" + chunk["text"]
        texts.append(chunk_text)

    vectors = embed_texts(texts, model_name, base_url)
    save_index(index_folder, chunks, vectors, fingerprint, settings)

    if previous_manifest is not None:
        try:
            file_keys = ["index_file", "chunks_file"]

            for file_key in file_keys:
                file_name = previous_manifest[file_key]
                old_path = index_file_path(index_folder, file_name)

                if os.path.exists(old_path):
                    os.remove(old_path)

        except OSError as error:
            raise DataError(
                "New index is active, but old index files could not be removed: "
                + str(error)
            )

    return {
        "status": "indexed",
        "documents": len(documents),
        "chunks": len(chunks)
    }


def retrieve_chunks(question, index_folder):
    if question.strip() == "":
        raise DataError("Question must not be empty")

    stored_index = load_index(index_folder)

    settings = stored_index["manifest"]["settings"]

    model_name = settings["embedding_model"]
    base_url = settings["embedding_url"]

    vectors = embed_texts([question], model_name, base_url)

    query_vector = vectors[0]

    retrieved_chunks = search_index(stored_index, query_vector, RAG_TOP_CHUNKS)

    return retrieved_chunks

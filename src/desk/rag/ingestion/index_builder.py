import os

from desk.constants import (
    RAG_CATALOG_FILE, RAG_CHUNK_TOKENS, RAG_INDEX_VERSION, RAG_OVERLAP_TOKENS,
    RAG_SELECTED_PROFILE_FILE, RAG_TOKENIZER,
)
from desk.rag.shared.artifacts import baseline_profile, read_json
from desk.rag.ingestion.catalog_documents import load_catalog_documents
from desk.rag.ingestion.policy_documents import document_fingerprint, load_policy_documents, split_documents
from desk.rag.ingestion.section_chunks import make_context_chunk, split_structured_documents
from desk.rag.ingestion.text_embeddings import cached_embeddings
from desk.rag.retrieval.vector_store import index_file_path, load_index, read_manifest, save_index
from desk.errors import DataError
from desk.client import ollama_model_digest


def load_corpus(input_folder):
    documents = load_policy_documents(input_folder)
    documents.extend(load_catalog_documents(RAG_CATALOG_FILE))
    return documents


def selected_profile():
    if not os.path.exists(RAG_SELECTED_PROFILE_FILE):
        return baseline_profile()
    
    profile = read_json(RAG_SELECTED_PROFILE_FILE)["profile"]
    required = baseline_profile()
    
    if not isinstance(profile, dict) or set(profile) != set(required):
        raise DataError("Selected retrieval profile has invalid technique names")
    
    for value in profile.values():
        if not isinstance(value, bool):
            raise DataError("Selected retrieval profile values must be true or false")
    
    return profile


def fixed_chunks_with_provenance(documents):
    chunks = []
    for document in documents:
        previous_start = 0
        for chunk in split_documents([document]):
            start = document["text"].find(chunk["text"], previous_start)
            if start < 0:
                raise DataError("A fixed chunk could not be mapped back to its source")
            end = start + len(chunk["text"])
            enriched = make_context_chunk(document, start, end, "Full document", chunk["number"], False)
            enriched["start_token"] = chunk["start_token"]
            enriched["end_token"] = chunk["end_token"]
            chunks.append(enriched)
            previous_start = start + 1
    return chunks


def ingest_documents(input_folder, index_folder, model_name, base_url, force=False, profile=None):
    if profile is None:
        profile = selected_profile()

    documents = load_corpus(input_folder)

    settings = {
        "version": RAG_INDEX_VERSION,
        "embedding_model": model_name,
        "embedding_url": base_url.rstrip("/"),
        "embedding_digest": ollama_model_digest(model_name, base_url),
        "chunk_tokens": RAG_CHUNK_TOKENS,
        "overlap_tokens": RAG_OVERLAP_TOKENS,
        "tokenizer": RAG_TOKENIZER,
        "profile": dict(profile)
    }

    fingerprint = document_fingerprint(documents, settings)
    previous_manifest = read_manifest(index_folder)

    is_document_inchanged = previous_manifest["fingerprint"] == fingerprint
    
    if not force and previous_manifest is not None and is_document_inchanged:
        stored_index = load_index(index_folder)

        return {
            "status": "unchanged",
            "documents": len(documents),
            "chunks": len(stored_index["chunks"])
        }

    if profile["structure"]:
        #Split based on headings, sections, para, token limit
        chunks = split_structured_documents(documents)
    else:
        #Splits based on predefined fixed token limit
        chunks = fixed_chunks_with_provenance(documents)

    texts = []

    for chunk in chunks:
        texts.append(chunk["source"] + "\n" + chunk["text"])

    vectors = cached_embeddings(texts, model_name, base_url)

    save_index(index_folder, chunks, vectors, fingerprint, settings)

    if previous_manifest is not None:
        for key in ["index_file", "chunks_file"]:
            old_path = index_file_path(index_folder, previous_manifest[key])

            if os.path.exists(old_path):
                os.remove(old_path)

    return {
        "status": "indexed",
        "documents": len(documents),
        "chunks": len(chunks)
    }


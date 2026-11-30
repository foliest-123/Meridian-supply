
import json
import os
import uuid

from desk.errors import ConfigError, DataError


def load_vector_libraries():
    try:
        import faiss
        import numpy

    except ImportError:
        raise ConfigError('Install vector dependencies first: pip install -e ".[dev]"')

    return {
        "faiss": faiss,
        "numpy": numpy
    }


def read_manifest(index_folder):
    manifest_path = os.path.join(index_folder, "manifest.json")

    if not os.path.exists(manifest_path):
        return None

    try:
        with open(manifest_path, "r", encoding="utf-8") as manifest_file:
            manifest = json.load(manifest_file)

        return manifest

    except (OSError, ValueError) as error:
        raise DataError("Could not read index manifest: " + str(error))


def index_file_path(index_folder, file_name):
    if not isinstance(file_name, str):
        raise DataError("Invalid file name in index manifest")

    if os.path.basename(file_name) != file_name:
        raise DataError("Invalid file name in index manifest")

    return os.path.join(index_folder, file_name)


def save_index(index_folder, chunks, vectors, fingerprint, settings):
    libraries = load_vector_libraries()

    faiss = libraries["faiss"]
    numpy = libraries["numpy"]

    matrix = numpy.asarray(vectors, dtype="float32")
    faiss.normalize_L2(matrix)

    vector_index = faiss.IndexFlatIP(matrix.shape[1])
    vector_index.add(matrix)

    generation = uuid.uuid4().hex

    index_name = "vectors-" + generation + ".faiss"
    chunks_name = "chunks-" + generation + ".json"

    manifest = {
        "fingerprint": fingerprint,
        "settings": settings,
        "chunk_count": len(chunks),
        "dimensions": matrix.shape[1],
        "index_file": index_name,
        "chunks_file": chunks_name
    }

    try:
        os.makedirs(index_folder, exist_ok=True)

        index_path = os.path.join(index_folder, index_name)
        chunks_path = os.path.join(index_folder, chunks_name)

        faiss.write_index(vector_index, index_path)

        with open(chunks_path, "w", encoding="utf-8") as chunks_file:
            json.dump(chunks, chunks_file, ensure_ascii=False, indent=2)

        temporary_manifest = os.path.join(
            index_folder,
            "manifest-" + generation + ".tmp"
        )

        with open(temporary_manifest, "w", encoding="utf-8") as manifest_file:
            json.dump(manifest, manifest_file, indent=2)

        manifest_path = os.path.join(index_folder, "manifest.json")
        os.replace(temporary_manifest, manifest_path)

    except (OSError, RuntimeError) as error:
        raise DataError("Could not save vector index: " + str(error))

    return manifest


def load_index(index_folder):
    manifest = read_manifest(index_folder)

    if manifest is None:
        raise ConfigError("No policy index found. Run desk ingest first.")

    libraries = load_vector_libraries()
    faiss = libraries["faiss"]

    try:
        index_path = index_file_path(index_folder, manifest["index_file"])
        chunks_path = index_file_path(index_folder, manifest["chunks_file"])

        vector_index = faiss.read_index(index_path)

        with open(chunks_path, "r", encoding="utf-8") as chunks_file:
            chunks = json.load(chunks_file)

    except (OSError, RuntimeError, ValueError, KeyError) as error:
        raise DataError(
            "Could not load policy index. Run desk ingest --force: " + str(error)
        )

    if vector_index.ntotal != len(chunks):
        raise DataError(
            "Policy index and chunk metadata do not match. Run desk ingest --force."
        )

    if len(chunks) != manifest["chunk_count"]:
        raise DataError(
            "Policy index and chunk metadata do not match. Run desk ingest --force."
        )

    return {
        "manifest": manifest,
        "index": vector_index,
        "chunks": chunks
    }


def search_index(stored_index, query_vector, top_count):
    libraries = load_vector_libraries()

    faiss = libraries["faiss"]
    numpy = libraries["numpy"]

    vector_index = stored_index["index"]
    chunks = stored_index["chunks"]

    query_matrix = numpy.asarray([query_vector], dtype="float32")

    if query_matrix.shape[1] != vector_index.d:
        raise ConfigError("Embedding dimensions changed. Run desk ingest --force.")

    faiss.normalize_L2(query_matrix)

    search_count = min(top_count, len(chunks))
    scores, positions = vector_index.search(query_matrix, search_count)

    retrieved_chunks = []

    result_number = 0

    while result_number < len(positions[0]):
        chunk_position = int(positions[0][result_number])

        if chunk_position >= 0:
            chunk = dict(chunks[chunk_position])
            chunk["score"] = float(scores[0][result_number])

            retrieved_chunks.append(chunk)

        result_number = result_number + 1

    return retrieved_chunks

from desk.rag.retrieval.search_pipeline import retrieve_with_details


def retrieve_chunks(question, index_folder, history=None):
    result = retrieve_with_details(question, index_folder, history)
    for chunk in result["chunks"]:
        chunk["retrieval_trace"] = result["trace"]
    return result["chunks"]

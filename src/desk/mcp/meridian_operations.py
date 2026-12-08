import json
import re
import uuid
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from desk.constants import RAG_DEFAULT_POLICY_FOLDER_PARTS, RAG_CITATION_PATTERN, \
                           ALLOWED_FILE_FOR_EXTRACTION
from desk.errors import DataError
from desk.tools.tool_definitions import describe_tools
from desk.rag.ingestion.policy_documents import load_pdf_document
from desk.tools.tool_executor import execute_call


class MeridianOperations:
    def __init__(self, data_root, index_folder, rerank=False):
        self.data_root = Path(data_root).resolve()

        self.policy_folder = self.data_root.joinpath(*RAG_DEFAULT_POLICY_FOLDER_PARTS).resolve()

        self.index_folder = Path(index_folder).resolve()
        self.rerank = rerank
        self.tools = describe_tools()

    def read_chunks(self):
        manifest_path = self.index_folder / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        chunks_path = (self.index_folder / manifest["chunks_file"]).resolve()

        if chunks_path.parent != self.index_folder:
            raise DataError("Invalid policy index chunk path")

        return json.loads(chunks_path.read_text(encoding="utf-8"))

    def policy_uri(self, source, number=None):
        uri = "meridian://policies/" + quote(source, safe="/")

        if number is not None:
            uri = uri + "#" + str(number)

        return uri

    def policy_source(self, uri):
        if "::meridian://" in uri:
            uri = "meridian://" + uri.split(
                "::meridian://",
                1
            )[1]

        parsed = urlparse(uri)

        is_policy_uri = (parsed.scheme == "meridian"and parsed.netloc == "policies")

        if is_policy_uri:
            source = unquote(parsed.path.lstrip("/"))

            if parsed.fragment:
                source = source + "#" + parsed.fragment

            return source

        return uri

    def list_policies(self):
        resources = []

        for path in sorted(self.policy_folder.rglob("*")):
            is_supported_file = (path.is_file()and path.suffix.lower() in ALLOWED_FILE_FOR_EXTRACTION)

            if not is_supported_file:
                continue

            try:
                path.resolve().relative_to(self.policy_folder)
            except ValueError:
                continue

            source = path.relative_to(self.policy_folder).as_posix()

            resources.append({
                "uri": self.policy_uri(source),
                "name": source,
                "description": (
                    "Policy source; PDF resources return "
                    "extracted text and tables"
                ),
                "mimeType": "text/markdown"
            })

        return resources

    def read_policy(self, uri):
        parsed = urlparse(uri)

        is_valid_uri = (
            parsed.scheme == "meridian"
            and parsed.netloc == "policies"
            and not parsed.query
        )

        if not is_valid_uri:
            raise DataError("Unknown policy resource")

        source = unquote(parsed.path.lstrip("/"))
        path = (self.policy_folder / source).resolve()

        try:
            path.relative_to(self.policy_folder)
        except ValueError:
            raise DataError(
                "Policy resource must stay inside the policy directory"
            )

        is_supported_file = (
            path.is_file()
            and path.suffix.lower() in ALLOWED_FILE_FOR_EXTRACTION
        )

        if not is_supported_file:
            raise DataError("Unknown policy document")

        if parsed.fragment:
            chunk_id = source + "#" + parsed.fragment

            for chunk in self.read_chunks():
                is_matching_chunk = chunk["id"] == chunk_id
                is_policy_chunk = chunk.get("kind", "policy") == "policy"

                if is_matching_chunk and is_policy_chunk:
                    return chunk["text"]

            raise DataError("Unknown policy chunk: " + chunk_id)

        if path.suffix.lower() == ".pdf":
            document = load_pdf_document(str(path), source)
            return document["text"]

        return path.read_text(encoding="utf-8-sig")

    def draft_sources(self, arguments):
        body = arguments.get("body", "")
        citations = re.findall(RAG_CITATION_PATTERN, body)

        if not citations:
            return {}

        chunks = {}

        for chunk in self.read_chunks():
            if chunk.get("kind", "policy") == "policy":
                chunks[chunk["id"]] = chunk["text"]

        sources = {}

        for citation in citations:
            source_id = self.policy_source(citation)

            if source_id not in chunks:
                raise DataError(
                    "Draft references an unknown policy chunk: " + citation
                )

            sources[citation] = chunks[source_id]

        return sources

    def execute(self, name, arguments):

        policy_chunks = None

        if name == "draft_email":
            policy_chunks = self.draft_sources(arguments)

        call = {
            "name": name,
            "arguments": json.dumps(arguments)
        }

        record = execute_call(call, 1, uuid.uuid4().hex, str(self.index_folder), [],
                              self.rerank, policy_chunks=policy_chunks, data_root=self.data_root)

        result = record["result"]
        summary = name + " completed"

        if not result["ok"]:
            summary = result["error"]["message"]

        elif name == "get_order":
            order = result["data"]["order"]

            summary = ("Order " + order["id"] + ": recorded status " + order["status"])

        elif name == "draft_email":
            summary = ("Draft saved to " + result["data"]["path"] + "; not sent")

        elif name == "check_stock":
            product = result["data"]["product"]

            summary = ("SKU " + product["sku"] + ": catalog snapshot stock " + 
                       str(product["stock"]))

        envelope = {
            "ok": result["ok"],
            "data": result.get("data"),
            "error": result.get("error"),
            "summary": summary
        }

        resources = []

        if result["ok"] and name == "search_policies":
            for chunk in result["data"]["chunks"]:
                resources.append({
                    "uri": self.policy_uri(
                        chunk["source"],
                        chunk["number"]
                    ),
                    "text": chunk["text"],
                    "mimeType": "text/markdown"
                })

        return envelope, resources
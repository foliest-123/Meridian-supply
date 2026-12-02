
import datetime
import hashlib
import json
import os
import re


from desk.constants import RAG_CHUNK_TOKENS, RAG_EFFECTIVE_DATE_PATTERN, RAG_INDEX_VERSION, \
                            RAG_OVERLAP_TOKENS, RAG_TOKENIZER, ALLOWED_FILE_FOR_EXTRACTION

from desk.errors import ConfigError, DataError
from desk.tokenization import get_tokenizer

from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode
from docling_core.types.doc import TableItem



def load_policy_documents(input_folder):
    documents = []

    try:
        for folder_path, folder_names, file_names in os.walk(input_folder):
            folder_names.sort()

            for file_name in sorted(file_names):
                lower_filename = file_name.lower()
                if not lower_filename.endswith((ALLOWED_FILE_FOR_EXTRACTION)):
                    continue

                file_path = os.path.join(folder_path, file_name)

                source_name = os.path.relpath(file_path, input_folder).replace(os.sep, "/")

                if lower_filename.endswith(".pdf"):
                    document = load_pdf_document(file_path, source_name)
                else:
                    with open(file_path, "r", encoding="utf-8-sig") as source_file:
                        text = source_file.read()
                    document = {"source": source_name, "text": text, "effective_date": None}

                text = document["text"]

                if text.strip() == "":
                    continue

                effective_date = None

                date_match = re.search(RAG_EFFECTIVE_DATE_PATTERN, text)
                if date_match is None and lower_filename.endswith(".pdf"):
                    date_match = re.search(r"(?i)effective date\s*:\s*\**\s*(\d{4}-\d{2}-\d{2})", text)

                if date_match is not None:
                    effective_date = date_match.group(1)
                    datetime.date.fromisoformat(effective_date)

                document["effective_date"] = effective_date

                documents.append(document)

    except (OSError, UnicodeError, ValueError) as error:
        raise DataError("Could not read policy documents: " + str(error))

    if len(documents) == 0:
        raise DataError(
            "No nonempty Markdown or PDF policy documents found in " + input_folder
        )

    return documents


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



def load_pdf_document(file_path, source_name):
    result = {}
    pipeline_options = PdfPipelineOptions()
    pipeline_options.do_table_structure = True
    pipeline_options.table_structure_options.mode = TableFormerMode.ACCURATE
    converter = DocumentConverter(format_options={
        InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
    })
    conversion = converter.convert(file_path)
    if conversion.status != ConversionStatus.SUCCESS:
        raise DataError("PDF conversion did not complete: " + source_name)
    parsed_document = conversion.document
    text_parts = []
    source_blocks = []
    position = 0
    title = source_name

    for entry in parsed_document.iterate_items():
        item = entry[0]
        label = item.label.value

        if isinstance(item, TableItem):
            markdown = item.export_to_markdown(doc=parsed_document)
        else:
            markdown = getattr(item, "text", "")

        if markdown.strip() == "":
            continue

        if label == "title":
            title = markdown.strip()
            markdown = "# " + markdown
        elif label == "section_header":
            level = getattr(item, "level", 2)
            markdown = "#" * max(1, min(level, 6)) + " " + markdown

        pages = set()
        for provenance in item.prov:
            pages.add(provenance.page_no)

        block_text = markdown.strip() + "\n\n"
        text_parts.append(block_text)
        source_blocks.append({
            "start": position,
            "end": position + len(block_text),
            "pages": sorted(pages),
            "kind": label
        })
        position = position + len(block_text)

    if len(text_parts) == 0:
        raise DataError("No readable text or tables found in PDF: " + source_name)

    result = {}

    result["source"] = source_name
    result["text"] = "".join(text_parts)
    result["title"] = title
    result["effective_date"] = None
    result["format"] = "pdf"
    result["parser"] = "docling"
    result["source_blocks"] = source_blocks

    return result   
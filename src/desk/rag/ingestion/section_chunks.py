import re

from desk.constants import RAG_CHUNK_TOKENS
from desk.tokenization import count_text_tokens


def source_title(document):
    if "title" in document:
        return document["title"]
    for line in document["text"].splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return document["source"]


def section_ranges(text):
    sections = []
    headings = []
    position = 0
    section_start = 0
    section_name = "General"
    
    for line in text.splitlines(keepends=True):
        match = re.match(r"^(#{1,6})\s+(.+)", line)
        
        if match is not None:
            if position > section_start:
                sections.append({"start": section_start, "end": position, "section": section_name})
            level = len(match.group(1))
            
            while len(headings) > 0 and headings[-1]["level"] >= level:
                headings.pop()
            headings.append({"level": level, "name": match.group(2).strip()})
            heading_names = []
            
            for heading in headings:
                heading_names.append(heading["name"])
            section_name = " / ".join(heading_names)
            section_start = position
        
        position = position + len(line)
   
    if position > section_start:
        sections.append({"start": section_start, "end": position, "section": section_name})

    return sections


def paragraph_blocks(text, start, end):
    blocks = []
    position = start
    block_start = start
    table_mode = False
    
    for line in text[start:end].splitlines(keepends=True):
        is_table = line.lstrip().startswith("|")
        if is_table != table_mode and position > block_start:
            blocks.append({"start": block_start, "end": position})
            block_start = position
        
        position = position + len(line)
        
        if not is_table and line.strip() == "":
            blocks.append({"start": block_start, "end": position})
            block_start = position
        table_mode = is_table
    
    if position > block_start:
        blocks.append({"start": block_start, "end": position})
    return blocks


def make_context_chunk(document, start, end, section, number, structured):
    body = document["text"][start:end]
    effective_date = document["effective_date"]
    date_text = "not specified"
    if effective_date is not None:
        date_text = effective_date
    title = source_title(document)
    pages = set()
    for block in document.get("source_blocks", []):
        if block["start"] < end and block["end"] > start:
            pages.update(block["pages"])
    page_numbers = sorted(pages)
    text = body
    if structured:
        text = "Document: " + title + "\nSection: " + section + "\nEffective date: " + date_text + "\n\n" + body
    if len(page_numbers) > 0:
        page_labels = []
        for page_number in page_numbers:
            page_labels.append(str(page_number))
        text = "Source: " + document["source"] + "\nPages: " + ", ".join(page_labels) + "\n" + text
    family = document["source"]
    if document["source"] in ["returns.md", "returns-2026-update.md"]:
        family = "returns"
    return {"id": document["source"] + "#" + str(number), "source": document["source"],
            "number": number, "text": text, "body": body, "source_start": start, "source_end": end,
            "title": title, "section": section, "effective_date": effective_date, "family": family,
            "kind": document.get("kind", "policy"), "sku": document.get("sku"),
            "pages": page_numbers, "format": document.get("format", "markdown"),
            "parser": document.get("parser")}


def split_structured_documents(documents):
    """
    Splits documents into smaller chunks while preserving headings and paragraph structure.
    Groups related paragraphs based on the token limit and adds document context to each chunk.
    """
    
    chunks = []

    for document in documents:
        chunk_number = 1
    
        for section in section_ranges(document["text"]):
            
            blocks = paragraph_blocks(document["text"], section["start"], section["end"])

            group_start = section["start"]
            group_end = group_start
        
            for block in blocks:

                candidate_text = document["text"][group_start:block["end"]]
            
                if group_end > group_start and count_text_tokens(candidate_text) > RAG_CHUNK_TOKENS:
                
                    chunks.append(make_context_chunk(document, group_start, group_end,
                                           section["section"], chunk_number, True))

                    chunk_number = chunk_number + 1
                
                    group_start = block["start"]

                group_end = block["end"]
        
            if group_end > group_start:
                chunks.append(
                    make_context_chunk(document, group_start, group_end,
                                       section["section"], chunk_number, True))

                chunk_number = chunk_number + 1
    return chunks

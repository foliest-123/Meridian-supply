import re

from desk.constants import BARE_SKU_PATTERN, LABELED_SKU_PATTERN, NON_PRODUCT_REFERENCE_PREFIXES


def is_product_identifier(identifier):
    for prefix in NON_PRODUCT_REFERENCE_PREFIXES:
        if identifier.upper().startswith(prefix):
            return False

    return any(character.isdigit() for character in identifier)


def remove_metadata_lines(email_text):
    content_lines = []

    for line in email_text.splitlines():
        if not line.startswith("**"):
            content_lines.append(line)

    return "\n".join(content_lines)


def add_unique_sku(explicit_skus, identifier):
    if identifier not in explicit_skus:
        explicit_skus.append(identifier)


def find_explicit_skus(email_text):
    content_text = remove_metadata_lines(email_text)
    explicit_skus = []

    # Find SKUs written with an explicit SKU label.
    for match in re.finditer(LABELED_SKU_PATTERN, content_text):
        identifier = match.group(1).rstrip(".")

        if is_product_identifier(identifier):
            add_unique_sku(explicit_skus, identifier)

    # Find SKUs written without an SKU label.
    for match in re.finditer(BARE_SKU_PATTERN, content_text):
        identifier = match.group(0)
        add_unique_sku(explicit_skus, identifier)

    return explicit_skus


def remove_unsupported_skus(parsed_answer, explicit_skus):
    if not isinstance(parsed_answer, dict):
        return

    line_items = parsed_answer.get("line_items")

    if not isinstance(line_items, list):
        return

    for line_item in line_items:
        if not isinstance(line_item, dict):
            continue

        sku = line_item.get("sku")

        if "sku" in line_item and sku not in explicit_skus:
            line_item["sku"] = None
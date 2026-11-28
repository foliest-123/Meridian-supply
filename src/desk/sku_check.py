import csv
import re

from desk.batch import verify_results
from desk.constants import EXPLICIT_SKU_PATTERN, PRODUCT_WORDS_PATTERN
from desk.errors import DataError


def read_catalog_skus(catalog_path):
    catalog_skus = set()
    try:
        with open(catalog_path, encoding="utf-8-sig", newline="") as catalog_file:
            catalog_reader = csv.DictReader(catalog_file)
            if catalog_reader.fieldnames is None or "sku" not in catalog_reader.fieldnames:
                raise DataError("Catalog needs a sku column: " + catalog_path)
            for row in catalog_reader:
                sku = row["sku"].strip()
                if sku == "":
                    raise DataError("Catalog contains an empty SKU")
                catalog_skus.add(sku)
    except (OSError, UnicodeError, csv.Error) as read_error:
        raise DataError("Could not read catalog: " + str(read_error))
    return catalog_skus


def find_description_only_emails(emails):
    matches = []
    for email in emails:
        content_lines = []
        for line in email["text"].splitlines():
            if not line.startswith("**"):
                content_lines.append(line)
        content_text = "\n".join(content_lines)
        if re.search(PRODUCT_WORDS_PATTERN, content_text) is not None:
            if re.search(EXPLICIT_SKU_PATTERN, content_text) is None:
                matches.append(email["email_id"])
    return matches


def check_skus(results, catalog_skus, emails):
    verify_results(results)
    unknown_skus = []
    description_only_ids = find_description_only_emails(emails)
    description_only_set = set(description_only_ids)
    description_unknown_count = 0
    for result in results:
        if result["status"] == "needs_review":
            continue
        for line_item in result["data"]["line_items"]:
            sku = line_item["sku"]
            if sku is not None and sku not in catalog_skus:
                unknown_skus.append({"email_id": result["email_id"], "sku": sku})
                if result["email_id"] in description_only_set:
                    description_unknown_count = description_unknown_count + 1
    return {
        "unknown_sku_count": len(unknown_skus), "unknown_skus": unknown_skus,
        "description_only_email_ids": description_only_ids,
        "description_only_unknown_sku_count": description_unknown_count,
    }

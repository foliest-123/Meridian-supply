
import csv
import re

from desk.structured.batch import verify_results
from desk.constants import PRODUCT_WORDS_PATTERN
from desk.structured.sku_evidence import find_explicit_skus
from desk.errors import DataError


def read_catalog_skus(catalog_path):
    catalog_skus = set()

    try:
        with open(catalog_path, encoding="utf-8-sig", newline="") as catalog_file:
            catalog_reader = csv.DictReader(catalog_file)

            if catalog_reader.fieldnames is None or "sku" not in catalog_reader.fieldnames:
                raise DataError("Catalog needs a sku column: " + catalog_path)

            for catalog_row in catalog_reader:
                sku = catalog_row["sku"].strip()

                if not sku:
                    raise DataError("Catalog contains an empty SKU")

                catalog_skus.add(sku)

    except (OSError, UnicodeError, csv.Error) as error:
        raise DataError("Could not read catalog: " + str(error))

    return catalog_skus


def remove_metadata_lines(email_text):
    content_lines = []

    for line in email_text.splitlines():
        if not line.startswith("**"):
            content_lines.append(line)

    return "\n".join(content_lines)


def has_product_description_without_sku(email_text):
    content_text = remove_metadata_lines(email_text)

    has_product_words = re.search(PRODUCT_WORDS_PATTERN, content_text) is not None

    has_explicit_sku = len(find_explicit_skus(email_text)) > 0

    return has_product_words and not has_explicit_sku


def find_description_only_emails(emails):
    description_only_email_ids = []

    for email in emails:
        email_text = email["text"]

        if has_product_description_without_sku(email_text):
            description_only_email_ids.append(email["email_id"])

    return description_only_email_ids


def find_unknown_skus(results, catalog_skus, description_only_email_ids):
    unknown_skus = []
    description_only_unknown_count = 0

    description_only_email_ids = set(description_only_email_ids)

    for result in results:

        if result["status"] == "needs_review":
            continue

        email_id = result["email_id"]

        for line_item in result["data"]["line_items"]:
            sku = line_item["sku"]

            if sku is None or sku in catalog_skus:
                continue

            unknown_skus.append({
                "email_id": email_id,
                "sku": sku
            })

            if email_id in description_only_email_ids:
                description_only_unknown_count = description_only_unknown_count + 1

    return {"unknown_skus": unknown_skus, "description_only_unknown_count": description_only_unknown_count}


def check_skus(results, catalog_skus, emails):
    sku_results = {}
    verify_results(results)

    description_only_email_ids = find_description_only_emails(emails)

    unknown_sku_details = find_unknown_skus(results, catalog_skus, description_only_email_ids)
    unknown_skus = unknown_sku_details["unknown_skus"]
    description_only_unknown_count = unknown_sku_details["description_only_unknown_count"]

    sku_results["unknown_sku_count"] = len(unknown_skus)
    sku_results["unknown_skus"] = unknown_skus
    sku_results["description_only_email_ids"] = description_only_email_ids
    sku_results["description_only_unknown_sku_count"] = description_only_unknown_count
    
    return sku_results


import csv

from desk.errors import DataError


def load_catalog_documents(catalog_path):
    documents = []
    seen_skus = set()
    try:
        with open(catalog_path, encoding="utf-8-sig", newline="") as catalog_file:
            
            reader = csv.DictReader(catalog_file)
            required_fields = ["sku", "name", "category", "unit_price", "stock", "specs"]
            
            if reader.fieldnames is None:
                raise DataError("Catalog has no header")
            
            for field_name in required_fields:
                if field_name not in reader.fieldnames:
                    raise DataError("Missing catalog column: " + field_name)
            
            for row in reader:
                sku = row["sku"].strip()
                if sku == "" or sku in seen_skus:
                    raise DataError("Catalog SKUs must be nonempty and unique")
                seen_skus.add(sku)
                
                text_parts = []
                for field_name in required_fields:
                    text_parts.append(field_name + ": " + row[field_name].strip())
                documents.append({"source": "catalog.csv:" + sku, "text": "\n".join(text_parts),
                                  "title": row["name"], "effective_date": None, "kind": "catalog", "sku": sku})
    
    except (OSError, UnicodeError, csv.Error) as read_error:
        raise DataError("Could not read catalog: " + str(read_error))
    if len(documents) == 0:
        raise DataError("Catalog contains no products")
    return documents

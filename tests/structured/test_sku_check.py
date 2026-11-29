from desk.structured.sku_check import check_skus, read_catalog_skus


def test_sku_checks_preserve_leading_zero_and_source_evidence(tmp_path, good_order):
    catalog = tmp_path / "catalog.csv"
    catalog.write_text("sku,name\n0207,Valve\n")
    skus = read_catalog_skus(str(catalog))
    assert skus == {"0207"}
    good_order["line_items"][0]["sku"] = "9999"
    rows = [{"email_id": "words", "status": "valid", "data": good_order}]
    emails = [
        {"email_id": "words", "text": "**Received:** 2026-10-01\nNeed a dozen brass valves"},
        {"email_id": "explicit", "text": "Need 12 valves, SKU 0207"},
    ]
    report = check_skus(rows, skus, emails)
    assert report["unknown_sku_count"] == 1
    assert report["unknown_skus"] == [{"email_id": "words", "sku": "9999"}]
    assert report["description_only_email_ids"] == ["words"]
    assert report["description_only_unknown_sku_count"] == 1

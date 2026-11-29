import pytest

from desk.errors import DataError
from desk.structured.labeling import create_label_template, load_labels


def test_blank_labels_rejected_with_line(tmp_path):
    input_folder = tmp_path / "emails"
    input_folder.mkdir()
    for email_number in range(30):
        (input_folder / (str(email_number) + ".md")).write_text("Fixture email")
    labels_path = str(tmp_path / "labels.jsonl")
    ids_path = str(tmp_path / "ids.json")
    first_ids = create_label_template(str(input_folder), labels_path, ids_path)
    second_ids = create_label_template(str(input_folder), str(tmp_path / "second.jsonl"), str(tmp_path / "second_ids.json"))
    assert first_ids == second_ids
    assert len(first_ids) == 15
    with pytest.raises(DataError, match="line 1"):
        load_labels(labels_path)
    with pytest.raises(DataError, match="already exist"):
        create_label_template(str(input_folder), labels_path, ids_path)

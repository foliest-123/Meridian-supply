
import json
import os
import random

from pydantic import ValidationError

from desk.structured.batch import load_emails, read_jsonl, write_json_line
from desk.constants import LABEL_RANDOM_SEED, LABEL_SAMPLE_SIZE
from desk.errors import DataError
from desk.structured.schema import OrderRequest


def blank_label_data():
    return {
        "customer": {
            "name": None,
            "email": None,
            "company": None
        },
        "intent": None,
        "secondary_intents": [],
        "line_items": [],
        "requested_date": None,
        "urgency": None,
        "confidence": None
    }


def validate_label_output_paths(labels_path, ids_path):
    if os.path.abspath(labels_path) == os.path.abspath(ids_path):
        raise DataError("Labels and ID manifest need different paths")

    if os.path.exists(labels_path) or os.path.exists(ids_path):
        raise DataError(
            "Label files already exist; choose new paths to avoid replacing hand labels"
        )


def create_output_directories(output_paths):
    for output_path in output_paths:
        folder_path = os.path.dirname(os.path.abspath(output_path))
        os.makedirs(folder_path, exist_ok=True)


def select_sample_email_ids(emails):
    all_email_ids = []

    for email in emails:
        all_email_ids.append(email["email_id"])

    # Use a fixed seed to get the same sample when running again.
    random_generator = random.Random(LABEL_RANDOM_SEED)

    selected_email_ids = random_generator.sample(all_email_ids, LABEL_SAMPLE_SIZE)

    return sorted(selected_email_ids)


def create_label_template(input_folder, labels_path, ids_path):
    print("input_folder", input_folder)
    print("labels_path", labels_path)
    print("ids_path", ids_path)
    emails = load_emails(input_folder)

    if len(emails) < LABEL_SAMPLE_SIZE:
        raise DataError(
            "At least " + str(LABEL_SAMPLE_SIZE) + " emails are required"
        )

    validate_label_output_paths(labels_path, ids_path)

    selected_email_ids = select_sample_email_ids(emails)

    try:
        create_output_directories([labels_path, ids_path])

        with open(ids_path, "x", encoding="utf-8") as ids_file:
            id_manifest = {
                "seed": LABEL_RANDOM_SEED,
                "email_ids": selected_email_ids
            }

            json.dump(id_manifest, ids_file, indent=2)

        with open(labels_path, "x", encoding="utf-8") as labels_file:
            for email_id in selected_email_ids:
                label_data = {
                    "email_id": email_id,
                    "data": blank_label_data()
                }

                write_json_line(labels_file, label_data)

    except OSError as error:
        raise DataError("Could not write labeling files: " + str(error))

    return selected_email_ids


def validate_label_data(label, labels_path):
    try:
        validated_data = OrderRequest.model_validate(label.get("data"))

    except ValidationError as error:
        line_number = label["_line_number"]

        raise DataError(
            labels_path + " line " + str(line_number) + ": " + str(error)
        )

    return validated_data.model_dump()


def load_labels(labels_path):
    labels = read_jsonl(labels_path)

    if not labels:
        raise DataError("No labels in " + labels_path)

    for label in labels:
        label["data"] = validate_label_data(label, labels_path)

    return labels

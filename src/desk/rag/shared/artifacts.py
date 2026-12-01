
import hashlib
import json
import os
import tempfile

from desk.errors import DataError


def content_hash(value):
    json_text = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)

    text_bytes = json_text.encode("utf-8")
    return hashlib.sha256(text_bytes).hexdigest()


def read_json(file_path):
    try:
        with open(file_path, encoding="utf-8") as input_file:
            data = json.load(input_file)

        return data

    except (OSError, ValueError) as error:
        raise DataError(
            "Could not read " + file_path + ": " + str(error)
        )


def write_json(file_path, value):
    folder = os.path.dirname(os.path.abspath(file_path))
    temporary_path = None

    try:
        os.makedirs(folder, exist_ok=True)

        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False
                                        ) as output_file:
            temporary_path = output_file.name

            json.dump(value, output_file, ensure_ascii=False, indent=2, allow_nan=False)

        os.replace(temporary_path, file_path)

    except OSError as error:
        raise DataError("Could not write " + file_path + ": " + str(error))

    finally:
        if temporary_path is not None and os.path.exists(temporary_path):
            os.remove(temporary_path)


def default_profile(rerank=False):
    return {
        "structure": True,
        "hybrid": True,
        "rerank": rerank,
        "rewrite": True,
        "metadata": True
    }


def baseline_profile():
    profile = {
        "structure": False,
        "hybrid": False,
        "rerank": False,
        "rewrite": False,
        "metadata": False
    }

    return profile


def measurement_code_hash():
    rag_folder = os.path.dirname(os.path.dirname(__file__))
    sources = {}
    for folder_entry in os.walk(rag_folder):
        folder_path = folder_entry[0]
        folder_names = folder_entry[1]
        file_names = folder_entry[2]
        folder_names.sort()
        for file_name in sorted(file_names):
            if file_name.endswith(".py"):
                file_path = os.path.join(folder_path, file_name)
                relative_path = os.path.relpath(file_path, rag_folder).replace(os.sep, "/")
                with open(file_path, encoding="utf-8") as source_file:
                    sources[relative_path] = source_file.read()
    desk_folder = os.path.dirname(rag_folder)
    for file_name in ["client.py", "constants.py"]:
        with open(os.path.join(desk_folder, file_name), encoding="utf-8") as source_file:
            sources[file_name] = source_file.read()
    return content_hash(sources)

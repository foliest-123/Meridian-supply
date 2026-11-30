
import json
import os
import re
import tempfile

from desk.constants import CHAT_SESSION_FOLDER, CHAT_SESSION_NAME_PATTERN, CHAT_SESSION_VERSION
from desk.errors import DataError


def session_path(session_name):
    if not re.fullmatch(CHAT_SESSION_NAME_PATTERN, session_name):
        raise DataError(
            "Use a session name with letters, numbers, hyphens or underscores, up to 64 characters."
        )

    file_path = os.path.join(CHAT_SESSION_FOLDER, session_name + ".json")

    return file_path


def save_session(session_name, conversation):
    output_path = session_path(session_name)

    session = {
        "version": CHAT_SESSION_VERSION,
        "messages": conversation.get_messages(),
        "input_tokens": conversation.input_tokens,
        "output_tokens": conversation.output_tokens,
    }

    temporary_path = None

    try:
        os.makedirs(CHAT_SESSION_FOLDER, exist_ok=True)

        with tempfile.NamedTemporaryFile( mode="w", encoding="utf-8",
                                         dir=CHAT_SESSION_FOLDER, delete=False) as session_file:
            temporary_path = session_file.name
            json.dump(session, session_file, ensure_ascii=False, indent=2)

        os.replace(temporary_path, output_path)

    except OSError as error:
        raise DataError("Could not save session: " + str(error))

    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)

    return output_path


def validate_session(session):
    if not isinstance(session, dict):
        raise DataError("Unsupported session file format")

    if session.get("version") != CHAT_SESSION_VERSION:
        raise DataError("Unsupported session file format")

    messages = session.get("messages")

    if not isinstance(messages, list):
        raise DataError("A saved session must contain complete user/assistant turns")

    if len(messages) % 2 != 0:
        raise DataError("A saved session must contain complete user/assistant turns")

    expected_role = "user"

    for message in messages:
        if not isinstance(message, dict):
            raise DataError("Session messages must alternate between user and assistant")

        if message.get("role") != expected_role:
            raise DataError("Session messages must alternate between user and assistant")

        content = message.get("content")

        if not isinstance(content, str) or not content.strip():
            raise DataError("Session messages must contain nonempty text")

        if expected_role == "user":
            expected_role = "assistant"
        else:
            expected_role = "user"

    token_fields = ["input_tokens", "output_tokens"]

    for field_name in token_fields:
        token_count = session.get(field_name)

        if isinstance(token_count, bool):
            raise DataError("Session token totals must be nonnegative integers")

        if not isinstance(token_count, int) or token_count < 0:
            raise DataError("Session token totals must be nonnegative integers")

    return session


def load_session(session_name):
    input_path = session_path(session_name)

    try:
        with open(input_path, encoding="utf-8") as session_file:
            session = json.load(session_file)

    except (OSError, UnicodeError, ValueError) as error:
        raise DataError("Could not load session: " + str(error))

    return validate_session(session)

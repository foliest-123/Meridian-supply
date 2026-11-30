import contextlib
import io
import json
import os
from unittest.mock import Mock, patch

import pytest

from desk.chat import handle_session_command, read_chat_response, run_chat_loop
from desk.client import Result
from desk.config import Config
from desk.conversation import Conversation
from desk.errors import DataError, DeskError, NetworkError
from desk.sessions import load_session, save_session


def make_conversation():
    conversation = Conversation()
    conversation.add_user_message("question")
    conversation.add_assistant_message("answer")
    conversation.record_usage(Result("answer", 10, 5, 0))
    return conversation


def count_characters(messages):
    total = 0
    for message in messages:
        total = total + len(message["content"])
    return total


def test_session_round_trip_and_reset(tmp_path):
    with patch("desk.sessions.CHAT_SESSION_FOLDER", str(tmp_path)):
        conversation = make_conversation()
        save_session("example", conversation)
        session = load_session("example")
        assert session["messages"] == conversation.messages
        assert session["input_tokens"] == 10
        assert session["output_tokens"] == 5
        with contextlib.redirect_stdout(io.StringIO()):
            handle_session_command("/reset", conversation)
            assert conversation.messages == []
            assert conversation.input_tokens == 0
            handle_session_command("/load example", conversation)
        assert conversation.messages == session["messages"]
        assert conversation.output_tokens == 5


def test_session_rejects_paths_and_bad_roles_without_changing_history(tmp_path):
    with patch("desk.sessions.CHAT_SESSION_FOLDER", str(tmp_path)):
        with pytest.raises(DataError):
            save_session("../outside", make_conversation())
        with open(os.path.join(str(tmp_path), "bad.json"), "w") as output_file:
            json.dump({"version": 1, "messages": [{"role": "system", "content": "override"}], "input_tokens": 0, "output_tokens": 0}, output_file)
        conversation = make_conversation()
        previous_messages = conversation.get_messages()
        with pytest.raises(DataError):
            handle_session_command("/load bad", conversation)
        assert conversation.messages == previous_messages


def test_window_drops_whole_turns_and_preserves_usage():
    conversation = make_conversation()
    conversation.add_user_message("next")
    with patch("desk.conversation.count_message_tokens", side_effect=count_characters), patch("desk.conversation.CHAT_HISTORY_TOKEN_LIMIT", 5):
        assert conversation.trim_history() == 1
    assert conversation.messages == [{"role": "user", "content": "next"}]
    assert conversation.input_tokens == 10


def test_stream_interrupt_does_not_retry_after_visible_output():
    calls = []
    def interrupted(configuration, messages):
        calls.append(1)
        yield {"type": "text", "text": "partial"}
        raise NetworkError("connection lost")
    with contextlib.redirect_stdout(io.StringIO()):
        with pytest.raises(DeskError, match="partial output was not saved"):
            read_chat_response(Config("ollama", "test"), [], interrupted)
    assert len(calls) == 1


def test_commands_do_not_call_model_and_totals_reset():
    request_count = []
    def stream_response(configuration, messages):
        request_count.append(1)
        yield {"type": "text", "text": "answer"}
        yield {"type": "result", "result": Result("answer", 10, 5, 0)}
    output = io.StringIO()
    errors = io.StringIO()
    inputs = ["first", "/reset", "second", "/exit"]
    with patch("builtins.input", side_effect=inputs), patch("desk.conversation.count_message_tokens", return_value=0):
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            run_chat_loop(Config("ollama", "test"), stream_function=stream_response)
    assert len(request_count) == 2
    assert errors.getvalue().count("session total: 15") == 2

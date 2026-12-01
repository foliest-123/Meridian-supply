import json
from unittest.mock import MagicMock, Mock, patch

import pytest

from desk.client import Result, stream_structured
from desk.config import Config
from desk.errors import NetworkError
from desk.rag.generation.grounded_answers import build_answer_schema, stream_answer_from_documents


def test_ollama_stream_deltas_usage_and_cleanup():
    response = Mock()
    response.status_code = 200
    response.iter_lines.return_value = iter([
        json.dumps({"message": {"content": "hello"}, "done": False}),
        json.dumps({"message": {"content": " world"}, "done": True, "prompt_eval_count": 4, "eval_count": 2}),
    ])
    with patch("desk.client.requests.post", return_value=response) as post:
        events = list(stream_structured(Config("ollama", "test"), [], "test", {"type": "object"}))
    assert post.call_args.kwargs["stream"] is True
    assert events[0] == {"type": "text", "text": "hello"}
    assert events[-1]["result"].answer_text == "hello world"
    assert events[-1]["result"].input_tokens == 4
    response.close.assert_called_once()


def test_azure_sse_completion_and_usage():
    response = Mock()
    response.status_code = 200
    response.iter_lines.return_value = iter([
        'data: {"type":"response.output_text.delta","delta":"hello"}', "",
        'data: {"type":"response.completed","response":{"usage":{"input_tokens":8,"output_tokens":2}}}', "",
    ])
    with patch("desk.client.requests.post", return_value=response):
        events = list(stream_structured(Config("azure", "test", api_key="key", base_url="https://example.test"), [], "test", {}))
    assert events[-1]["result"].output_tokens == 2
    assert events[-1]["result"].answer_text == "hello"


def test_premature_stream_end_is_not_a_success():
    response = Mock()
    response.status_code = 200
    response.iter_lines.return_value = iter(['{"message":{"content":"partial"}}'])
    with patch("desk.client.requests.post", return_value=response):
        with pytest.raises(NetworkError):
            list(stream_structured(Config("ollama", "test"), [], "test", {}))
    response.close.assert_called_once()


def test_rag_streams_text_only_after_evidence_and_before_completion():
    chunks = [{"id": "policy.md#1", "text": "The window is 30 days."}]
    raw_parts = [
        '{"answerable":true,"claims":[{"citation":"policy.md#1",',
        '"quote":"30 days","text":"The window',
        ' is 30 days."}]}',
    ]
    consumed = []
    def raw_stream(configuration, messages, schema_name, schema):
        assert schema["properties"]["claims"]["items"]["required"] == ["citation", "quote", "text"]
        for part in raw_parts:
            consumed.append("text")
            yield {"type": "text", "text": part}
        consumed.append("result")
        yield {"type": "result", "result": Result("".join(raw_parts), 10, 5, 0)}
    with patch("desk.rag.generation.grounded_answers.stream_structured", side_effect=raw_stream), patch("desk.rag.generation.grounded_answers.count_message_tokens", return_value=0), patch("desk.rag.generation.grounded_answers.count_text_tokens", return_value=0):
        events = stream_answer_from_documents(Config("ollama", "test"), "window?", chunks)
        first = next(events)
        assert first["type"] == "text"
        assert first["text"] == "The window"
        assert "result" not in consumed
        remaining = list(events)
    assert remaining[-1]["result"].answer_text == "The window is 30 days. [policy.md#1]"


def test_bedrock_stream_message_events_and_cleanup():
    packets = []
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 4}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hello"}},
        {"type": "message_delta", "usage": {"output_tokens": 2}, "delta": {"stop_reason": "end_turn"}},
        {"type": "message_stop"},
    ]
    for event in events:
        packets.append({"chunk": {"bytes": json.dumps(event).encode("utf-8")}})
    stream_body = MagicMock()
    stream_body.__iter__.return_value = iter(packets)
    with patch("desk.client.boto3.client") as create_client:
        create_client.return_value.invoke_model_with_response_stream.return_value = {"body": stream_body}
        response_events = list(stream_structured(Config("bedrock", "test"), [], "test", {}))
    result = response_events[-1]["result"]
    assert result.answer_text == "hello"
    assert result.input_tokens == 4
    assert result.output_tokens == 2
    stream_body.close.assert_called_once()

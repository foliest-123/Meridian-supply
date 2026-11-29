import json
from unittest.mock import Mock, patch

import pytest

from desk.client import ask_structured
from desk.config import Config
from desk.structured.schema import make_provider_schema


def check_schema_node(node):
    if isinstance(node, dict):
        assert "default" not in node
        assert "minimum" not in node
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
        for value in node.values():
            check_schema_node(value)
    if isinstance(node, list):
        for value in node:
            check_schema_node(value)


def test_provider_schema():
    schema = make_provider_schema()
    check_schema_node(schema)
    assert "anyOf" in schema["properties"]["requested_date"]


@pytest.mark.parametrize("provider", ["azure", "ollama", "bedrock"])
def test_structured_payload_and_existing_transport(provider):
    configuration = Config(provider, "model", api_key="test", base_url="https://example.test", temperature=0.4)
    messages = [{"role": "system", "content": "extract"}, {"role": "user", "content": "email"}]
    schema = make_provider_schema()
    if provider == "bedrock":
        response_body = Mock()
        response_body.read.return_value = b'{"content":[{"type":"text","text":"{}"}],"usage":{"input_tokens":2,"output_tokens":3}}'
        with patch("desk.client.boto3.client") as create_client:
            create_client.return_value.invoke_model.return_value = {"body": response_body}
            result = ask_structured(configuration, messages, "order_request", schema)
        body = json.loads(create_client.return_value.invoke_model.call_args.kwargs["body"])
        assert body["output_config"]["format"]["schema"] == schema
        assert body["system"] == "extract"
        assert result.input_tokens == 2
    else:
        with patch("desk.client.requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {}
            ask_structured(configuration, messages, "order_request", schema)
        body = post.call_args.kwargs["json"]
        if provider == "azure":
            assert body["text"]["format"]["strict"] is True
            assert body["instructions"] == "extract"
            assert body["input"] == messages[1:]
        else:
            assert body["format"] == schema
            assert body["messages"] == messages
            assert "temperature" not in body["options"]
    assert "temperature" not in body


def test_invalid_http_configuration_is_an_expected_error():
    import requests
    from desk.errors import DeskError
    configuration = Config("ollama", "model", base_url="bad-url")
    with patch("desk.client.requests.post", side_effect=requests.exceptions.InvalidURL("invalid URL")):
        with pytest.raises(DeskError, match="could not be sent"):
            ask_structured(configuration, [], "order_request", make_provider_schema())

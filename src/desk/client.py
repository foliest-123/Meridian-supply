import json
import time

import boto3
import requests
from botocore.config import Config as BotocoreConfig
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    ConnectionClosedError,
    EndpointConnectionError,
    NoCredentialsError,
    ReadTimeoutError,
)

from desk.constants import (
    AZURE_RESPONSES_PATH,
    BEDROCK_ANTHROPIC_VERSION,
    MAXIMUM_OUTPUT_TOKENS,
    OLLAMA_CHAT_PATH,
    OLLAMA_DEFAULT_BASE_URL,
    PROVIDER_AZURE,
    PROVIDER_BEDROCK,
    REQUEST_TIMEOUT_SECONDS,
    SYSTEM_PROMPT,
    STRUCTURED_MAXIMUM_OUTPUT_TOKENS,
)
from desk.errors import ApiError, ConfigError, DeskError, NetworkError


class Result(object):
    def __init__(self, answer_text, input_tokens, output_tokens, latency_seconds):
        self.answer_text = answer_text
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.latency_seconds = latency_seconds


class PreparedRequest(object):
    def __init__(self, url, headers, body):
        self.url = url
        self.headers = headers
        self.body = body


def build_url(config, default_base_url, path):
    base_url = default_base_url
    if config.base_url is not None:
        base_url = config.base_url
    base_url = base_url.rstrip("/")
    return base_url + path


def parse_retry_after_text(header_text):
    if header_text is None:
        return None
    try:
        return float(header_text)
    except ValueError:
        return None


def read_retry_after_seconds(response):
    header_text = response.headers.get("retry-after")
    return parse_retry_after_text(header_text)


def read_error_message(response):
    try:
        response_data = response.json()
        error_details = response_data.get("error")
        if isinstance(error_details, str) and error_details != "":
            return error_details
        if isinstance(error_details, dict):
            error_message = error_details.get("message")
            if error_message:
                return error_message
    except ValueError:
        pass
    return "The server returned status " + str(response.status_code)


def build_ollama_request(config, messages):
    request_url = build_url(config, OLLAMA_DEFAULT_BASE_URL, OLLAMA_CHAT_PATH)
    request_headers = {"content-type": "application/json"}
    all_messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    for message in messages:
        all_messages.append(message)

    request_body = {
        "model": config.model_name,
        "stream": False,
        "options": {"num_predict": MAXIMUM_OUTPUT_TOKENS},
        "messages": all_messages,
    }

    if config.temperature is not None:
        request_body["options"]["temperature"] = config.temperature
    return PreparedRequest(request_url, request_headers, request_body)


def read_ollama_response(response_data, latency_seconds):
    message_data = response_data.get("message", {})
    return Result(
        answer_text=message_data.get("content", ""),
        input_tokens=response_data.get("prompt_eval_count", 0),
        output_tokens=response_data.get("eval_count", 0),
        latency_seconds=latency_seconds,
    )


def build_azure_request(config, messages):
    request_url = build_url(config, "", AZURE_RESPONSES_PATH)
    request_headers = {
        "content-type": "application/json",
        "authorization": "Bearer " + config.api_key,
    }
    request_body = {
        "model": config.model_name,
        "instructions": SYSTEM_PROMPT,
        "input": messages,
        "max_output_tokens": MAXIMUM_OUTPUT_TOKENS,
    }
    if config.temperature is not None:
        request_body["temperature"] = config.temperature
    return PreparedRequest(request_url, request_headers, request_body)


def read_azure_response(response_data, latency_seconds):
    # The output list can start with a reasoning item, so every item is checked.
    answer_text = ""
    for output_item in response_data.get("output", []):
        if output_item.get("type") == "message":
            for content_block in output_item.get("content", []):
                if content_block.get("type") == "output_text":
                    answer_text = answer_text + content_block.get("text", "")

    usage_data = response_data.get("usage", {})
    return Result(
        answer_text=answer_text,
        input_tokens=usage_data.get("input_tokens", 0),
        output_tokens=usage_data.get("output_tokens", 0),
        latency_seconds=latency_seconds,
    )


def build_bedrock_request_body(config, messages):
    request_body = {
        "anthropic_version": BEDROCK_ANTHROPIC_VERSION,
        "max_tokens": MAXIMUM_OUTPUT_TOKENS,
        "system": SYSTEM_PROMPT,
        "messages": messages,
    }
    if config.temperature is not None:
        request_body["temperature"] = config.temperature
    return request_body


def read_bedrock_response(response_data, latency_seconds):
    answer_text = ""
    for content_block in response_data.get("content", []):
        if content_block.get("type") == "text":
            answer_text = answer_text + content_block.get("text", "")

    usage_data = response_data.get("usage", {})
    return Result(
        answer_text=answer_text,
        input_tokens=usage_data.get("input_tokens", 0),
        output_tokens=usage_data.get("output_tokens", 0),
        latency_seconds=latency_seconds,
    )


def convert_bedrock_client_error(client_error):
    error_details = client_error.response.get("Error", {})
    response_metadata = client_error.response.get("ResponseMetadata", {})
    header_values = response_metadata.get("HTTPHeaders", {})

    error_code = error_details.get("Code", "Error")
    error_message = error_details.get("Message", "")
    return ApiError(
        error_code + ": " + error_message,
        status_code=response_metadata.get("HTTPStatusCode"),
        retry_after_seconds=parse_retry_after_text(header_values.get("retry-after")),
    )


def ask_bedrock(config, messages):
    request_body = build_bedrock_request_body(config, messages)
    return send_bedrock_request(config, request_body)


def send_bedrock_request(config, request_body):
    # Desk does its own retrying, so boto3's built-in retries are turned off.
    client_settings = BotocoreConfig(
        region_name=config.aws_region,
        connect_timeout=REQUEST_TIMEOUT_SECONDS,
        read_timeout=REQUEST_TIMEOUT_SECONDS,
        retries={"total_max_attempts": 1},
    )

    start_time = time.perf_counter()
    try:
        bedrock_client = boto3.client("bedrock-runtime", config=client_settings)
        response = bedrock_client.invoke_model(
            modelId=config.model_name,
            contentType="application/json",
            accept="application/json",
            body=json.dumps(request_body),
        )
        response_text = response["body"].read()
    except NoCredentialsError:
        raise ConfigError(
            "AWS credentials not found. Set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, "
            "or configure an AWS profile."
        )
    except ClientError as client_error:
        raise convert_bedrock_client_error(client_error)
    except (ConnectTimeoutError, ReadTimeoutError):
        raise NetworkError(
            "The request timed out after " + str(REQUEST_TIMEOUT_SECONDS) + " seconds."
        )
    except (EndpointConnectionError, ConnectionClosedError):
        raise NetworkError("Could not connect to AWS Bedrock. Check your network and region.")
    except BotoCoreError as request_error:
        raise DeskError("The Bedrock request could not be sent: " + str(request_error))
    end_time = time.perf_counter()
    latency_seconds = end_time - start_time

    try:
        response_data = json.loads(response_text)
    except ValueError:
        raise DeskError("The server returned a response that could not be read.")

    return read_bedrock_response(response_data, latency_seconds)


def build_request(config, messages):
    if config.provider == PROVIDER_AZURE:
        return build_azure_request(config, messages)

    return build_ollama_request(config, messages)


def read_response(config, response_data, latency_seconds):
    if config.provider == PROVIDER_AZURE:
        return read_azure_response(response_data, latency_seconds)
    return read_ollama_response(response_data, latency_seconds)


def send_request(config, prepared_request):
    try:
        response = requests.post(
            prepared_request.url,
            headers=prepared_request.headers,
            json=prepared_request.body,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    except requests.exceptions.Timeout:
        raise NetworkError(
            "The request timed out after " + str(REQUEST_TIMEOUT_SECONDS) + " seconds."
        )
    except requests.exceptions.ConnectionError:
        raise NetworkError(
            "Could not connect to the " + config.provider
            + " server. Check your network and the server address."
        )
    except requests.exceptions.RequestException as request_error:
        raise DeskError("The request could not be sent: " + str(request_error))
    return response


def ask_model(config, question_text):
    messages = [{"role": "user", "content": question_text}]
    return ask_with_history(config, messages)


def ask_with_history(config, messages):
    if config.provider == PROVIDER_BEDROCK:
        return ask_bedrock(config, messages)

    prepared_request = build_request(config, messages)

    return send_http_request(config, prepared_request)


def send_http_request(config, prepared_request):
    start_time = time.perf_counter()
    response = send_request(config, prepared_request)
    end_time = time.perf_counter()
    latency_seconds = end_time - start_time

    if response.status_code != 200:
        raise ApiError(read_error_message(response), status_code=response.status_code,
                       retry_after_seconds=read_retry_after_seconds(response))
    try:
        response_data = response.json()
    except ValueError:
        raise DeskError("The server returned a response that could not be read.")

    if not isinstance(response_data, dict):
        raise DeskError("The server returned a JSON response that was not an object.")
    return read_response(config, response_data, latency_seconds)


def split_structured_messages(messages):
    system_parts = []
    conversation_messages = []
    for message in messages:
        if message["role"] == "system":
            system_parts.append(message["content"])
        else:
            conversation_messages.append(message)
    return {"system": "\n".join(system_parts), "messages": conversation_messages}


def ask_structured(config, messages, schema_name, json_schema):
    message_parts = split_structured_messages(messages)
    if config.provider == PROVIDER_BEDROCK:
        request_body = build_bedrock_request_body(config, message_parts["messages"])
        request_body.pop("temperature", None)
        request_body["system"] = message_parts["system"]
        request_body["max_tokens"] = STRUCTURED_MAXIMUM_OUTPUT_TOKENS
        request_body["output_config"] = {"format": {"type": "json_schema", "schema": json_schema}}
        return send_bedrock_request(config, request_body)
    prepared_request = build_request(config, message_parts["messages"])
    prepared_request.body.pop("temperature", None)
    if config.provider == PROVIDER_AZURE:
        prepared_request.body["instructions"] = message_parts["system"]
        prepared_request.body["max_output_tokens"] = STRUCTURED_MAXIMUM_OUTPUT_TOKENS
        prepared_request.body["text"] = {"format": {
            "type": "json_schema", "name": schema_name, "strict": True, "schema": json_schema,
        }}
    else:
        prepared_request.body["messages"] = messages
        prepared_request.body["format"] = json_schema
        prepared_request.body["options"].pop("temperature", None)
        prepared_request.body["options"]["num_predict"] = MAXIMUM_OUTPUT_TOKENS
    return send_http_request(config, prepared_request)

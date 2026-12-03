import json
import time

from desk.tools.agent_budget import active_agent_budget

import boto3
import requests
from botocore.config import Config as BotocoreConfig
from botocore.exceptions import BotoCoreError, ClientError, ConnectTimeoutError, \
                                ConnectionClosedError, EndpointConnectionError, \
                                NoCredentialsError, ReadTimeoutError

from desk.config import Config
from desk.constants import *
 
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
        connect_timeout=config.request_timeout_seconds,
        read_timeout=config.request_timeout_seconds,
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
            "The request timed out after " + str(config.request_timeout_seconds) + " seconds."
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


def send_request(config, prepared_request, stream=False):
    budget = active_agent_budget.get()
    if budget is not None:
        config = budget.request_config(config)
    try:
        response = requests.post(
            prepared_request.url,
            headers=prepared_request.headers,
            json=prepared_request.body,
            timeout=config.request_timeout_seconds,
            stream=stream,
        )
    except requests.exceptions.Timeout:
        raise NetworkError(
            "The request timed out after " + str(config.request_timeout_seconds) + " seconds."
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


def build_structured_request(config, messages, schema_name, json_schema):
    message_parts = split_structured_messages(messages)
    if config.provider == PROVIDER_BEDROCK:
        request_body = build_bedrock_request_body(config, message_parts["messages"])
        request_body.pop("temperature", None)
        request_body["system"] = message_parts["system"]
        request_body["max_tokens"] = STRUCTURED_MAXIMUM_OUTPUT_TOKENS
        request_body["output_config"] = {"format": {"type": "json_schema", "schema": json_schema}}
        return PreparedRequest("", {}, request_body)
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
    return prepared_request


def ask_structured(config, messages, schema_name, json_schema):
    budget = active_agent_budget.get()
    reservation = None

    if budget is not None:
        reservation = budget.reserve_request(config, messages, json_schema)
        config = budget.request_config(config)

    prepared_request = build_structured_request(config, messages, schema_name, json_schema)

    if budget is not None:
        if config.provider == PROVIDER_OLLAMA:
            prepared_request.body["options"]["num_predict"] = reservation["output_tokens"]
        elif config.provider == PROVIDER_AZURE:
            prepared_request.body["max_output_tokens"] = reservation["output_tokens"]
        else:
            prepared_request.body["max_tokens"] = reservation["output_tokens"]

    if config.provider == PROVIDER_BEDROCK:
        result = send_bedrock_request(config, prepared_request.body)
    else:
        if config.provider == PROVIDER_OLLAMA:
            prepared_request.body["options"]["num_ctx"] = CHAT_CONTEXT_TOKEN_LIMIT

        result = send_http_request(config, prepared_request)

    if budget is not None:
        budget.complete_request(reservation, result)
        budget.check()

    return result


def parse_stream_json(text):
    try:
        event = json.loads(text)
    except ValueError as parse_error:
        raise DeskError("The server returned an invalid stream event: " + str(parse_error))
    if not isinstance(event, dict):
        raise DeskError("The server returned a stream event that was not an object.")
    return event


def read_http_stream(response, provider):
    response.encoding = "utf-8"
    data_lines = []
    for line in response.iter_lines(chunk_size=1, decode_unicode=True):
        if provider != PROVIDER_AZURE:
            if line.strip() != "":
                yield parse_stream_json(line)
        else:
            if line == "":
                if len(data_lines) > 0:
                    payload = "\n".join(data_lines)
                    data_lines = []
                    if payload != "[DONE]":
                        yield parse_stream_json(payload)
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
    if len(data_lines) > 0:
        payload = "\n".join(data_lines)
        if payload != "[DONE]":
            yield parse_stream_json(payload)


def normalize_http_stream_event(event, provider):
    if provider != PROVIDER_AZURE:
        if "error" in event:
            raise DeskError("Ollama stream failed: " + str(event["error"]))
        if event.get("done_reason") == "length":
            raise DeskError("The response reached its output token limit.")
        normalized = {"text": event.get("message", {}).get("content", "")}
        if event.get("done") is True:
            normalized["done"] = True
            normalized["input_tokens"] = event.get("prompt_eval_count")
            normalized["output_tokens"] = event.get("eval_count")
        return normalized
    event_type = event.get("type")
    if event_type in ["error", "response.failed", "response.incomplete"]:
        raise DeskError("Azure stream failed: " + json.dumps(event))
    if event_type == "response.refusal.delta":
        raise DeskError("The model refused the request.")
    if event_type == "response.output_text.delta":
        return {"text": event.get("delta", "")}
    if event_type == "response.completed":
        usage = event.get("response", {}).get("usage", {})
        return {"done": True, "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens")}
    return {}


def stream_http_request(config, prepared_request):
    response = send_request(config, prepared_request, stream=True)
    try:
        if response.status_code != 200:
            raise ApiError(read_error_message(response), status_code=response.status_code,
                           retry_after_seconds=read_retry_after_seconds(response))
        for event in read_http_stream(response, config.provider):
            yield normalize_http_stream_event(event, config.provider)
    except requests.exceptions.RequestException as request_error:
        raise NetworkError("The response stream was interrupted: " + str(request_error))
    finally:
        response.close()


def convert_bedrock_stream_event(event):
    event_type = event.get("type")
    if event_type == "error":
        raise DeskError("Bedrock stream failed: " + json.dumps(event))
    if event_type == "message_start":
        return {"input_tokens": event.get("message", {}).get("usage", {}).get("input_tokens")}
    if event_type == "content_block_start":
        return {"text": event.get("content_block", {}).get("text", "")}
    if event_type == "content_block_delta":
        return {"text": event.get("delta", {}).get("text", "")}
    if event_type == "message_delta":
        if event.get("delta", {}).get("stop_reason") == "max_tokens":
            raise DeskError("The response reached its output token limit.")
        return {"output_tokens": event.get("usage", {}).get("output_tokens")}
    if event_type == "message_stop":
        return {"done": True}
    return {}


def stream_bedrock_request(config, request_body):
    client_settings = BotocoreConfig(
        region_name=config.aws_region, connect_timeout=config.request_timeout_seconds,
        read_timeout=config.request_timeout_seconds, retries={"total_max_attempts": 1},
    )
    stream_body = None
    try:
        bedrock_client = boto3.client("bedrock-runtime", config=client_settings)
        response = bedrock_client.invoke_model_with_response_stream(
            modelId=config.model_name, contentType="application/json",
            accept="application/json", body=json.dumps(request_body),
        )
        stream_body = response["body"]
        for stream_event in stream_body:
            if "chunk" not in stream_event:
                raise DeskError("Bedrock stream failed: " + json.dumps(stream_event))
            event = parse_stream_json(stream_event["chunk"]["bytes"])
            yield convert_bedrock_stream_event(event)
    except NoCredentialsError:
        raise ConfigError("AWS credentials not found. Configure your AWS credentials or profile.")
    except ClientError as client_error:
        raise convert_bedrock_client_error(client_error)
    except (ConnectTimeoutError, ReadTimeoutError, EndpointConnectionError, ConnectionClosedError) as request_error:
        raise NetworkError("Bedrock stream was interrupted: " + str(request_error))
    except BotoCoreError as request_error:
        raise DeskError("Bedrock stream failed: " + str(request_error))
    finally:
        if stream_body is not None:
            stream_body.close()


def collect_stream_result(config, prepared_request):
    start_time = time.perf_counter()
    answer_text = ""
    input_tokens = None
    output_tokens = None
    completed = False
    if config.provider == PROVIDER_BEDROCK:
        events = stream_bedrock_request(config, prepared_request.body)
    else:
        prepared_request.body["stream"] = True
        events = stream_http_request(config, prepared_request)
    try:
        for event in events:
            budget = active_agent_budget.get()
            if budget is not None:
                budget.check()
            delta_text = event.get("text", "")
            if delta_text != "":
                answer_text = answer_text + delta_text
                yield {"type": "text", "text": delta_text}
            if event.get("input_tokens") is not None:
                input_tokens = event["input_tokens"]
            if event.get("output_tokens") is not None:
                output_tokens = event["output_tokens"]
            if event.get("done") is True:
                completed = True
    finally:
        events.close()
    if not completed:
        raise NetworkError("The response stream ended before completion.")
    if input_tokens is None or output_tokens is None:
        raise DeskError("The completed stream did not include token usage.")
    yield {"type": "result", "result": Result(answer_text, input_tokens, output_tokens, time.perf_counter() - start_time)}


def stream_structured(config, messages, schema_name, json_schema):
    budget = active_agent_budget.get()
    reservation = None
    if budget is not None:
        reservation = budget.reserve_request(config, messages, json_schema)
        config = budget.request_config(config)
    prepared_request = build_structured_request(config, messages, schema_name, json_schema)
    if config.provider == PROVIDER_OLLAMA:
        prepared_request.body["options"]["num_ctx"] = CHAT_CONTEXT_TOKEN_LIMIT
        prepared_request.body["options"]["num_predict"] = CHAT_OUTPUT_TOKEN_RESERVE
    elif config.provider == PROVIDER_AZURE:
        prepared_request.body["max_output_tokens"] = CHAT_OUTPUT_TOKEN_RESERVE
    else:
        prepared_request.body["max_tokens"] = CHAT_OUTPUT_TOKEN_RESERVE
    events = collect_stream_result(config, prepared_request)
    try:
        for event in events:
            if budget is not None and event["type"] == "result":
                budget.complete_request(reservation, event["result"])
            yield event
    finally:
        events.close()


def stream_chat(config, messages):
    prepared_request = None
    if config.provider == PROVIDER_BEDROCK:
        body = build_bedrock_request_body(config, messages)
        body["system"] = CHAT_STREAM_SYSTEM_PROMPT
        body.pop("temperature", None)
        prepared_request = PreparedRequest("", {}, body)
    else:
        prepared_request = build_request(config, messages)
        prepared_request.body.pop("temperature", None)
        if config.provider == PROVIDER_AZURE:
            prepared_request.body["instructions"] = CHAT_STREAM_SYSTEM_PROMPT
        else:
            prepared_request.body["messages"][0]["content"] = CHAT_STREAM_SYSTEM_PROMPT
            prepared_request.body["options"]["num_ctx"] = CHAT_CONTEXT_TOKEN_LIMIT
    events = collect_stream_result(config, prepared_request)
    try:
        for event in events:
            yield event
    finally:
        events.close()


def ask_rag_helper(model_name, messages, schema_name, json_schema):
    configuration = Config(PROVIDER_OLLAMA, model_name, base_url=RAG_HELPER_BASE_URL)
    configuration.request_timeout_seconds = RAG_BENCHMARK_REQUEST_TIMEOUT_SECONDS
    if active_agent_budget.get() is not None:
        return ask_structured(configuration, messages, schema_name, json_schema)
    request = build_structured_request(configuration, messages, schema_name, json_schema)
    request.body["options"]["num_ctx"] = RAG_HELPER_CONTEXT_TOKENS
    request.body["options"]["num_predict"] = RAG_HELPER_OUTPUT_TOKENS
    return send_http_request(configuration, request)


_OLLAMA_MODEL_DIGESTS = {}


def ollama_model_digest(model_name, base_url):
    cache_key = base_url + "|" + model_name
    if cache_key in _OLLAMA_MODEL_DIGESTS:
        return _OLLAMA_MODEL_DIGESTS[cache_key]
    try:
        timeout = REQUEST_TIMEOUT_SECONDS
        budget = active_agent_budget.get()
        if budget is not None:
            budget.check()
            timeout = min(timeout, budget.timeout - (time.perf_counter() - budget.started))
        response = requests.get(base_url.rstrip("/") + "/api/tags", timeout=timeout)
        response.raise_for_status()
        models = response.json().get("models", [])
    except (requests.exceptions.RequestException, ValueError) as request_error:
        raise NetworkError("Could not inspect Ollama model identity: " + str(request_error))
    canonical_name = model_name
    if ":" not in model_name:
        canonical_name = model_name + ":latest"
    for model in models:
        if model.get("name") in [model_name, canonical_name] or model.get("model") in [model_name, canonical_name]:
            digest = model.get("digest")
            if isinstance(digest, str) and digest != "":
                _OLLAMA_MODEL_DIGESTS[cache_key] = digest
                return digest
    raise ConfigError("Ollama model not installed: " + model_name + ". Run ollama pull " + model_name)

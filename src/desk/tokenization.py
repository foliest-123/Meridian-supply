
import requests

from desk.constants import CHAT_MESSAGE_TOKEN_OVERHEAD, RAG_TOKENIZER
from desk.errors import ConfigError


def get_tokenizer():
    try:
        import tiktoken
    except ImportError:
        raise ConfigError('Install dependencies first: pip install -e ".[dev]"')

    try:
        tokenizer = tiktoken.get_encoding(RAG_TOKENIZER)
        return tokenizer

    except (OSError, requests.exceptions.RequestException) as error:
        raise ConfigError(
            "Could not load the tokenizer vocabulary. First use needs network access: " + str(error)
        )


def count_text_tokens(text):
    tokenizer = get_tokenizer()
    tokens = tokenizer.encode(text, disallowed_special=())

    return len(tokens)


def count_message_tokens(messages):
    total_tokens = 0

    for message in messages:
        role_tokens = count_text_tokens(message["role"])
        content_tokens = count_text_tokens(message["content"])

        total_tokens = total_tokens + role_tokens
        total_tokens = total_tokens + content_tokens
        total_tokens = total_tokens + CHAT_MESSAGE_TOKEN_OVERHEAD

    return total_tokens

import os
from urllib.parse import urlparse

from desk.errors import ConfigError

from desk.constants import *
from desk.settings import get_settings_file_path, read_settings_file


class Config(object):
    def __init__(self, provider, model_name, api_key=None, base_url=None,
                 temperature=None, aws_region=DEFAULT_AWS_REGION):
        self.provider = provider
        self.model_name = model_name
        self.api_key = api_key
        self.base_url = base_url
        self.temperature = temperature
        self.aws_region = aws_region
        self.request_timeout_seconds = REQUEST_TIMEOUT_SECONDS


def read_environment_variable(variable_name, saved_settings=None):
    raw_value = os.environ.get(variable_name, "")
    cleaned_value = raw_value.strip()
    if cleaned_value != "":
        return cleaned_value
    if saved_settings is not None:
        return saved_settings.get(variable_name, "")
    return ""


def choose_provider(provider_override, saved_settings=None):
    provider = read_environment_variable(ENVIRONMENT_VARIABLE_PROVIDER, saved_settings).lower()
    if provider_override is not None:
        provider = provider_override.strip().lower()
    if provider == "":
        provider = DEFAULT_PROVIDER

    if provider not in SUPPORTED_PROVIDERS:
        raise ConfigError(
            "Unknown provider '" + provider + "'. Use one of: "
            + ", ".join(SUPPORTED_PROVIDERS)
        )
    return provider


def check_temperature(temperature):
    if temperature is None:
        return
    if temperature < MINIMUM_TEMPERATURE or temperature > MAXIMUM_TEMPERATURE:
        raise ConfigError(
            "Temperature must be between "
            + str(MINIMUM_TEMPERATURE) + " and " + str(MAXIMUM_TEMPERATURE)
            + ", but got " + str(temperature) + "."
        )


def choose_model_name(provider, model_override, saved_settings=None):
    model_name = read_environment_variable(ENVIRONMENT_VARIABLE_MODEL, saved_settings)
    if model_override is not None:
        model_name = model_override.strip()
    if model_name == "":
        model_name = DEFAULT_MODELS[provider]
    return model_name


def check_provider_base_url(provider, base_url):
    if provider != PROVIDER_OLLAMA or base_url == "":
        return
    server_name = urlparse(base_url).hostname
    if server_name is None:
        return
    if server_name.endswith(".services.ai.azure.com") or server_name.endswith(".openai.azure.com"):
        raise ConfigError(
            "Ollama is selected, but DESK_BASE_URL points to Azure. "
            "For Ollama, remove DESK_BASE_URL from your environment and run desk init "
            "with http://localhost:11434. For Azure, run desk init and select azure, "
            "then remove any DESK_PROVIDER=ollama environment override."
        )


def load_config(model_override=None, provider_override=None, temperature_override=None):
    saved_settings = read_settings_file(get_settings_file_path())
    provider = choose_provider(provider_override, saved_settings)
    saved_provider = saved_settings.get(ENVIRONMENT_VARIABLE_PROVIDER, "")
    if saved_provider != provider:
        saved_settings = {}
    check_temperature(temperature_override)
    model_name = choose_model_name(provider, model_override, saved_settings)

    api_key = read_environment_variable(ENVIRONMENT_VARIABLE_API_KEY, saved_settings)
    base_url_text = read_environment_variable(ENVIRONMENT_VARIABLE_BASE_URL, saved_settings)
    check_provider_base_url(provider, base_url_text)
    aws_region = read_environment_variable(ENVIRONMENT_VARIABLE_AWS_REGION, saved_settings)
    if aws_region == "":
        aws_region = DEFAULT_AWS_REGION

    missing_variable_names = []
    if provider in PROVIDERS_REQUIRING_API_KEY and api_key == "":
        missing_variable_names.append(ENVIRONMENT_VARIABLE_API_KEY)
    if provider in PROVIDERS_REQUIRING_BASE_URL and base_url_text == "":
        missing_variable_names.append(ENVIRONMENT_VARIABLE_BASE_URL)

    if len(missing_variable_names) > 0:
        raise ConfigError(
            "Missing environment variable(s): "
            + ", ".join(missing_variable_names)
            + ". Run desk init or see .env.example."
        )

    base_url = None
    if base_url_text != "":
        base_url = base_url_text

    config = Config(
        provider=provider,
        model_name=model_name,
        api_key=api_key,
        base_url=base_url,
        temperature=temperature_override,
        aws_region=aws_region,
    )
    return config

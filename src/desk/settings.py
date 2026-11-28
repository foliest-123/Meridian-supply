import getpass
import os

from desk.errors import ConfigError
from desk.constants import *

SETTINGS_FILE_HEADER = (
    "# Desk settings, created by 'desk init'. "
    "This file contains secrets: do not share it or commit it."
)


def get_settings_file_path():
    path_from_environment = os.environ.get(ENVIRONMENT_VARIABLE_SETTINGS_FILE, "").strip()
    if path_from_environment != "":
        return path_from_environment
    home_folder = os.path.expanduser("~")
    return os.path.join(home_folder, SETTINGS_FOLDER_NAME, SETTINGS_FILE_NAME)


def remove_surrounding_quotes(text):
    if len(text) >= 2:
        first_character = text[0]
        last_character = text[-1]
        if first_character == last_character and first_character in ['"', "'"]:
            return text[1:-1]
    return text


def read_settings_file(settings_path):
    settings = {}
    if not os.path.exists(settings_path):
        return settings

    try:
        with open(settings_path, "r", encoding="utf-8") as settings_file:
            lines = settings_file.readlines()
    except OSError as read_error:
        raise ConfigError(
            "Could not read the settings file " + settings_path + ": " + str(read_error)
        )

    for line in lines:
        cleaned_line = line.strip()
        if cleaned_line == "" or cleaned_line.startswith("#"):
            continue
        if "=" not in cleaned_line:
            continue
        separator_position = cleaned_line.index("=")
        setting_name = cleaned_line[:separator_position].strip()
        setting_value = cleaned_line[separator_position + 1:].strip()
        settings[setting_name] = remove_surrounding_quotes(setting_value)

    return settings


def write_settings_file(settings_path, settings, setting_names_in_order):
    lines = [SETTINGS_FILE_HEADER]
    for setting_name in setting_names_in_order:
        if setting_name in settings and settings[setting_name] != "":
            setting_value = settings[setting_name]
            if "\n" in setting_value or "\r" in setting_value:
                raise ConfigError("Settings must fit on one line: " + setting_name)
            lines.append(setting_name + '="' + setting_value + '"')

    folder_path = os.path.dirname(settings_path)
    try:
        if folder_path != "":
            os.makedirs(folder_path, exist_ok=True)
        file_descriptor = os.open(
            settings_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
        )
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as settings_file:
            os.chmod(settings_path, 0o600)
            settings_file.write("\n".join(lines) + "\n")
    except OSError as write_error:
        raise ConfigError(
            "Could not write the settings file " + settings_path + ": " + str(write_error)
        )


def prompt_for_setting(label, default_value, required=False):
    while True:
        prompt_text = label
        if default_value != "":
            prompt_text = prompt_text + " [" + default_value + "]"
        entered_value = input(prompt_text + ": ").strip()
        if entered_value == "":
            entered_value = default_value
        if required and entered_value == "":
            print("Please enter a value.")
            continue
        return entered_value


def run_init_command():
    settings_path = get_settings_file_path()
    existing_settings = read_settings_file(settings_path)
    if os.path.exists(settings_path):
        confirmation = input("Replace settings in " + settings_path + "? [y/N]: ")
        if confirmation.strip().lower() != "y":
            print("Settings unchanged.")
            return

    print("Set up Desk. Press Enter to accept the value in brackets.")
    provider_default = existing_settings.get(ENVIRONMENT_VARIABLE_PROVIDER, DEFAULT_PROVIDER)
    while True:
        provider = prompt_for_setting(
            "Provider (" + ", ".join(SUPPORTED_PROVIDERS) + ")", provider_default
        ).lower()
        if provider in SUPPORTED_PROVIDERS:
            break
        print("Choose one of: " + ", ".join(SUPPORTED_PROVIDERS))

    provider_settings = {}
    if provider == existing_settings.get(ENVIRONMENT_VARIABLE_PROVIDER):
        provider_settings = existing_settings
    model_default = provider_settings.get(ENVIRONMENT_VARIABLE_MODEL, DEFAULT_MODELS[provider])
    model_name = prompt_for_setting("Model name", model_default, required=True)
    settings = {
        ENVIRONMENT_VARIABLE_PROVIDER: provider,
        ENVIRONMENT_VARIABLE_MODEL: model_name,
    }

    if provider != PROVIDER_BEDROCK:
        base_url_default = ""
        if provider == PROVIDER_OLLAMA:
            base_url_default = OLLAMA_DEFAULT_BASE_URL
        base_url_default = provider_settings.get(ENVIRONMENT_VARIABLE_BASE_URL, base_url_default)
        settings[ENVIRONMENT_VARIABLE_BASE_URL] = prompt_for_setting(
            "Base URL", base_url_default,
            required=provider in PROVIDERS_REQUIRING_BASE_URL,
        )
    if provider in PROVIDERS_REQUIRING_API_KEY:
        existing_api_key = provider_settings.get(ENVIRONMENT_VARIABLE_API_KEY, "")
        api_key_prompt = "API key: "
        if existing_api_key != "":
            api_key_prompt = "API key (Enter to keep saved key): "
        while True:
            api_key = getpass.getpass(api_key_prompt).strip()
            if api_key == "":
                api_key = existing_api_key
            if api_key != "":
                break
            print("Please enter an API key.")
        settings[ENVIRONMENT_VARIABLE_API_KEY] = api_key
    if provider == PROVIDER_BEDROCK:
        region_default = provider_settings.get(ENVIRONMENT_VARIABLE_AWS_REGION, DEFAULT_AWS_REGION)
        settings[ENVIRONMENT_VARIABLE_AWS_REGION] = prompt_for_setting(
            "AWS region", region_default, required=True
        )
        print("Bedrock uses your configured AWS credentials or profile.")

    write_settings_file(settings_path, settings, SETTING_NAMES_IN_FILE_ORDER)
    print("Settings saved to " + settings_path)
    print('You can now run: desk ask "your question"')

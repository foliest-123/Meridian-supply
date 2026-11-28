ENVIRONMENT_VARIABLE_PROVIDER = "DESK_PROVIDER"
ENVIRONMENT_VARIABLE_API_KEY = "DESK_API_KEY"
ENVIRONMENT_VARIABLE_MODEL = "DESK_MODEL"
ENVIRONMENT_VARIABLE_BASE_URL = "DESK_BASE_URL"
ENVIRONMENT_VARIABLE_AWS_REGION = "AWS_DEFAULT_REGION"


ENVIRONMENT_VARIABLE_SETTINGS_FILE = "DESK_SETTINGS_FILE"
SETTINGS_FOLDER_NAME = ".desk"
SETTINGS_FILE_NAME = "settings.env"
SETTING_NAMES_IN_FILE_ORDER = [
    ENVIRONMENT_VARIABLE_PROVIDER,
    ENVIRONMENT_VARIABLE_MODEL,
    ENVIRONMENT_VARIABLE_BASE_URL,
    ENVIRONMENT_VARIABLE_API_KEY,
    ENVIRONMENT_VARIABLE_AWS_REGION,
]

SYSTEM_PROMPT = (
    "You are Desk, a helpful assistant for employees of an organization. "
    "Desk answers general questions about work, writing, and technology. "
    "Keep answers clear and under 150 words unless the person asks for more. "
    "If you are not sure about something, say so instead of guessing."
)

PROVIDER_OLLAMA = "ollama"
PROVIDER_BEDROCK = "bedrock"
PROVIDER_AZURE = "azure"
SUPPORTED_PROVIDERS = [PROVIDER_OLLAMA, PROVIDER_BEDROCK, PROVIDER_AZURE]
DEFAULT_PROVIDER = PROVIDER_OLLAMA

AZURE_RESPONSES_PATH = "/responses"

PROVIDERS_REQUIRING_API_KEY = [PROVIDER_AZURE]
PROVIDERS_REQUIRING_BASE_URL = [PROVIDER_AZURE]

DEFAULT_MODELS = {
    PROVIDER_OLLAMA: "llama3.2",
    PROVIDER_BEDROCK: "global.anthropic.claude-sonnet-5-5",
    PROVIDER_AZURE: "gpt-6.2-sol",
}

OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434"
OLLAMA_CHAT_PATH = "/api/chat"

DEFAULT_AWS_REGION = "us-east-1"

BEDROCK_ANTHROPIC_VERSION = "bedrock-2023-05-31"

# Ollama's first call is slow because the model is loaded into memory.
REQUEST_TIMEOUT_SECONDS = 120

# Reasoning models count their thinking tokens toward this limit, so keep it generous.
MAXIMUM_OUTPUT_TOKENS = 2000

MINIMUM_TEMPERATURE = 0.0
MAXIMUM_TEMPERATURE = 1.0

MAXIMUM_ATTEMPTS = 3
INITIAL_BACKOFF_SECONDS = 1
BACKOFF_MULTIPLIER = 2
MAXIMUM_JITTER_SECONDS = 0.5
MAXIMUM_WAIT_SECONDS = 30
RETRYABLE_STATUS_CODES = [429, 500, 502, 503, 504]

EXIT_CODE_FAILURE = 1

TOKENS_PER_PRICE_UNIT = 1000000
COST_LOCAL_TEXT = "$0.00 (local)"
COST_NOT_AVAILABLE_TEXT = "n/a"

# Dollars per million tokens: model name -> (input price, output price).
# Models that are not listed show "n/a". Check your provider's pricing page before adding one.
MODEL_PRICES_PER_MILLION_TOKENS = {
    "gpt-6.2-sol": (2.00, 10.00),
}

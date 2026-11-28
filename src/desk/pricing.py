from desk.constants import (
    COST_LOCAL_TEXT,
    COST_NOT_AVAILABLE_TEXT,
    MODEL_PRICES_PER_MILLION_TOKENS,
    PROVIDER_OLLAMA,
    TOKENS_PER_PRICE_UNIT,
)


def find_model_prices(model_name):
    if model_name in MODEL_PRICES_PER_MILLION_TOKENS:
        return MODEL_PRICES_PER_MILLION_TOKENS[model_name]

    # Hosted model names often end with a date, so a listed prefix also matches.
    for listed_model_name in MODEL_PRICES_PER_MILLION_TOKENS:
        if model_name.startswith(listed_model_name):
            return MODEL_PRICES_PER_MILLION_TOKENS[listed_model_name]

    return None


def calculate_cost_dollars(model_prices, input_tokens, output_tokens):
    input_price_per_million_tokens = model_prices[0]
    output_price_per_million_tokens = model_prices[1]
    input_cost = (input_tokens / TOKENS_PER_PRICE_UNIT) * input_price_per_million_tokens
    output_cost = (output_tokens / TOKENS_PER_PRICE_UNIT) * output_price_per_million_tokens
    return input_cost + output_cost


def format_dollars(cost_dollars):
    # Very small costs need more decimals, or they would all show as $0.00.
    if cost_dollars < 0.01:
        return "$" + format(cost_dollars, ".6f")
    return "$" + format(cost_dollars, ".4f")


def estimate_cost_text(provider, model_name, input_tokens, output_tokens):
    if provider == PROVIDER_OLLAMA:
        return COST_LOCAL_TEXT

    model_prices = find_model_prices(model_name)
    if model_prices is None:
        return COST_NOT_AVAILABLE_TEXT

    cost_dollars = calculate_cost_dollars(model_prices, input_tokens, output_tokens)
    return format_dollars(cost_dollars)


def estimate_cost_dollars(provider, model_name, input_tokens, output_tokens):
    if provider == PROVIDER_OLLAMA:
        return 0.0
    model_prices = find_model_prices(model_name)
    if model_prices is None:
        return None
    return calculate_cost_dollars(model_prices, input_tokens, output_tokens)

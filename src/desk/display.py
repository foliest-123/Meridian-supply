import sys

from desk.pricing import estimate_cost_text


def print_retry_notice(attempt_number, wait_seconds, error):
    print(
        "Attempt " + str(attempt_number) + " failed: " + str(error)
        + " Retrying in " + str(round(wait_seconds, 1)) + " seconds...",
        file=sys.stderr,
    )


def build_footer_text(config, result):
    cost_text = estimate_cost_text(
        config.provider,
        config.model_name,
        result.input_tokens,
        result.output_tokens,
    )
    footer_text = (
        "--- model: " + config.model_name
        + " | input tokens: " + str(result.input_tokens)
        + " | output tokens: " + str(result.output_tokens)
        + " | latency: " + format(result.latency_seconds, ".2f") + "s"
        + " | est. cost: " + cost_text
        + " ---"
    )
    return footer_text

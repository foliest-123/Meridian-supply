import copy
import json
import math
import time
from contextvars import ContextVar

from desk.constants import AGENT_INPUT_TOKEN_MARGIN, AGENT_OUTPUT_TOKEN_LIMIT
from desk.errors import AgentStopped, ConfigError
from desk.pricing import estimate_cost_dollars
from desk.tokenization import count_message_tokens, count_text_tokens


active_agent_budget = ContextVar("active_agent_budget", default=None)


class AgentBudget:
    def __init__(self, max_steps, max_tokens, max_cost, timeout):
        if (
            max_steps < 1
            or max_tokens < 1
            or not math.isfinite(max_cost)
            or not math.isfinite(timeout)
            or max_cost <= 0
            or timeout <= 0
        ):
            raise ConfigError("Agent limits must be positive")

        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self.max_cost = max_cost
        self.timeout = timeout

        self.started = time.perf_counter()
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = 0.0
        self.uncertain_requests = 0
        self.stop_reason = None

    def stop(self, reason):
        self.stop_reason = reason
        raise AgentStopped(reason)

    def check(self):
        if self.stop_reason is not None:
            raise AgentStopped(self.stop_reason)

        if time.perf_counter() - self.started >= self.timeout:
            self.stop("wall-clock timeout reached")

        if (
            self.uncertain_requests == 0
            and self.input_tokens + self.output_tokens >= self.max_tokens
        ):
            self.stop("token budget reached")

        if self.uncertain_requests == 0 and self.cost >= self.max_cost:
            self.stop("cost budget reached")

    def request_config(self, config):
        self.check()

        request_config = copy.copy(config)
        remaining = self.timeout - (time.perf_counter() - self.started)

        request_config.request_timeout_seconds = min(
            config.request_timeout_seconds,
            remaining
        )

        return request_config

    def reserve_request(self, config, messages, schema):
        self.check()

        estimated_input = (
            count_message_tokens(messages)
            + count_text_tokens(json.dumps(schema))
        )
        estimated_input = int(estimated_input * AGENT_INPUT_TOKEN_MARGIN) + 1

        remaining = (
            self.max_tokens
            - self.input_tokens
            - self.output_tokens
            - estimated_input
        )

        if remaining < AGENT_OUTPUT_TOKEN_LIMIT:
            self.stop("token budget cannot cover another model request")

        cost = estimate_cost_dollars(
            config.provider,
            config.model_name,
            estimated_input,
            AGENT_OUTPUT_TOKEN_LIMIT
        )

        if cost is None:
            self.stop(
                "model prices are unavailable; configure "
                "MODEL_PRICES_PER_MILLION_TOKENS to enforce the cost budget"
            )

        if self.cost + cost > self.max_cost:
            self.stop("cost budget cannot cover another model request")

        self.input_tokens = self.input_tokens + estimated_input
        self.output_tokens = self.output_tokens + AGENT_OUTPUT_TOKEN_LIMIT
        self.cost = self.cost + cost
        self.uncertain_requests = self.uncertain_requests + 1

        return {
            "input_tokens": estimated_input,
            "output_tokens": AGENT_OUTPUT_TOKEN_LIMIT,
            "cost": cost,
            "provider": config.provider,
            "model": config.model_name
        }

    def complete_request(self, reservation, result):
        self.input_tokens = (
            self.input_tokens
            - reservation["input_tokens"]
            + result.input_tokens
        )

        self.output_tokens = (
            self.output_tokens
            - reservation["output_tokens"]
            + result.output_tokens
        )

        actual_cost = estimate_cost_dollars(
            reservation["provider"],
            reservation["model"],
            result.input_tokens,
            result.output_tokens
        )

        self.cost = self.cost - reservation["cost"] + actual_cost
        self.uncertain_requests = self.uncertain_requests - 1

    def snapshot(self):
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
            "estimated_cost_dollars": self.cost,
            "elapsed_seconds": time.perf_counter() - self.started,
            "usage_includes_reservations": self.uncertain_requests > 0
        }
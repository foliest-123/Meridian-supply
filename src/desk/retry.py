import random
import time

from desk.errors import ApiError, NetworkError, RetryExhaustedError
from desk.constants import (
    BACKOFF_MULTIPLIER,
    INITIAL_BACKOFF_SECONDS,
    MAXIMUM_ATTEMPTS,
    MAXIMUM_JITTER_SECONDS,
    MAXIMUM_WAIT_SECONDS,
    RETRYABLE_STATUS_CODES,
)


def is_retryable(error):
    """Timeouts and connection problems are temporary. API errors depend on the status code."""
    if isinstance(error, NetworkError):
        return True
    if isinstance(error, ApiError):
        if error.status_code in RETRYABLE_STATUS_CODES:
            return True
    return False


def calculate_wait_seconds(attempt_number, error):
    """Decide how long to wait after a failed attempt (attempt_number starts at 1)."""
    # If the server told us how long to wait, trust it.
    if isinstance(error, ApiError):
        if error.retry_after_seconds is not None:
            wait_seconds = error.retry_after_seconds
            if wait_seconds > MAXIMUM_WAIT_SECONDS:
                wait_seconds = MAXIMUM_WAIT_SECONDS
            return wait_seconds

    # Otherwise: 1 second, then 2, then 4... plus a little random jitter.
    base_wait_seconds = INITIAL_BACKOFF_SECONDS * (BACKOFF_MULTIPLIER ** (attempt_number - 1))
    jitter_seconds = random.uniform(0, MAXIMUM_JITTER_SECONDS)
    wait_seconds = base_wait_seconds + jitter_seconds
    if wait_seconds > MAXIMUM_WAIT_SECONDS:
        wait_seconds = MAXIMUM_WAIT_SECONDS
    return wait_seconds


def call_with_retry(function_to_call, sleep_function=time.sleep, notify_function=None):
    """Call function_to_call, retrying temporary failures up to MAXIMUM_ATTEMPTS times.

    sleep_function and notify_function can be replaced, which keeps tests fast.
    """
    last_error = None

    for attempt_number in range(1, MAXIMUM_ATTEMPTS + 1):
        try:
            return function_to_call()
        except (NetworkError, ApiError) as caught_error:
            if not is_retryable(caught_error):
                raise
            last_error = caught_error

            if attempt_number < MAXIMUM_ATTEMPTS:
                wait_seconds = calculate_wait_seconds(attempt_number, caught_error)
                if notify_function is not None:
                    notify_function(attempt_number, wait_seconds, caught_error)
                sleep_function(wait_seconds)

    raise RetryExhaustedError(
        "Giving up after " + str(MAXIMUM_ATTEMPTS) + " attempts. Last error: " + str(last_error)
    )

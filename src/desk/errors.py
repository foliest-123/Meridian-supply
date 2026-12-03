class DeskError(Exception):
    """Base class for all expected Desk errors."""


class ConfigError(DeskError):
    """Missing or invalid configuration."""


class NetworkError(DeskError):
    """The request timed out or could not connect."""


class ApiError(DeskError):
    """The API answered with an error status code."""

    def __init__(self, message, status_code=None, retry_after_seconds=None):
        DeskError.__init__(self, message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


class RetryExhaustedError(DeskError):
    """Every attempt failed with an error that could have been temporary."""


class DataError(DeskError):
    pass


class AgentStopped(Exception):
    """Stop a run without retrying it or discarding completed tool work."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class RepeatedToolCall(DeskError):
    pass

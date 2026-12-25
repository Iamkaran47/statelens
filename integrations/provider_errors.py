"""Provider failures without provider text, so no message, key or payload can reach an artifact."""
from sample_agent.tool_agent import AgentError


class ProviderFailure(AgentError):
    """The provider rejected the call, or no client or credentials were available."""


class TransientProviderFailure(ProviderFailure):
    """Worth retrying: connection problem, timeout, rate limit or server error."""

    def __init__(self, retry_after=None):
        super().__init__()
        self.retry_after = retry_after  # seconds the server asked for, when it said so


class InvalidGeneration(TransientProviderFailure):
    """The server reports that the model wrote an unusable tool call. Retried, and always counted."""

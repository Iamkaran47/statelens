"""Provider failures without provider text, so no message, key or payload can reach an artifact."""
from sample_agent.tool_agent import AgentError


class ProviderFailure(AgentError):
    """The provider rejected the call, or no client or credentials were available."""


class TransientProviderFailure(ProviderFailure):
    """Worth retrying: connection problem, timeout, rate limit or server error."""

"""Optional Anthropic Messages API transport. Needs `pip install 'statelens-pilot[anthropic]'`.

Most servers need only openai_compatible.py. This one exists for the native Anthropic API.

The SDK is imported only when a live client is built. Credentials come from the SDK's own lookup
(environment or a local sign-in) and are never read, stored or logged here. SDK retries are off
because integrations.tool_agent counts and limits every attempt. No fallback model is configured:
another model answering would change what is being measured, so a refusal is an execution error.
"""
from ..provider_errors import ProviderFailure, TransientProviderFailure

USAGE = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


class AnthropicTransport:
    name = "anthropic"

    def __init__(self, **client_options):
        try:
            import anthropic
        except ImportError:
            raise ProviderFailure() from None
        self._sdk = anthropic
        self._options = client_options
        self._client = None

    def send(self, request: dict, timeout: float) -> dict:
        sdk = self._sdk
        try:
            if self._client is None:
                self._client = sdk.Anthropic(max_retries=0, **self._options)
            message = self._client.with_options(timeout=timeout).messages.create(**request)
        except (sdk.APIConnectionError, sdk.RateLimitError):  # includes APITimeoutError
            raise TransientProviderFailure() from None
        except sdk.APIStatusError as exc:
            if exc.status_code == 408 or exc.status_code >= 500:
                raise TransientProviderFailure() from None
            raise ProviderFailure() from None
        except (sdk.AnthropicError, TypeError):  # TypeError: no credentials could be resolved
            raise ProviderFailure() from None
        data = message.to_dict(mode="json")
        usage = data.get("usage") or {}
        return {"model": data.get("model"), "stop_reason": data.get("stop_reason"),
                "content": data.get("content"), "usage": {k: usage.get(k) or 0 for k in USAGE}
                if type(usage.get("input_tokens")) is int and type(usage.get("output_tokens")) is int else None}

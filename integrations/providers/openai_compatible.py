"""Transport for any server with an OpenAI-compatible /chat/completions endpoint and tool calls.

Standard library only, so no provider package is needed. The caller supplies the base URL, model
and the NAME of the environment variable holding the key. The key is sent only to that URL, never
follows a redirect and is never stored or logged. Error text from the server is discarded.

sample_agent.tool_agent keeps one internal message shape (content blocks). This module translates
it in both directions. The mapping is fixed, so an identical internal request is an identical call.
"""
import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from ..provider_errors import InvalidGeneration, ProviderFailure, TransientProviderFailure

MAX_BYTES = 4_000_000
LOCAL = ("localhost", "127.0.0.1", "::1")
REASONING = ("reasoning", "reasoning_content")  # field names seen in the wild; echoed back unchanged
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")


def check_base_url(url) -> str:
    parts = urlsplit(url or "")
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password \
            or parts.query or parts.fragment:
        raise ValueError("base URL must look like https://host/path without credentials or a query")
    if parts.scheme == "http" and parts.hostname not in LOCAL:
        raise ValueError("base URL must use https unless the server is on this machine")
    return url.rstrip("/")


def check_key_name(name) -> str:
    """The option takes a variable name. A pasted key is refused without being repeated."""
    if not ENV_NAME.fullmatch(name) or not os.environ.get(name):
        raise ValueError("--api-key-env must name an environment variable that is set")
    return name


def _no_constant(value):
    raise ValueError("not JSON")


def _arguments(raw):
    """Parsed arguments, or the raw text when it is not a JSON object. The agent rejects raw text."""
    if raw is None or raw == "":
        return {}
    try:
        value = json.loads(raw, parse_constant=_no_constant) if isinstance(raw, str) else raw
    except (ValueError, RecursionError):
        return raw
    return value if type(value) is dict else raw


def to_wire(request, token_param="max_completion_tokens") -> dict:
    messages = [{"role": "system", "content": request["system"]}]
    for message in request["messages"]:
        content = message["content"]
        if isinstance(content, str):
            messages.append({"role": message["role"], "content": content})
        elif message["role"] == "assistant":
            out = {"role": "assistant", "content": "".join(b["text"] for b in content if b["type"] == "text")}
            for b in content:
                if b["type"] == "reasoning":
                    out[b["field"]] = b["text"]
            out["tool_calls"] = [{"id": b["id"], "type": "function", "function": {
                "name": b["name"], "arguments": b["input"] if isinstance(b["input"], str) else json.dumps(b["input"])}}
                for b in content if b["type"] == "tool_use"]
            messages.append(out)
        else:
            messages += [{"role": "tool", "tool_call_id": b["tool_use_id"], "content": b["content"]}
                         for b in content]
    body = {"model": request["model"], token_param: request["max_tokens"], "messages": messages,
            "tool_choice": "auto",
            # `strict` is left out: support varies, and the agent validates every argument itself.
            "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                        "parameters": t["input_schema"]}} for t in request["tools"]]}
    effort = request.get("output_config", {}).get("effort")
    if effort:
        body["reasoning_effort"] = effort
    if "temperature" in request:
        body["temperature"] = request["temperature"]
    return body


def from_wire(data) -> dict:
    """Internal response. Anything unexpected becomes a value the agent reports as malformed."""
    try:
        choice = data["choices"][0]
        message = choice["message"]
        content = [{"type": "reasoning", "field": f, "text": message[f]} for f in REASONING
                   if isinstance(message.get(f), str) and message[f]]
        if isinstance(message.get("content"), str) and message["content"]:
            content.append({"type": "text", "text": message["content"]})
        calls = [{"type": "tool_use", "id": c["id"], "name": c["function"]["name"],
                  "input": _arguments(c["function"].get("arguments"))} for c in message.get("tool_calls") or []]
        finish = choice.get("finish_reason")
    except (KeyError, IndexError, TypeError, AttributeError):
        content, calls, finish = None, [], "malformed"
    # Some servers say "stop" even when they return tool calls.
    stop = "tool_use" if calls and finish in ("tool_calls", "stop") else \
        {"stop": "end_turn", "length": "max_tokens", "content_filter": "refusal"}.get(finish, "unknown")
    data = data if type(data) is dict else {}
    usage = data.get("usage") if type(data.get("usage")) is dict else {}
    tokens = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
    return {"model": data.get("model") if isinstance(data.get("model"), str) else None, "stop_reason": stop,
            "content": None if content is None else content + calls,
            # Cached input is part of prompt_tokens and is charged at the full input rate here.
            "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1], "cache_creation_input_tokens": 0,
                      "cache_read_input_tokens": 0} if all(type(t) is int and t >= 0 for t in tokens) else None}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _retry_after(headers):
    try:
        return min(max(float(headers.get("retry-after")), 0.0), 3600.0)
    except (TypeError, ValueError):
        return None


class OpenAICompatibleTransport:
    def __init__(self, base_url, api_key_env=None, token_param="max_completion_tokens"):
        self._url = check_base_url(base_url) + "/chat/completions"
        self._key_env, self._token_param = api_key_env, token_param
        self._open = urllib.request.build_opener(_NoRedirect).open

    def send(self, request, timeout):
        headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "statelens"}
        if self._key_env:
            headers["Authorization"] = "Bearer " + os.environ.get(self._key_env, "")
        body = json.dumps(to_wire(request, self._token_param), allow_nan=False).encode("utf8")
        try:
            with self._open(urllib.request.Request(self._url, body, headers, method="POST"),
                            timeout=timeout) as reply:
                raw = reply.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            with exc:
                raise self._failure(exc) from None
        except ValueError:  # for example a key with characters a header cannot carry
            raise ProviderFailure() from None
        except (OSError, urllib.error.URLError):
            raise TransientProviderFailure() from None
        except Exception:  # http.client errors on a broken reply
            raise TransientProviderFailure() from None
        try:
            data = json.loads(raw.decode("utf8"), parse_constant=_no_constant) if len(raw) <= MAX_BYTES else None
        except (ValueError, RecursionError):
            data = None
        return from_wire(data)

    @staticmethod
    def _failure(exc):
        try:
            text = exc.read(100_000).decode("utf8", "replace")
        except Exception:
            text = ""
        if exc.code in (400, 422) and ("failed_generation" in text or "tool_use_failed" in text):
            return InvalidGeneration()
        if exc.code in (408, 409, 429) or exc.code >= 500:
            return TransientProviderFailure(retry_after=_retry_after(exc.headers))
        return ProviderFailure()

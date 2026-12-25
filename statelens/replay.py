"""Frozen model responses (recording format v1). Standard library only, no network.

A recording maps normalized requests to responses. `RecordedResponses.complete` serves a response
only when the normalized request matches exactly. Anything else raises `MissingRecording`, which the
runner reports as an error. An old answer is never reused for a changed request, because that can
force the very failure under test.

Requests and responses are JSON objects of strings, integers, booleans, null, lists and objects.
Floats are refused so that normalization is unambiguous.
"""
import hashlib
import json
from pathlib import Path

from .cases import identifier, unique_pairs

MAX_BYTES = 262144
MAX_ENTRIES = 500
MAX_DEPTH = 8


class MissingRecording(LookupError):
    """No recorded response for this normalized request."""


def _check(value, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("recording nests too deeply")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("object keys must be strings")
            _check(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check(item, depth + 1)
    elif isinstance(value, float):
        raise ValueError("floats are not allowed")
    elif value is not None and not isinstance(value, (str, int, bool)):
        raise ValueError("unsupported value")


def normalize(request: dict) -> str:
    if type(request) is not dict:
        raise ValueError("request must be an object")
    _check(request)
    return json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def request_id(request: dict) -> str:
    return hashlib.sha256(normalize(request).encode("ascii")).hexdigest()


def parse_recording(data) -> dict:
    if type(data) is not dict or set(data) != {"version", "model", "source", "entries"}:
        raise ValueError("expected keys version model source entries")
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("expected recording version 1")
    identifier(data["model"])
    if data["source"] not in ("captured", "scripted"):
        raise ValueError("source must be captured or scripted")
    entries = data["entries"]
    if type(entries) is not list or len(entries) > MAX_ENTRIES:
        raise ValueError("invalid entries")
    table = {}
    for entry in entries:
        if type(entry) is not dict or set(entry) != {"request", "response"}:
            raise ValueError("entry needs request and response")
        if type(entry["response"]) is not dict:
            raise ValueError("response must be an object")
        _check(entry["response"])
        key = request_id(entry["request"])
        if key in table:
            raise ValueError("duplicate request")
        table[key] = entry["response"]
    return table


def load_recording(path: str | Path) -> tuple[dict, dict]:
    with Path(path).open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("recording exceeds 256 KiB")
    data = json.loads(raw.decode("utf8"), object_pairs_hook=unique_pairs)
    table = parse_recording(data)
    meta = {"model": data["model"], "source": data["source"], "entries": len(table),
            "sha256": hashlib.sha256(raw).hexdigest()}
    return table, meta


class RecordedResponses:
    """Model test double. Serves recorded responses and counts which requests were used."""

    def __init__(self, path: str | Path):
        self._table, self.meta = load_recording(path)
        self.used: list[str] = []

    def complete(self, request: dict) -> dict:
        key = request_id(request)
        if key not in self._table:
            raise MissingRecording()
        self.used.append(key)
        return json.loads(json.dumps(self._table[key]))  # a fresh copy per call


class Recorder:
    """Wraps another model client and keeps each request and response, for writing a recording."""

    def __init__(self, inner):
        self.inner = inner
        self.entries: dict[str, dict] = {}

    def complete(self, request: dict) -> dict:
        response = self.inner.complete(request)
        if type(response) is not dict:
            raise ValueError("response must be an object")
        _check(response)
        key = request_id(request)
        previous = self.entries.get(key)
        if previous is not None and previous["response"] != response:
            raise ValueError("same request gave different responses")
        self.entries[key] = {"request": json.loads(normalize(request)), "response": response}
        return response

    def save(self, path: str | Path, model: str, source: str) -> None:
        data = {"version": 1, "model": model, "source": source,
                "entries": [self.entries[k] for k in sorted(self.entries)]}
        parse_recording(data)
        Path(path).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf8")

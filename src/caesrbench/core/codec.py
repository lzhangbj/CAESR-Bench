"""Strict, bounded JSON and reproducible content digests (schema version 0.1)."""

import hashlib
import json
import math

from .errors import ContractError

MAX_DEPTH = 64
MAX_NODES = 100_000


def _validate(value):
    pending = [(value, 0)]
    count = 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH or (type(item) in (list, dict) and depth >= MAX_DEPTH):
            raise ContractError("JSON structure exceeds depth/node limit")
        if item is None or type(item) in (bool, int):
            continue
        if type(item) is float:
            if not math.isfinite(item):
                raise ContractError("JSON numbers must be finite")
        elif type(item) is str:
            try:
                item.encode("utf-8", errors="strict")
            except UnicodeError as exc:
                raise ContractError("JSON strings must be valid Unicode") from exc
        elif type(item) is list:
            if count + len(pending) + len(item) > MAX_NODES:
                raise ContractError("JSON structure exceeds node limit")
            pending.extend((child, depth + 1) for child in item)
        elif type(item) is dict:
            if count + len(pending) + 2 * len(item) > MAX_NODES:
                raise ContractError("JSON structure exceeds node limit")
            for key, child in item.items():
                if type(key) is not str:
                    raise ContractError("JSON object keys must be strings")
                pending.append((key, depth + 1))
                pending.append((child, depth + 1))
        else:
            raise ContractError("Value is not a JSON type")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("Duplicate JSON object key")
        result[key] = value
    return result


def _constant(_value):
    raise ContractError("JSON numbers must be finite")


def _check_depth(text):
    """Reject deep documents before the recursive JSON decoder allocates them."""
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise ContractError("JSON structure exceeds depth limit")
        elif char in "]}":
            depth -= 1


def loads(text: str | bytes, max_bytes: int = 1_048_576) -> dict:
    """Decode one UTF-8 JSON object with finite values and bounded structure."""
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ContractError("max_bytes must be a positive integer")
    try:
        if type(text) is bytes:
            if len(text) > max_bytes:
                raise ContractError("JSON message exceeds byte limit")
            source = text.decode("utf-8", errors="strict")
        elif type(text) is str:
            if len(text) > max_bytes or len(text.encode("utf-8")) > max_bytes:
                raise ContractError("JSON message exceeds byte limit")
            source = text
        else:
            raise ContractError("JSON input must be str or bytes")
        _check_depth(source)
        result = json.loads(source, object_pairs_hook=_pairs, parse_constant=_constant)
        if type(result) is not dict:
            raise ContractError("Top-level JSON value must be an object")
        _validate(result)
        return result
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, ContractError):
            raise
        raise ContractError("Invalid UTF-8 JSON document") from exc


def dumps(value) -> str:
    """Serialize JSON values using sorted keys, compact separators and UTF-8 text."""
    _validate(value)
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ContractError("Value cannot be serialized as canonical JSON") from exc


def digest(value) -> str:
    """Digest canonical JSON, not arbitrary source formatting or mutable file paths."""
    return hashlib.sha256(dumps(value).encode("utf-8")).hexdigest()

"""Non-streaming client-function protocols; opaque provider state is replayed intact."""

import base64
import copy
import json
import math
import uuid
from functools import wraps


class ProtocolError(ValueError):
    """Malformed or unsupported provider protocol; never execute partial calls."""


def _parse_guard(method):
    @wraps(method)
    def wrapped(self, response):
        if not isinstance(response, dict):
            raise ProtocolError("response must be an object")
        try:
            return method(self, response)
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ProtocolError("malformed provider response") from exc
    return wrapped


def _string(value):
    if not isinstance(value, str) or not value:
        raise ProtocolError("expected nonempty string")
    return value


def _objects(value):
    if not isinstance(value, list) or any(not isinstance(x, dict) for x in value):
        raise ProtocolError("expected array of objects")
    return value


def _json_object(value):
    def pairs(items):
        result = {}
        for key, val in items:
            if key in result:
                raise ProtocolError("duplicate argument key")
            result[key] = val
        return result
    if isinstance(value, str):
        try:
            value = json.loads(value, object_pairs_hook=pairs,
                               parse_constant=lambda _: (_ for _ in ()).throw(ProtocolError("nonfinite JSON")))
        except (ValueError, TypeError) as exc:
            raise ProtocolError("invalid tool argument JSON") from exc
    if not isinstance(value, dict):
        raise ProtocolError("tool arguments must be an object")
    try:
        json.dumps(value, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ProtocolError("invalid tool argument values") from exc
    return copy.deepcopy(value)


def _call(identifier, name, arguments):
    return {"id": _string(identifier), "name": _string(name), "arguments": _json_object(arguments)}


def _settings(settings):
    if not isinstance(settings, dict) or set(settings) - {"max_output_tokens", "temperature", "reasoning"}:
        raise ProtocolError("unsupported generation setting")
    count = settings.get("max_output_tokens", 4096)
    if type(count) is not int or not 1 <= count <= 1_000_000:
        raise ProtocolError("max_output_tokens must be between 1 and 1000000")
    if "temperature" in settings:
        temperature = settings["temperature"]
        if type(temperature) not in (int, float) or not math.isfinite(temperature) or not 0 <= temperature <= 2:
            raise ProtocolError("invalid temperature")
    return count


def _reasoning(settings, keys):
    value = settings.get("reasoning")
    if value is None:
        return None
    if not isinstance(value, dict) or not value or set(value) - set(keys):
        raise ProtocolError("unsupported reasoning setting")
    for key, val in value.items():
        allowed = keys[key]
        if callable(allowed):
            valid = allowed(val)
        else:
            valid = isinstance(val, str) and val in allowed
        if not valid:
            raise ProtocolError("invalid reasoning setting")
    return copy.deepcopy(value)


def _blocks(content, family):
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    result = []
    for block in _objects(content):
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            result.append({"type": "input_text" if family == "responses" else "text", "text": block["text"]}
                          if family != "gemini" else {"text": block["text"]})
        elif block.get("type") == "image":
            mime, data = block.get("mime_type"), block.get("data")
            if mime not in {"image/png", "image/jpeg", "image/webp", "image/gif"} or not isinstance(data, str):
                raise ProtocolError("unsupported image")
            try:
                if not base64.b64decode(data, validate=True):
                    raise ValueError("empty image")
            except ValueError as exc:
                raise ProtocolError("invalid base64 image") from exc
            if family == "responses":
                result.append({"type": "input_image", "image_url": f"data:{mime};base64,{data}"})
            elif family == "chat_completions":
                result.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
            elif family == "anthropic":
                result.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            else:
                result.append({"inlineData": {"mimeType": mime, "data": data}})
        else:
            raise ProtocolError("unsupported content block")
    return result


def _tools(tools):
    seen = set()
    for tool in _objects(tools):
        if set(tool) - {"name", "description", "parameters"}:
            raise ProtocolError("unsupported tool definition field")
        name = _string(tool.get("name"))
        if name in seen or not isinstance(tool.get("description", ""), str):
            raise ProtocolError("invalid or duplicate tool")
        seen.add(name)
        if not isinstance(tool.get("parameters"), dict):
            raise ProtocolError("missing tool schema")
    return copy.deepcopy(tools)


def _messages(messages, provider):
    for message in _objects(messages):
        if message.get("role") not in {"system", "user", "assistant", "tool"}:
            raise ProtocolError("unsupported message role")
        if "provider_payload" in message and (message.get("role") != "assistant" or message.get("provider") != provider):
            raise ProtocolError("provider state cannot cross protocol families")
        if message["role"] == "tool":
            _string(message.get("tool_call_id"))
            _string(message.get("name"))
            if not isinstance(message.get("content"), str):
                raise ProtocolError("tool output must be text")
    return messages


def _result(provider, response, payload, text, calls, finish, usage, input_key, output_key):
    if len({call["id"] for call in calls}) != len(calls):
        raise ProtocolError("duplicate tool call id")
    normalized = {}
    for target, key in (("input_tokens", input_key), ("output_tokens", output_key)):
        value = usage.get(key)
        if value is not None and (type(value) is not int or value < 0):
            raise ProtocolError("invalid token usage")
        normalized[target] = value
    return {"text": text, "tool_calls": calls, "provider_payload": copy.deepcopy(payload),
            "provider": provider, "usage": normalized,
            "model": response.get("model", response.get("modelVersion")), "finish_reason": finish}


class ResponsesCodec:
    provider = "responses"

    def build(self, model, messages, tools, settings):
        body = {"model": _string(model), "store": False, "max_output_tokens": _settings(settings),
                "input": [], "tools": [{"type": "function", "strict": False, **t} for t in _tools(tools)],
                "include": ["reasoning.encrypted_content"]}
        for message in _messages(messages, self.provider):
            if "provider_payload" in message:
                body["input"].extend(copy.deepcopy(_objects(message["provider_payload"])))
            elif message["role"] == "tool":
                body["input"].append({"type": "function_call_output", "call_id": message["tool_call_id"], "output": message["content"]})
            else:
                body["input"].append({"role": message["role"], "content": _blocks(message["content"], self.provider)})
        if "temperature" in settings:
            body["temperature"] = settings["temperature"]
        reasoning = _reasoning(settings, {"effort": {"none", "minimal", "low", "medium", "high", "xhigh"}, "summary": {"auto", "concise", "detailed"}})
        if reasoning:
            body["reasoning"] = reasoning
        return body

    @_parse_guard
    def parse(self, response):
        status = response.get("status")
        if status not in {"completed", "incomplete"}:
            raise ProtocolError("response not completed")
        payload = _objects(response.get("output", []))
        finish = "complete"
        if status == "incomplete":
            finish = "length" if (response.get("incomplete_details") or {}).get("reason") == "max_output_tokens" else "blocked"
        text, calls = [], []
        for item in payload:
            if item.get("type") == "message":
                for block in _objects(item.get("content", [])):
                    if block.get("type") == "output_text":
                        text.append(block["text"])
                    elif block.get("type") == "refusal":
                        finish = "blocked"
            elif item.get("type") == "function_call" and status == "completed":
                if item.get("status", "completed") != "completed":
                    raise ProtocolError("incomplete function call")
                calls.append(_call(item.get("call_id"), item.get("name"), item.get("arguments")))
        if finish in {"length", "blocked"}:
            calls = []
        elif calls:
            finish = "tool_calls"
        return _result(self.provider, response, payload, "".join(text), calls, finish, response.get("usage") or {}, "input_tokens", "output_tokens")


class AnthropicCodec:
    provider = "anthropic"

    def build(self, model, messages, tools, settings):
        body = {"model": _string(model), "max_tokens": _settings(settings), "messages": [],
                "tools": [{"name": t["name"], "description": t.get("description", ""), "input_schema": t["parameters"]} for t in _tools(tools)]}
        system = []
        for message in _messages(messages, self.provider):
            role = message["role"]
            if role == "system":
                blocks = _blocks(message["content"], self.provider)
                if any(b["type"] != "text" for b in blocks):
                    raise ProtocolError("system content must be text")
                system.extend(blocks)
                continue
            if role == "tool":
                blocks = [{"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": message["content"]}]
                role = "user"
            elif "provider_payload" in message:
                blocks = copy.deepcopy(_objects(message["provider_payload"]))
            else:
                blocks = _blocks(message["content"], self.provider)
            if body["messages"] and body["messages"][-1]["role"] == role:
                body["messages"][-1]["content"].extend(blocks)
            else:
                body["messages"].append({"role": role, "content": blocks})
        if system:
            body["system"] = system
        if "temperature" in settings:
            if settings["temperature"] > 1:
                raise ProtocolError("Anthropic temperature maximum is 1")
            body["temperature"] = settings["temperature"]
        thinking = _reasoning(settings, {"type": {"enabled", "disabled", "adaptive"}, "budget_tokens": lambda x: type(x) is int and 1024 <= x < body["max_tokens"]})
        if thinking:
            if "type" not in thinking or (thinking["type"] == "enabled") != ("budget_tokens" in thinking):
                raise ProtocolError("invalid thinking budget combination")
            body["thinking"] = thinking
        return body

    @_parse_guard
    def parse(self, response):
        reasons = {"end_turn": "complete", "stop_sequence": "complete", "tool_use": "tool_calls", "max_tokens": "length", "refusal": "blocked"}
        finish = reasons.get(response.get("stop_reason"))
        if finish is None:
            raise ProtocolError("unsupported stop reason")
        payload = _objects(response.get("content"))
        calls = [_call(b.get("id"), b.get("name"), b.get("input")) for b in payload
                 if b.get("type") == "tool_use" and finish not in {"length", "blocked"}]
        if (finish == "tool_calls") != bool(calls):
            raise ProtocolError("tool-use stop reason mismatch")
        usage = copy.deepcopy(response.get("usage") or {})
        if "input_tokens" in usage:
            for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
                if type(usage.get(key, 0)) is not int or usage.get(key, 0) < 0:
                    raise ProtocolError("invalid Anthropic token usage")
            usage["input_tokens"] += usage.get("cache_creation_input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
        return _result(self.provider, response, payload, "".join(b["text"] for b in payload if b.get("type") == "text"), calls, finish, usage, "input_tokens", "output_tokens")


class GeminiCodec:
    provider = "gemini"

    def build(self, model, messages, tools, settings):
        _string(model)  # generateContent routes the exact model in its URL, not JSON.
        config = {"maxOutputTokens": _settings(settings)}
        body = {"contents": [], "generationConfig": config}
        declarations = [{"name": t["name"], "description": t.get("description", ""), "parametersJsonSchema": t["parameters"]} for t in _tools(tools)]
        if declarations:
            body["tools"] = [{"functionDeclarations": declarations}]
        system = []
        native_ids = {}
        for message in _messages(messages, self.provider):
            role = message["role"]
            if role == "system":
                parts = _blocks(message["content"], self.provider)
                if any("text" not in p for p in parts):
                    raise ProtocolError("system content must be text")
                system.extend(parts)
                continue
            if "provider_payload" in message:
                payload = copy.deepcopy(message["provider_payload"])
                if not isinstance(payload, dict) or payload.get("role") != "model":
                    raise ProtocolError("invalid Gemini replay state")
                local_ids = payload.pop('_caesrbench_local_ids', {})
                for index, part in enumerate(_objects(payload.get("parts"))):
                    if "functionCall" in part:
                        call = part["functionCall"]
                        native_ids[call.get("id") or local_ids.get(str(index), f"gemini_call_{index}")] = call.get("id")
                body["contents"].append(payload)
                continue
            if role == "tool":
                identifier = message["tool_call_id"]
                if identifier not in native_ids:
                    raise ProtocolError("unmatched Gemini tool result")
                result = {"name": message["name"], "response": {"output": message["content"]}}
                if native_ids[identifier]:
                    result["id"] = native_ids[identifier]
                parts = [{"functionResponse": result}]
                role = "user"
            else:
                parts = _blocks(message["content"], self.provider)
                role = "model" if role == "assistant" else role
            if body["contents"] and body["contents"][-1]["role"] == role:
                body["contents"][-1]["parts"].extend(parts)
            else:
                body["contents"].append({"role": role, "parts": parts})
        if system:
            body["systemInstruction"] = {"parts": system}
        if "temperature" in settings:
            config["temperature"] = settings["temperature"]
        reasoning = _reasoning(settings, {"thinkingBudget": lambda x: type(x) is int and -1 <= x <= 1_000_000,
                                          "thinkingLevel": {"minimal", "low", "medium", "high"}, "includeThoughts": lambda x: type(x) is bool})
        if reasoning:
            if "thinkingBudget" in reasoning and "thinkingLevel" in reasoning:
                raise ProtocolError("choose thinking budget or level, not both")
            config["thinkingConfig"] = reasoning
        return body

    @_parse_guard
    def parse(self, response):
        candidates = _objects(response.get("candidates", []))
        if not candidates and response.get("promptFeedback", {}).get("blockReason"):
            return _result(self.provider, response, {"role": "model", "parts": []}, "", [], "blocked", response.get("usageMetadata") or {}, "promptTokenCount", "candidatesTokenCount")
        if len(candidates) != 1:
            raise ProtocolError("expected exactly one candidate")
        candidate = candidates[0]
        reason = candidate.get("finishReason")
        if reason == "STOP":
            finish = "complete"
        elif reason == "MAX_TOKENS":
            finish = "length"
        elif reason in {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY", "MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"}:
            finish = "blocked"
        else:
            raise ProtocolError("unsupported Gemini finish reason")
        payload = copy.deepcopy(candidate.get("content", {"role": "model", "parts": []}))
        if not isinstance(payload, dict) or payload.get("role") != "model":
            raise ProtocolError("invalid candidate content")
        parts = _objects(payload.get("parts", []))
        calls = []
        for index, part in enumerate(parts):
            if "functionCall" in part and finish == "complete":
                call = part["functionCall"]
                identifier = call.get('id')
                if not identifier:
                    identifier = 'gemini_call_'+uuid.uuid4().hex
                    payload.setdefault('_caesrbench_local_ids', {})[str(index)] = identifier
                calls.append(_call(identifier, call.get("name"), call.get("args")))
        if calls:
            finish = "tool_calls"
        usage = copy.deepcopy(response.get("usageMetadata") or {})
        if "thoughtsTokenCount" in usage and "candidatesTokenCount" in usage:
            for key in ("thoughtsTokenCount", "candidatesTokenCount"):
                if type(usage[key]) is not int or usage[key] < 0:
                    raise ProtocolError("invalid Gemini token usage")
            usage["candidatesTokenCount"] += usage["thoughtsTokenCount"]
        return _result(self.provider, response, payload, "".join(p["text"] for p in parts if "text" in p and not p.get("thought")), calls, finish, usage, "promptTokenCount", "candidatesTokenCount")


class ChatCompletionsCodec:
    provider = "chat_completions"

    def build(self, model, messages, tools, settings):
        body = {"model": _string(model), "max_tokens": _settings(settings), "messages": [],
                "tools": [{"type": "function", "function": t} for t in _tools(tools)]}
        for message in _messages(messages, self.provider):
            if "provider_payload" in message:
                payload = copy.deepcopy(message["provider_payload"])
                if not isinstance(payload, dict) or payload.get("role") != "assistant":
                    raise ProtocolError("invalid chat replay state")
                body["messages"].append(payload)
            elif message["role"] == "tool":
                body["messages"].append({"role": "tool", "tool_call_id": message["tool_call_id"], "content": message["content"]})
            else:
                body["messages"].append({"role": message["role"], "content": _blocks(message["content"], self.provider)})
        if "temperature" in settings:
            body["temperature"] = settings["temperature"]
        reasoning = _reasoning(settings, {"effort": {"none", "minimal", "low", "medium", "high", "xhigh"}})
        if reasoning:
            body["reasoning_effort"] = reasoning["effort"]
        return body

    @_parse_guard
    def parse(self, response):
        choices = _objects(response.get("choices"))
        if len(choices) != 1:
            raise ProtocolError("expected exactly one choice")
        choice = choices[0]
        finish = {"stop": "complete", "tool_calls": "tool_calls", "length": "length", "content_filter": "blocked"}.get(choice.get("finish_reason"))
        if finish is None:
            raise ProtocolError("unsupported chat finish reason")
        payload = choice.get("message")
        if not isinstance(payload, dict) or payload.get("role") != "assistant":
            raise ProtocolError("invalid chat message")
        calls = []
        if finish not in {"length", "blocked"}:
            for call in _objects(payload.get("tool_calls", [])):
                if call.get("type") != "function" or not isinstance(call.get("function"), dict):
                    raise ProtocolError("unsupported tool call")
                calls.append(_call(call.get("id"), call["function"].get("name"), call["function"].get("arguments")))
            if (finish == "tool_calls") != bool(calls):
                raise ProtocolError("tool-call stop reason mismatch")
        text = payload.get("content") or ""
        if not isinstance(text, str):
            raise ProtocolError("unsupported assistant text")
        return _result(self.provider, response, payload, text, calls, finish, response.get("usage") or {}, "prompt_tokens", "completion_tokens")

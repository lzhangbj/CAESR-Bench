"""Chat-completions SSE assembly and content-free, controller-local diagnostics."""
import json
import os
from pathlib import Path
import threading
import time


class StreamDiagnostics:
    def __init__(self, path, request_id):
        self.path = Path(path) if path else None
        self.request_id = request_id
        self.started = time.monotonic()
        self.lock = threading.Lock()
        self.closed = False

    def emit(self, event, *, terminal=False, **fields):
        with self.lock:
            if self.closed:
                return
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                row = dict(event=event, request_id=self.request_id,
                           unix_time=time.time(), elapsed_seconds=time.monotonic()-self.started,
                           **fields)
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, 'a') as output:
                    output.write(json.dumps(row, allow_nan=False)+'\n')
                    output.flush()
            if terminal:
                self.closed = True


def read_chat_stream(response, limit, diagnostic, cancelled):
    # Import lazily to keep the transport's ProviderError the public error type.
    from caesrbench.agents.transport import ProviderError
    result = {'choices': []}
    message = {'role': 'assistant', 'content': ''}
    calls = {}
    finish = None
    pending = []
    event_bytes = total = chunks = wire = 0
    reasoning_chars = content_chars = argument_chars = 0
    last_progress = 0.0
    last_wire_progress = 0.0
    first = True
    while True:
        if cancelled.is_set():
            raise ProviderError('provider_request_cancelled')
        line = response.readline(limit+1)
        if not line:
            # A closed connection is not a complete tool call, even if some
            # arguments or a finish reason arrived. Require the protocol marker.
            raise ProviderError('provider_stream_incomplete', retryable=True)
        wire += len(line)
        if first:
            diagnostic.emit('first_stream_bytes', wire_bytes=wire)
            first = False
        if time.monotonic()-last_wire_progress>=1:
            diagnostic.emit('wire_progress',wire_bytes=wire,chunks=chunks)
            last_wire_progress=time.monotonic()
        if len(line)>limit:
            raise ProviderError('response_too_large')
        line = line.rstrip(b'\r\n')
        if line:
            if line.startswith(b'data:'):
                fragment = line[5:]
                if fragment.startswith(b' '):
                    fragment = fragment[1:]
                pending.append(fragment)
                event_bytes += len(fragment)
                if event_bytes>limit:
                    raise ProviderError('response_too_large')
            continue
        if not pending:
            continue
        data = b'\n'.join(pending)
        pending = []
        event_bytes = 0
        if data == b'[DONE]':
            if finish is None:
                raise ProviderError('provider_stream_missing_finish')
            if calls:
                if sorted(calls) != list(range(len(calls))):
                    raise ProviderError('invalid_provider_stream')
                message['tool_calls'] = [calls[i] for i in sorted(calls)]
            result['choices'] = [{'index': 0, 'message': message, 'finish_reason': finish}]
            diagnostic.emit('stream_complete', chunks=chunks, wire_bytes=wire,
                            output_bytes=total, finish_reason=finish,
                            reasoning_chars=reasoning_chars,content_chars=content_chars,
                            argument_chars=argument_chars)
            return result
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ProviderError('invalid_provider_stream')
        if 'error' in value:
            raise ProviderError('provider_stream_error', retryable=True)
        chunks += 1
        for key in ('id', 'model', 'system_fingerprint', 'usage'):
            if value.get(key) is not None:
                result[key] = value[key]
        choices = value.get('choices', [])
        if not isinstance(choices, list) or len(choices)>1:
            raise ProviderError('invalid_provider_stream')
        for choice in choices:
            if not isinstance(choice, dict) or choice.get('index', 0) != 0:
                raise ProviderError('invalid_provider_stream')
            delta = choice.get('delta') or {}
            if not isinstance(delta, dict):
                raise ProviderError('invalid_provider_stream')
            total += len(json.dumps(delta, ensure_ascii=False).encode())
            if total>limit:
                raise ProviderError('response_too_large')
            if delta.get('role', 'assistant') != 'assistant':
                raise ProviderError('invalid_provider_stream')
            for key in ('content', 'reasoning_content', 'reasoning'):
                if delta.get(key) is not None:
                    if not isinstance(delta[key], str):
                        raise ProviderError('invalid_provider_stream')
                    message[key] = message.get(key, '') + delta[key]
                    if key=='content': content_chars+=len(delta[key])
                    else: reasoning_chars+=len(delta[key])
            fragments = delta.get('tool_calls') or []
            if not isinstance(fragments, list):
                raise ProviderError('invalid_provider_stream')
            for fragment in fragments:
                if not isinstance(fragment, dict) or type(fragment.get('index')) is not int or fragment['index']<0:
                    raise ProviderError('invalid_provider_stream')
                call = calls.setdefault(fragment['index'], {'id': '', 'type': 'function',
                                        'function': {'name': '', 'arguments': ''}})
                if fragment.get('type', 'function') != 'function':
                    raise ProviderError('invalid_provider_stream')
                function = fragment.get('function') or {}
                if not isinstance(function, dict):
                    raise ProviderError('invalid_provider_stream')
                for source, dest, keys in ((fragment, call, ('id',)),
                                           (function, call['function'], ('name', 'arguments'))):
                    for key in keys:
                        if source.get(key) is not None:
                            if not isinstance(source[key], str):
                                raise ProviderError('invalid_provider_stream')
                            dest[key] += source[key]
                            if key=='arguments': argument_chars+=len(source[key])
            if choice.get('finish_reason') is not None:
                finish = choice['finish_reason']
                if finish not in ('stop', 'tool_calls', 'length', 'content_filter'):
                    raise ProviderError('invalid_provider_stream')
        now = time.monotonic()
        if chunks == 1 or now-last_progress>=1:
            # One-second LOG rate limit, never an inactivity timeout.
            diagnostic.emit('stream_progress', chunks=chunks, wire_bytes=wire,
                            output_bytes=total, tool_calls=len(calls),
                            reasoning_chars=reasoning_chars,content_chars=content_chars,
                            argument_chars=argument_chars)
            last_progress = now

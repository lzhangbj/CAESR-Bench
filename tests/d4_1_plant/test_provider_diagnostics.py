"""HTTP diagnosis retains categories without leaking provider message contents."""
import asyncio
import io
import json
import urllib.error
from unittest.mock import Mock

import pytest

from caesrbench.agents.transport import HTTPSJSONTransport, ProviderError


@pytest.mark.parametrize('message,reason', [
    ('Unsupported parameter:', 'unsupported_parameter'),
    ('Missing thoughtSignature:', 'invalid_reasoning_signature'),
    ('Duplicate function call ID:', 'duplicate_tool_call_id'),
    ('Invalid function_response:', 'invalid_tool_call'),
])
def test_http_400_fixed_reason_and_no_secret(tmp_path, monkeypatch, message, reason):
    secret='private-credential-and-request-fragment'
    error={'error':{'status':'INVALID_ARGUMENT','code':secret,
                    'message':message+' '+secret}}
    opener=Mock()
    opener.open.side_effect=urllib.error.HTTPError('https://example.invalid/'+secret,400,
        secret,{},io.BytesIO(json.dumps(error).encode()))
    monkeypatch.setattr('urllib.request.build_opener',lambda *a:opener)
    path=tmp_path/'diagnostics.jsonl'
    transport=HTTPSJSONTransport(allow_live=True,max_requests=1,diagnostics_path=path)
    with pytest.raises(ProviderError,match='http_400'):
        asyncio.run(transport.post('https://example.invalid/api',{'Authorization':secret},{},5))
    text=path.read_text()
    assert secret not in text
    assert reason in text and 'INVALID_ARGUMENT' in text

"""Controller-only bounded HTTPS transport. Never exported to a coding guest."""
import asyncio
import json
import math
import time
import threading
import urllib.error
import urllib.parse
import urllib.request


class ProviderError(RuntimeError):
    def __init__(self, code, *, retryable=False):
        super().__init__(code)
        self.code=code
        self.retryable=retryable


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderError('provider_redirect_forbidden')


class HTTPSJSONTransport:
    """Explicit live opt-in; optional test allowance and response transport bound.

    Request limits are not a dollar-spend guarantee. Provider-side generation may
    continue after client cancellation. Do not claim zero cost for unknown usage.
    Official sessions set max_requests/max_request_bytes=None and supply their
    remaining wall deadline, not an additional short per-request time allowance.
    """
    def __init__(self, *, allow_live=False, max_requests=0, max_response_bytes=2*1024*1024,
                 max_request_bytes=4*1024*1024, stream_chat=False, diagnostics_path=None):
        if max_requests is not None and (type(max_requests) is not int or not 0<=max_requests<=10000):
            raise ValueError('bounded request allowance required')
        if type(max_response_bytes) is not int or not 1024<=max_response_bytes<=8*1024*1024:
            raise ValueError('bounded response allowance required')
        self.allow_live=allow_live; self.max_requests=max_requests
        self.max_response_bytes=max_response_bytes; self.requests=0
        if max_request_bytes is not None and (type(max_request_bytes) is not int or max_request_bytes<1):
            raise ValueError('invalid request transport bound')
        self.max_request_bytes=max_request_bytes
        self.stream_chat=stream_chat
        self.diagnostics_path=diagnostics_path

    async def post(self,url,headers,payload,timeout):
        parts=urllib.parse.urlsplit(url)
        if parts.scheme!='https' or not parts.hostname or parts.username or parts.password or parts.fragment:
            raise ProviderError('invalid_provider_endpoint')
        if not self.allow_live:raise ProviderError('live_calls_disabled')
        if type(timeout) not in (int,float) or not math.isfinite(timeout) or timeout<=0:
            raise ValueError('positive remaining development time required')
        if self.max_requests is not None and self.requests>=self.max_requests:raise ProviderError('request_allowance_exhausted')
        if self.stream_chat:
            payload={**payload,'stream':True,'stream_options':{'include_usage':True}}
        body=json.dumps(payload,allow_nan=False).encode()
        if self.max_request_bytes is not None and len(body)>self.max_request_bytes:raise ProviderError('request_too_large')
        self.requests+=1
        from caesrbench.agents.streaming import StreamDiagnostics, read_chat_stream
        diagnostic=StreamDiagnostics(self.diagnostics_path,self.requests)
        cancelled=threading.Event()
        diagnostic.emit('request_started',stream=self.stream_chat,request_bytes=len(body),
                        remaining_seconds=timeout)
        def send():
            request=urllib.request.Request(url,data=body,headers={**headers,'Content-Type':'application/json'},method='POST')
            try:
                with urllib.request.build_opener(NoRedirect()).open(request,timeout=timeout) as response:
                    diagnostic.emit('response_headers',status=response.status)
                    if self.stream_chat:
                        return read_chat_stream(response,self.max_response_bytes,diagnostic,cancelled)
                    data=response.read(self.max_response_bytes+1)
                if len(data)>self.max_response_bytes:raise ProviderError('response_too_large')
                value=json.loads(data)
                if type(value) is not dict:raise ProviderError('invalid_response_object')
                return value
            except urllib.error.HTTPError as exc:
                # Never echo headers, credentials, provider body or request URL.
                try:
                    error=json.loads(exc.read(65536)).get('error',{})
                    if isinstance(error, dict):
                        # Emit only fixed labels; never persist arbitrary provider text.
                        labels = ('context_length_exceeded', 'max_context_length_exceeded',
                                  'INVALID_ARGUMENT', 'RESOURCE_EXHAUSTED', 'UNAUTHENTICATED',
                                  'PERMISSION_DENIED', 'NOT_FOUND', 'invalid_request_error',
                                  'rate_limit_exceeded', 'model_not_found')
                        metadata = {key: error[key] for key in ('code', 'type', 'status')
                                    if error.get(key) in labels}
                        message = str(error.get('message', '')).lower()
                        reasons = {'invalid_reasoning_signature': ('thought signature', 'thought_signature', 'thoughtsignature'),
                                   'duplicate_tool_call_id': ('duplicate tool', 'duplicate function', 'tool call id reused'),
                                   'context_limit': ('context length', 'context window', 'too many tokens'),
                                   'unsupported_parameter': ('unsupported parameter', 'unknown parameter'),
                                   'invalid_model': ('model not found', 'unknown model'),
                                   'invalid_tool_call': ('tool_call_id', 'function response', 'function call',
                                                         'function_call', 'function_response', 'functioncall', 'functionresponse'),
                                   'invalid_image': ('invalid image', 'image format')}
                        reason = next((key for key, patterns in reasons.items()
                                       if any(pattern in message for pattern in patterns)), 'unclassified')
                        diagnostic.emit('http_error_details', status=exc.code,
                                        provider=metadata, reason=reason)
                    if isinstance(error,dict) and (error.get('code') in ('context_length_exceeded','max_context_length_exceeded') or
                            exc.code == 400 and reason == 'context_limit'):
                        raise ProviderError('context_length_exceeded') from None
                except (ValueError, OSError, AttributeError):
                    pass
                raise ProviderError('http_'+str(exc.code),retryable=exc.code in (408,429,500,502,503,504)) from None
            except (urllib.error.URLError,TimeoutError,OSError):
                raise ProviderError('provider_transport_error',retryable=True) from None
            except (ValueError,UnicodeError):
                raise ProviderError('invalid_provider_json') from None
        try:
            value=await asyncio.wait_for(asyncio.to_thread(send),timeout)
            diagnostic.emit('request_completed',terminal=True)
            return value
        except asyncio.CancelledError:
            cancelled.set()
            diagnostic.emit('request_cancelled',terminal=True,provider_cancellation_confirmed=False)
            raise
        except TimeoutError:
            cancelled.set()
            diagnostic.emit('request_deadline',terminal=True,provider_cancellation_confirmed=False)
            raise ProviderError('provider_transport_timeout',retryable=True) from None
        except ProviderError as exc:
            diagnostic.emit('request_error',terminal=True,code=exc.code)
            raise


class HostedModel:
    """One immutable requested configuration; never a fallback router."""
    def __init__(self,config,codec,transport,*,credential=None):
        self.config=config; self.codec=codec; self.transport=transport
        self._credential=credential
        self.is_live=bool(getattr(transport,'allow_live',False))
        self.records=[]

    def capabilities(self):
        return {'native_images':self.config.native_images,'tools':True,'provider':self.config.family}

    async def generate(self,request):
        self.config.require_ready()
        if not self._credential:raise ProviderError('credential_unavailable')
        timeout=request['remaining_seconds']
        headers={}
        if self.config.family=='anthropic':
            headers={'x-api-key':self._credential,'anthropic-version':'2023-06-01'}
        elif self.config.family=='gemini':headers={'x-goog-api-key':self._credential}
        else:headers={'Authorization':'Bearer '+self._credential}
        endpoint=self.config.endpoint.replace('{model}',urllib.parse.quote(self.config.model_id,safe=''))
        payload=self.codec.build(self.config.model_id,request['messages'],request['tools'],request['settings'])
        started=time.monotonic()
        record={'requested_model':self.config.model_id,'endpoint':self.config.endpoint,
                'provider':self.config.provider,'settings':request['settings'],
                'protocol_family':self.config.family,'tool_choice':payload.get('tool_choice','auto'),
                'transport_response_bytes':getattr(self.transport,'max_response_bytes',None)}
        self.records.append(record)
        try:
            raw=await self.transport.post(endpoint,headers,payload,timeout)
        except ProviderError as exc:
            record['error']=exc.code
            raise
        except asyncio.CancelledError:
            record['error']='provider_request_cancelled'
            raise
        finally:
            record['elapsed_seconds']=time.monotonic()-started
        result=self.codec.parse(raw)
        result['requested_model']=self.config.model_id
        result['model_identity_match']=result.get('model')==self.config.model_id
        # Providers may return a resolved snapshot for a requested alias. Preserve
        # both rather than silently relabeling it or treating mismatch as success.
        result['endpoint']=self.config.endpoint
        record.update(returned_model=result.get('model'),usage=result['usage'],
                      finish_reason=result['finish_reason'],model_identity_match=result['model_identity_match'],
                      system_fingerprint=raw.get('system_fingerprint'))
        return result

"""Classification of an agent CLI exit. Pure functions, standard library only.

:func:`classify_exit` reads only what the session already has when the CLI has exited: the
exit code and bounded tails of the CLI's stdout and stderr (``/logs/agent/agent-<k>.stdout`` /
``.stderr``). It returns one of

* ``provider_error`` -- the model API refused or failed requests: rate limit (429), overload or
  capacity (529, 503), other 5xx, or a network failure on the way to the model API;
* ``auth_error`` -- the key was refused (401, 403, an invalid-key message) or the account cannot
  be served at all (billing or quota exhausted: Claude ``billing_error``, OpenAI
  ``insufficient_quota``); none of these heals within a session;
* ``finished_turn`` -- exit code 0 (the model ended its turn without ``caesrbench-finish``);
* ``other`` -- everything else (a non-zero exit with no recognised provider error, a signal,
  an unreadable exit code, a 400 that is not about the key).

Where each CLI leaves its last error ("seen" = in run evidence, "bundle" = read
from the pinned bundle, not run):

* Claude Code 2.1.322 (``--print --output-format=stream-json``): exit code 1; stdout ends with an
  ``assistant`` line ``is_api_error_message: true, error: <label>, api_error_status: <n>`` and a
  ``result`` line ``is_error: true, terminal_reason: "api_error", api_error_status: <n>, result:
  "API Error: ..."``; stderr empty (seen for 429). Labels (bundle): ``rate_limit``,
  ``server_error``, ``authentication_failed``, ``invalid_request``, ``billing_error``, ``unknown``.
* Codex 0.167.1 (``exec --json``): JSONL events on stdout, ``{"type": "error", "message": ...}``
  and ``{"type": "turn.failed", "error": {"message": ...}}`` (bundle); stderr carries tracing lines.
* OpenCode 1.19.5 (``run --format=json``): ``{"type": "error", "error": {"name": "APIError",
  "data": {"message", "statusCode", "isRetryable"}}}`` on stdout, then exit code 1 (bundle).
* Gemini CLI 0.68.0 (text output): retries logged on stderr (``Attempt N failed with status 503.
  Retrying with backoff...``, seen); a final failure is thrown to the top level, which writes
  ``An unexpected critical error occurred:`` plus the stack (with the API's JSON) to stderr and
  exits 1, or a ``Fatal*Error`` message with its own code (41 authentication) (bundle).
* Kimi Code 2.6.2: exit code 1 and on stderr ``error: failed to run prompt: <code>:
  <message>`` (seen in a smoke run: ``provider.api_error: Your account <id> is suspended due to
  insufficient balance, please recharge your account ...``). Codes (bundle): ``provider.auth_error``,
  ``provider.rate_limit``, ``provider.overloaded``, ``provider.connection_error``,
  ``provider.api_error``, ``provider.filtered``, ``provider.not_found``, ``context.overflow``.
  ``provider.api_error`` is a provider error unless its message names a billing/account problem
  (``auth_error``, kind ``billing``) or a key problem (``auth_error``, kind ``auth``).
"""
from __future__ import annotations

import json
import re

PROVIDER_ERROR = 'provider_error'
AUTH_ERROR = 'auth_error'
FINISHED_TURN = 'finished_turn'
OTHER = 'other'
# the CLI and its launch wrapper are gone without an exit status (e.g. the agent's own
# ``kill -- -1``). Set by the session from its liveness checks, never by :func:`classify_exit`.
LOST = 'lost'
CLASSES = (PROVIDER_ERROR, AUTH_ERROR, FINISHED_TURN, OTHER, LOST)

# Bytes of each stream the session reads after an exit (bounded tails).
STDOUT_TAIL_BYTES = 65536
STDERR_TAIL_BYTES = 16384
TEXT_WINDOW = 4096          # bytes of plain text examined when no structured record is found
SIGNAL_CHARS = 200          # length of the recorded error snippet

_KEYISH = re.compile(r'(sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{16,}|fw_[A-Za-z0-9]{8,}|'
                     r'[A-Za-z0-9_-]{40,})')

_BILLING = re.compile(r'insufficient_quota|Quota exceeded\. Check your plan|credit balance is too low|'
                      r'billing_error|spending limit|'
                      # Moonshot: "Your account ... is suspended due to insufficient balance,
                      # please recharge your account or check your plan and billing details"
                      r'insufficient[ _]balance|account\b[^\n]{0,80}\bsuspended|recharge your account|'
                      # Z.ai / Zhipu: HTTP 429 with code 1113, "[1113][Insufficient balance or no
                      # resource package. Please recharge.]" or the same message in Chinese - an account
                      # without balance, not a rate limit.
                      r'no resource package|Please recharge|余额不足|无可用资源包|请充值|'
                      r'"code"\s*:\s*"?1113\b|\[1113\]', re.I)
_AUTH = re.compile(r'invalid[ _-]?(x-)?api[ _-]?key|API key not valid|API_KEY_INVALID|Incorrect API key|'
                   r'authentication_error|authentication_failed|permission_error|UNAUTHENTICATED|'
                   r'PERMISSION_DENIED|\b401\b[^\n]{0,20}Unauthori[sz]ed|\b403\b[^\n]{0,20}Forbidden|'
                   r'Failed to authenticate|FatalAuthenticationError|Invalid Authentication', re.I)
_RATE = re.compile(r'\b429\b|rate[ _-]?limit|too[ _]many[ _]requests|RESOURCE_EXHAUSTED', re.I)
_OVERLOAD = re.compile(r'\b529\b|overloaded|\b503\b|\bUNAVAILABLE\b|high demand|at capacity|'
                       r'Service Unavailable', re.I)
_SERVER = re.compile(r'Internal Server Error|Bad Gateway|Gateway Timeout|internal_server_error|'
                     r'server_error|\bINTERNAL\b|(?:status|code|API Error)[^0-9\n]{0,16}\b5\d\d\b|\(5\d\d\)')
_NETWORK = re.compile(r'Connection error|Unable to connect to API|fetch failed|ECONNRESET|ECONNREFUSED|'
                      r'ETIMEDOUT|ENOTFOUND|EAI_AGAIN|EHOSTUNREACH|ENETUNREACH|\bEPIPE\b|socket hang up|'
                      r'stream disconnected|Connection failed|error sending request|Request timed out|'
                      r'UND_ERR_|network[ _-]error|premature close|exceeded retry limit|'
                      r'Reconnecting\.\.\.|connection (?:reset|refused|lost|closed)', re.I)
_PROXYISH = re.compile(r'tunnel|CONNECT|proxy', re.I)
_STATUS_PATTERNS = (
    re.compile(r'Request rejected \((\d{3})\)'),
    re.compile(r'API Error:?\s*\(?(\d{3})\b'),
    re.compile(r'last status:?\s*(\d{3})'),
    re.compile(r'unexpected status\s*(\d{3})'),
    re.compile(r'failed with status\s*(\d{3})'),
    re.compile(r'"code":\s*(\d{3})\b'),
    re.compile(r'\bstatus(?:Code)?["\']?\s*[:=]\s*(\d{3})\b'),
    re.compile(r'\b(\d{3}) (?:Too Many Requests|Unauthorized|Forbidden|Internal Server Error|Bad Gateway|'
               r'Service Unavailable|Gateway Timeout)'),
)
_GEMINI_FATAL = 'An unexpected critical error occurred'
GEMINI_AUTH_EXIT = 41       # Gemini CLI FatalAuthenticationError exit code (bundle)
CLAUDE_AUTH_LABELS = {'authentication_failed', 'oauth_org_not_allowed', 'account_on_hold'}


def _text(data) -> str:
    if data is None:
        return ''
    if isinstance(data, bytes):
        return data.decode('utf-8', 'replace')
    return str(data)


def _redact(s: str) -> str:
    return _KEYISH.sub('<redacted>', ' '.join(s.split()))[:SIGNAL_CHARS]


def _snippet(text: str) -> str:
    """The part of a free text around its last recognised error wording (else its end)."""
    best = -1
    for pat in (_BILLING, _AUTH, _RATE, _OVERLOAD, _SERVER, _NETWORK):
        for m in pat.finditer(text):
            best = max(best, m.start())
    if best < 0:
        return text[-SIGNAL_CHARS:]
    return text[max(0, best - 60):best + SIGNAL_CHARS]


def _json_lines(text: str) -> list[dict]:
    """JSON objects of ``text``, one per line (a cut first line and other lines are skipped)."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('{'):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def status_from_text(text: str) -> int | None:
    """The first HTTP status a known error wording names (100..599), else None."""
    for pat in _STATUS_PATTERNS:
        for m in pat.finditer(text):
            n = int(m.group(1))
            if 100 <= n <= 599:
                return n
    return None


def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 100 <= v <= 599 else None


# ---------------------------------------------------------------- per-route evidence

def _claude(stdout: str):
    """(status, text, label) of Claude Code's last ``result`` (or API-error assistant line)."""
    objs = _json_lines(stdout)
    result = next((o for o in reversed(objs) if o.get('type') == 'result'), None)
    asst = next((o for o in reversed(objs) if o.get('type') == 'assistant'
                 and (o.get('is_api_error_message') or o.get('error'))), None)
    if result is None and asst is None:
        return None
    status = label = None
    text = ''
    if result is not None:
        status = _int(result.get('api_error_status'))
        if result.get('is_error') or result.get('terminal_reason') == 'api_error':
            text = _text(result.get('result'))
        elif asst is None:
            return None
    if asst is not None:
        status = status or _int(asst.get('api_error_status'))
        label = asst.get('error') if isinstance(asst.get('error'), str) else None
        if not text:
            for c in (asst.get('message') or {}).get('content') or []:
                if isinstance(c, dict) and c.get('type') == 'text':
                    text = _text(c.get('text'))
    return status, text, label


def claude_retry(stdout: str) -> dict | None:
    """Claude Code's own retries just before its last API error: the trailing run of
    ``system/api_retry`` events (``attempt`` 1..N); ``{attempts, wait_seconds, max_retries}``."""
    seq: list[dict] = []
    last: list[dict] = []
    for o in _json_lines(stdout):
        if o.get('type') == 'system' and o.get('subtype') == 'api_retry':
            if o.get('attempt') == 1:
                seq = []
            seq.append(o)
        elif o.get('type') == 'assistant' and o.get('is_api_error_message'):
            last, seq = seq, []
    if not last:
        return None
    wait = sum(float(o.get('retry_delay_ms') or 0) for o in last) / 1000.0
    return {'attempts': len(last), 'wait_seconds': round(wait, 1), 'max_retries': last[-1].get('max_retries')}


def _codex(stdout: str):
    objs = _json_lines(stdout)
    failed = next((o for o in reversed(objs) if o.get('type') == 'turn.failed'), None)
    if failed is not None:
        err = failed.get('error')
        text = _text(err.get('message') if isinstance(err, dict) else err)
        return status_from_text(text), text, None
    err = next((o for o in reversed(objs) if o.get('type') == 'error'), None)
    if err is not None:
        text = _text(err.get('message'))
        return status_from_text(text), text, None
    return None


def _opencode(stdout: str):
    objs = _json_lines(stdout)
    ev = next((o for o in reversed(objs) if o.get('type') == 'error'), None)
    if ev is None:
        return None
    err = ev.get('error') if isinstance(ev.get('error'), dict) else {}
    data = err.get('data') if isinstance(err.get('data'), dict) else {}
    name = _text(err.get('name'))
    text = ' '.join(x for x in (name, _text(data.get('message')), _text(data.get('responseBody'))[:500]) if x)
    status = _int(data.get('statusCode')) or status_from_text(text)
    label = 'auth' if name == 'ProviderAuthError' else None
    return status, text, label


# Kimi Code provider error code -> _decide label
_KIMI_LABELS = {'provider.auth_error': 'auth', 'provider.rate_limit': 'rate_limit', 'provider.overloaded': 'overload',
                'provider.connection_error': 'network', 'provider.api_error': 'provider_api'}
_KIMI_STATUS = re.compile(r'\b(?:status|Error code|code)\b\s*:?\s*([1-5]\d\d)\b', re.I)
_KIMI_ERR = re.compile(r'failed to run prompt: ((?:provider|context)\.[a-z_]+): ?(.*)$', re.M)


def _kimi(stderr: str):
    m = list(_KIMI_ERR.finditer(stderr or ''))
    if not m:
        return None
    code, text = m[-1].group(1), f'{m[-1].group(1)}: {m[-1].group(2)}'
    st = _KIMI_STATUS.search(text)
    return (int(st.group(1)) if st else status_from_text(text)), text, _KIMI_LABELS.get(code)


def _gemini(stderr: str):
    i = stderr.rfind(_GEMINI_FATAL)
    if i < 0:
        return None
    text = stderr[i:i + TEXT_WINDOW]
    return status_from_text(text), text, None


ROUTE_PARSERS = {
    'claude': lambda out, err: _claude(out),
    'codex': lambda out, err: _codex(out),
    'opencode': lambda out, err: _opencode(out),
    'gemini': lambda out, err: _gemini(err),
    'kimi': lambda out, err: _kimi(err),
}


# ---------------------------------------------------------------- the rule

def _decide(status: int | None, text: str, label: str | None) -> tuple[str, str | None]:
    """``(class, kind)`` from an HTTP status (if known), the error text and a CLI label."""
    if (label == 'billing_error') or _BILLING.search(text):
        return AUTH_ERROR, 'billing'
    if label in CLAUDE_AUTH_LABELS or label == 'auth':
        return AUTH_ERROR, 'auth'
    if status is not None:
        if status == 402:                   # Payment Required: the account cannot be served
            return AUTH_ERROR, 'billing'
        if status in (401, 403):
            if _PROXYISH.search(text) and not _AUTH.search(text):
                return OTHER, None          # our proxy refusing a host is not the key
            return AUTH_ERROR, 'auth'
        if status == 429:
            return PROVIDER_ERROR, 'rate_limit'
        if status in (503, 529):
            return PROVIDER_ERROR, 'overload'
        if status >= 500 or status in (408, 409):
            return PROVIDER_ERROR, 'server_error'
        if _AUTH.search(text):              # e.g. Gemini: 400 "API key not valid"
            return AUTH_ERROR, 'auth'
        return OTHER, None                  # e.g. 400 INVALID_ARGUMENT
    if label == 'rate_limit':
        return PROVIDER_ERROR, 'rate_limit'
    if label == 'server_error':
        return PROVIDER_ERROR, 'server_error'
    if label == 'network':                  # kimi provider.connection_error
        return PROVIDER_ERROR, 'network'
    if label == 'overload':                 # kimi provider.overloaded
        return PROVIDER_ERROR, 'overload'
    if label == 'provider_api':             # kimi provider.api_error (billing text was caught above)
        if _AUTH.search(text):
            return AUTH_ERROR, 'auth'
        return PROVIDER_ERROR, 'api_error'
    if _AUTH.search(text):
        return AUTH_ERROR, 'auth'
    if _RATE.search(text):
        return PROVIDER_ERROR, 'rate_limit'
    if _OVERLOAD.search(text):
        return PROVIDER_ERROR, 'overload'
    if _SERVER.search(text):
        return PROVIDER_ERROR, 'server_error'
    if _NETWORK.search(text):
        return PROVIDER_ERROR, 'network'
    return OTHER, None


def classify_exit(route: str | None, exit_code: int | None, stdout_tail='', stderr_tail='') -> dict:
    """Classify one CLI exit. Returns ``{exit_class, kind, status, source, signal}`` (``signal``:
    a short redacted snippet of the error text, or None); for Claude Code provider errors also
    ``cli_retry`` (:func:`claude_retry`). Never raises on any input."""
    out, err = _text(stdout_tail), _text(stderr_tail)
    rec = {'exit_class': OTHER, 'kind': None, 'status': None, 'source': 'exit_code', 'signal': None}
    if exit_code == 0:
        rec['exit_class'] = FINISHED_TURN
        return rec
    if not isinstance(exit_code, int) or isinstance(exit_code, bool) or exit_code >= 128:
        rec['kind'] = 'signal' if isinstance(exit_code, int) and exit_code >= 128 else None
        return rec
    if route == 'gemini' and exit_code == GEMINI_AUTH_EXIT:      # FatalAuthenticationError
        rec.update(exit_class=AUTH_ERROR, kind='auth', source='exit_code',
                   signal=_redact(_snippet(err[-TEXT_WINDOW:])) or None)
        return rec
    found = None
    try:
        parser = ROUTE_PARSERS.get(route or '')
        if parser is not None:
            found = parser(out, err)
            if found is not None:
                rec['source'] = f'{route}_record'
        if found is None:
            # Known routes: only stderr (their stdout is an event stream or the model's text, where
            # tool output could mention any status). Unknown routes: both streams.
            text = (err[-TEXT_WINDOW:] if parser is not None
                    else err[-TEXT_WINDOW:] + '\n' + out[-TEXT_WINDOW:]).strip()
            if text:
                found = (status_from_text(text), text, None)
                rec['source'] = 'text'
        if found is None:
            return rec
        status, text, label = found
        cls, kind = _decide(status, text, label)
        shown = _snippet(text) if rec['source'] == 'text' else text
        rec.update(exit_class=cls, kind=kind, status=status, signal=_redact(shown) or None)
        if route == 'claude' and cls == PROVIDER_ERROR:
            rec['cli_retry'] = claude_retry(out)
    except Exception as exc:  # noqa: BLE001 - classification must never break the session
        rec.update(exit_class=OTHER, kind=None, source='error', signal=type(exc).__name__)
    return rec

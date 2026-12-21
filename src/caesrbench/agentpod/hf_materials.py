"""evaluation Pods pull their large, non-secret material archives from Hugging Face.

Off by default. ``CAESRBENCH_AGENTPOD_HF_MATERIALS`` unset, empty, ``0`` or ``off``: nothing here runs,
every load, Pod spec and record is exactly as before. ``1`` (or ``on``): for a Pod of an enabled scope
(:data:`ENABLED_SCOPES`, for now only ``evaluation``: :func:`evaluate_common.start_offline_pod`), a
tree step whose archive key (``material_cache``, zstd) is listed in the local index is downloaded
by the Pod itself; everything else is pushed by the host exactly as before. Any failure of the Hugging
Face path falls back to the host push of that mount, so a run never fails because of Hugging Face.

Index v1.1: an entry may name a shared remote ``object`` (content-identical
trees of different tasks share one upload; the publisher guarantees identical extraction). The
controller trusts the index: the Pod verifies the stream against the entry's ``bytes``/``sha256``; the
local cache file is not compared and, for a listed key, not built up front (``material_cache.prepare
(skip_build=...)``); it is built only if the pull fails and the mount falls back to the host push.

Contract with the publishing tool: remote object ``<prefix>/<archive_key>.tar.zst`` in the
private dataset ``repo_id`` at commit ``revision``; the controller only reads the local index
(:func:`index_path`, ``{"version":1,"repo_id","repo_type":"dataset","revision","prefix",
"objects":{key:{"bytes","sha256"}}}``), never Hugging Face itself.

Phases (why the network is open only before submitted code can run). Today: ``egress-fw`` (iptables
in the Pod's network namespace) -> ``prep`` -> ``loader`` -> main container. With a planned pull
the Pod is built as ``prep`` -> ``loader`` -> ``egress-fw`` -> main (``podspec.build_agent_pod
(loader_before_firewall=True)``, preloaded firewall mode only): the loader (uid 1000, no
capabilities, only the materials volume, running only commands the host sends) can reach Hugging
Face; the rules are written after it has exited and before the main container (which runs submitted
code) starts. Init containers run one after another, and the main container starts only after the
last one succeeded, so a failed firewall still means no main container.

Token. Read in-process from the user's credential file (``routes.CREDENTIAL_FILE``, entry
``$CAESRBENCH_AGENTPOD_HF_TOKEN_ENTRY``, default ``HF_TOKEN``, no other entry). It reaches the Pod only
on the standard input of the ``kubectl exec`` that starts :data:`DOWNLOADER` in the loader container,
and lives only in that process's memory (and its detached child's): never in the Pod spec, any
environment, command arguments, files, logs or records. The downloader never prints headers.

Download (in the loader, :data:`DOWNLOADER`): detached (``setsid``); streams the object straight into
today's extraction command (``material_cache.extract_argv``) aimed at a staging directory on the
materials volume while computing SHA-256 on the stream; no archive copy is stored. Only after the byte
count and SHA-256 match and tar succeeded is the staging directory renamed onto the (empty) mount
directory; otherwise it is removed. Up to 3 attempts with short pauses; ``urllib`` first, ``curl`` as
fallback after a connection-level failure. ``Authorization`` is never sent after a redirect to another
host (urllib: unredirected header; curl: redirects followed by hand, the header only to the origin).
The controller follows it with short ``status`` queries, and on timeout
(``$CAESRBENCH_AGENTPOD_HF_PULL_TIMEOUT_SEC``, default 600, per mount) ends it (``abort``: process group
killed, staging removed) and pushes that mount from the host. No host load slot is held meanwhile.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from caesrbench import site_config

ENV_SWITCH = 'CAESRBENCH_AGENTPOD_HF_MATERIALS'
ENV_INDEX = 'CAESRBENCH_AGENTPOD_HF_MATERIALS_INDEX'
ENV_TOKEN_ENTRY = 'CAESRBENCH_AGENTPOD_HF_TOKEN_ENTRY'
ENV_TIMEOUT = 'CAESRBENCH_AGENTPOD_HF_PULL_TIMEOUT_SEC'
DEFAULT_TOKEN_ENTRY = 'HF_TOKEN'
DEFAULT_TIMEOUT_SEC = 600.0
OFF_VALUES = ('', '0', 'off')
ON_VALUES = ('1', 'on')
SCOPE_EVALUATION = 'evaluation'
SCOPE_DEVELOPMENT = 'development'
SCOPES = (SCOPE_EVALUATION, SCOPE_DEVELOPMENT)
ENABLED_SCOPES = frozenset({SCOPE_EVALUATION})     # development Pods: later, by adding the scope here
FORMAT = 'zstd'                                     # the contract's ``.tar.zst``
INDEX_VERSIONS = (1, 1.1, 1.2, '1', '1.1', '1.2')
CONTENT_KINDS = ('tar', 'tar-all', 'tree')          # material_cache.TREE_KINDS
ENV_DIGEST_TIMEOUT = 'CAESRBENCH_AGENTPOD_HF_DIGEST_TIMEOUT_SEC'
DEFAULT_DIGEST_TIMEOUT_SEC = 300.0
HF_HOST = 'huggingface.co'
STATUS_DIR = '/m/.hf'                               # on the materials volume; never mounted by the main container
BACKENDS = 'urllib,curl'
POLL_SEC = 3.0
START_TIMEOUT_SEC = 120.0
QUERY_TIMEOUT_SEC = 60.0
ABORT_TIMEOUT_SEC = 120.0
GRACE_SEC = 30.0                                    # controller waits this much past the downloader's own deadline
_RE_REPO = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*')
_RE_REV = re.compile(r'[0-9a-f]{40}')
_RE_PREFIX = re.compile(r'[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*')
_RE_KEY = re.compile(r'[0-9a-f]{40}')
_RE_SHA = re.compile(r'[0-9a-f]{64}')
_RE_OBJECT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}')
_WORKSPACE = site_config.WORKSPACE
_REPO_ROOT = Path(__file__).resolve().parents[3]
_SUBPATH = Path('.cache') / 'harbor' / 'agentpod' / 'hf-materials' / 'index.json'


class HfMaterialsError(ValueError):
    pass


def delivery() -> str:
    """How materials reach evaluation Pods: ``hf-loader`` (the switch is on and a cluster scheduler
    is behind the backend) or ``host-push`` (the controller host streams them in). Under the Docker
    backend always ``host-push``: the in-container loader that pulls with a token is never used there,
    so no token reaches any container."""
    return 'hf-loader' if enabled() else 'host-push'


def enabled() -> bool:
    raw = os.environ.get(ENV_SWITCH)
    if raw is None or raw.strip().lower() in OFF_VALUES:
        return False
    from caesrbench.agentpod.backend import scheduler_present
    if not scheduler_present():       # Docker backend: host push only (see delivery())
        if raw.strip().lower() not in ON_VALUES:
            raise HfMaterialsError(f'{ENV_SWITCH}={raw!r}: expected 1 or off')
        return False
    if raw.strip().lower() in ON_VALUES:
        return True
    raise HfMaterialsError(f'{ENV_SWITCH}={raw!r}: expected 1 or off')


def timeout_sec() -> float:
    raw = (os.environ.get(ENV_TIMEOUT) or '').strip()
    if not raw:
        return DEFAULT_TIMEOUT_SEC
    try:
        v = float(raw)
    except ValueError:
        raise HfMaterialsError(f'{ENV_TIMEOUT}={raw!r} is not a number') from None
    if not 1.0 <= v <= 7200.0:
        raise HfMaterialsError(f'{ENV_TIMEOUT}={raw!r} not within 1..7200 seconds')
    return v


def digest_timeout_sec() -> float:
    raw = (os.environ.get(ENV_DIGEST_TIMEOUT) or '').strip()
    if not raw:
        return DEFAULT_DIGEST_TIMEOUT_SEC
    try:
        v = float(raw)
    except ValueError:
        raise HfMaterialsError(f'{ENV_DIGEST_TIMEOUT}={raw!r} is not a number') from None
    if not 0.0 < v <= 7200.0:
        raise HfMaterialsError(f'{ENV_DIGEST_TIMEOUT}={raw!r} not within 0..7200 seconds')
    return v


def token_entry() -> str:
    raw = os.environ.get(ENV_TOKEN_ENTRY)
    entry = DEFAULT_TOKEN_ENTRY if raw is None or not raw.strip() else raw.strip()
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', entry):
        raise HfMaterialsError(f'{ENV_TOKEN_ENTRY}={raw!r} is not an entry name')
    return entry


def index_path() -> Path:
    raw = os.environ.get(ENV_INDEX)
    if raw is not None and raw.strip():
        return Path(raw)
    return (_WORKSPACE if _WORKSPACE.is_dir() else _REPO_ROOT) / _SUBPATH


def read_index(path: Path | None = None) -> dict:
    """The validated index (raises :class:`HfMaterialsError`). Version 1 or 1.1; an entry's optional
    ``object`` names the remote object (default: the archive key itself; v1.1: content-identical
    trees share one object), and ``bytes``/``sha256`` describe that remote object. v1.2 (the
    file may still say ``version: 1``): optional ``contents`` ``{"<kind>:<content digest>": {object,
    bytes, sha256}}`` (:mod:`hf_content`)."""
    path = Path(path or index_path())
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        raise HfMaterialsError('index missing') from None
    except (OSError, ValueError) as exc:
        raise HfMaterialsError(f'index unreadable ({type(exc).__name__})') from None
    if not isinstance(data, dict) or isinstance(data.get('version'), bool) \
            or data.get('version') not in INDEX_VERSIONS:
        raise HfMaterialsError('index version is not 1 or 1.1')
    if data.get('repo_type') != 'dataset':
        raise HfMaterialsError('index repo_type is not dataset')
    if not isinstance(data.get('repo_id'), str) or not _RE_REPO.fullmatch(data['repo_id']):
        raise HfMaterialsError('index repo_id malformed')
    if not isinstance(data.get('revision'), str) or not _RE_REV.fullmatch(data['revision']):
        raise HfMaterialsError('index revision is not a commit sha')
    if not isinstance(data.get('prefix'), str) or not _RE_PREFIX.fullmatch(data['prefix']) \
            or '..' in data['prefix'].split('/'):
        raise HfMaterialsError('index prefix malformed')
    objects = data.get('objects')
    if not isinstance(objects, dict):
        raise HfMaterialsError('index objects malformed')
    clean = {}
    for k, v in objects.items():
        if not (isinstance(k, str) and _RE_KEY.fullmatch(k) and isinstance(v, dict)
                and isinstance(v.get('bytes'), int) and not isinstance(v.get('bytes'), bool) and v['bytes'] > 0
                and isinstance(v.get('sha256'), str) and _RE_SHA.fullmatch(v['sha256'])):
            raise HfMaterialsError('index object entry malformed')
        obj = v.get('object', k)
        if not (isinstance(obj, str) and _RE_OBJECT.fullmatch(obj)):
            raise HfMaterialsError('index object name malformed')
        clean[k] = {'bytes': v['bytes'], 'sha256': v['sha256'], 'object': obj}
    contents = data.get('contents', {})
    if not isinstance(contents, dict):
        raise HfMaterialsError('index contents malformed')
    by_content = {}
    for ck, v in contents.items():
        kind, _, cd = ck.partition(':') if isinstance(ck, str) else ('', '', '')
        if not (kind in CONTENT_KINDS and _RE_SHA.fullmatch(cd) and isinstance(v, dict)
                and isinstance(v.get('bytes'), int) and not isinstance(v.get('bytes'), bool) and v['bytes'] > 0
                and isinstance(v.get('sha256'), str) and _RE_SHA.fullmatch(v['sha256'])
                and isinstance(v.get('object'), str) and _RE_OBJECT.fullmatch(v['object'])):
            raise HfMaterialsError('index contents entry malformed')
        by_content[ck] = {'bytes': v['bytes'], 'sha256': v['sha256'], 'object': v['object']}
    return {'repo_id': data['repo_id'], 'revision': data['revision'], 'prefix': data['prefix'], 'objects': clean,
            'contents': by_content}


class _Secret:
    """Holds the token; never shown by repr/str/format/json."""
    __slots__ = ('_v',)

    def __init__(self, v: str):
        self._v = v

    def reveal(self) -> str:
        return self._v

    def __repr__(self):
        return '<redacted>'

    __str__ = __repr__

    def __reduce__(self):
        raise TypeError('not picklable')


class HfPlan:
    """What one Pod may pull: index metadata, the archive keys listed in the index, the token."""

    def __init__(self, index: dict, hits: dict, token: str, timeout: float):
        self.repo_id, self.revision, self.prefix = index['repo_id'], index['revision'], index['prefix']
        self.hits = dict(hits)                 # archive key -> {'bytes', 'sha256', 'object'}
        self._token = _Secret(token)
        self.timeout = float(timeout)

    def object_of(self, key: str) -> str:
        return self.hits[key].get('object', key)

    def url(self, key: str) -> str:
        return (f'https://{HF_HOST}/datasets/{self.repo_id}/resolve/{self.revision}/{self.prefix}/'
                f'{self.object_of(key)}.tar.zst')

    def token_line(self) -> bytes:
        return (self._token.reveal() + '\n').encode()

    def matched(self, key: str) -> dict:
        """``{'matched_by', 'content_digest'?, 'object'?}`` for the step evidence (``material_source``)."""
        h = self.hits[key]
        out = {'matched_by': h.get('matched_by', 'key')}
        if h.get('content_digest'):
            out['content_digest'] = h['content_digest']
        if self.object_of(key) != key:
            out['object'] = self.object_of(key)
        return out

    def secret_value(self) -> str:
        """The token, for the evidence key scan (:func:`scan_for_token`) only."""
        return self._token.reveal()

    def evidence(self) -> dict:
        aliases = {k: self.object_of(k) for k in self.hits if self.object_of(k) != k}
        by_content = {k: h['content_digest'] for k, h in self.hits.items() if h.get('matched_by') == 'content'}
        return {'repo_id': self.repo_id, 'revision': self.revision, 'prefix': self.prefix,
                'keys': sorted(self.hits), **({'objects': aliases} if aliases else {}),
                'matched_by': {k: h.get('matched_by', 'key') for k, h in sorted(self.hits.items())},
                **({'content_digests': by_content} if by_content else {}),
                'timeout_sec': self.timeout}

    def __repr__(self):
        return f'HfPlan({self.evidence()!r})'


class PodContext:
    """Step 1 (before ``material_cache.prepare``): switch, scope, format, firewall mode, index and
    token all allow a pull. :meth:`skip_build` (called by ``prepare`` for every archived tree) looks the
    tree up -- by archive key in ``objects``, else by content digest in ``contents`` -- and keeps
    ``prepare`` from building archives the Pod will pull; :meth:`plan` (step 2) picks the Pod's archives
    from ``prepare``'s records and the lookups.

    Content lookup only when the key misses and ``contents`` is not empty; trees below the material
    cache's minimum never reach it (``prepare`` returns ``small`` first). The digest is cached
    (:class:`hf_content.DigestCache`, by kind and listing digest); a failure or the timeout
    (``$CAESRBENCH_AGENTPOD_HF_DIGEST_TIMEOUT_SEC``, default 300) is a miss with a reason."""

    def __init__(self, scope: str, index: dict, entry: str, token: str, log, digests=None):
        self.scope, self.index, self.entry, self._token, self.log = scope, index, entry, _Secret(token), log
        self.digests = digests
        self.lookups: dict = {}            # archive key -> hit record, or {'miss': reason}

    def lookup(self, info: dict) -> dict:
        key = info.get('key')
        if key in self.lookups:
            return self.lookups[key]
        if key in self.index['objects']:
            res = {**self.index['objects'][key], 'matched_by': 'key'}
        elif not self.index.get('contents'):
            res = {'miss': 'not in index'}
        elif info.get('kind') not in CONTENT_KINDS or not info.get('listing_digest'):
            res = {'miss': 'not a cached tree'}
        else:
            res = self._by_content(info)
        self.lookups[key] = res
        return res

    def _by_content(self, info: dict) -> dict:
        from caesrbench.agentpod import hf_content
        cache = self.digests if self.digests is not None else hf_content.DigestCache()
        t0 = time.monotonic()
        try:
            rec = cache.digest(Path(info['source']), info['kind'], info['listing_digest'],
                               deadline=t0 + digest_timeout_sec())
        except hf_content.DigestTimeout:
            return {'miss': 'content digest timeout', 'digest_seconds': round(time.monotonic() - t0, 1)}
        except Exception as exc:  # noqa: BLE001 - a failed digest only means no HF pull for this tree
            return {'miss': f'content digest failed ({type(exc).__name__})'}
        cd = rec['content_digest']
        ent = self.index['contents'].get(f'{info["kind"]}:{cd}')
        if ent is None:
            return {'miss': 'content not in index', 'content_digest': cd}
        return {**ent, 'matched_by': 'content', 'content_digest': cd,
                'digest_seconds': round(time.monotonic() - t0, 1), 'digest_cached': bool(rec.get('cached'))}

    def skip_build(self, info) -> bool:
        if not isinstance(info, dict):                       # bare archive key (older callers)
            info = {'key': info}
        return 'miss' not in self.lookup(info)

    def plan(self, prepared: list[dict]) -> HfPlan | None:
        hits, misses = {}, {}
        for r in prepared:
            key = r.get('key')
            if r.get('result') not in ('hit', 'built', 'waited', 'skipped_hf') or not key:
                continue
            res = self.lookups.get(key)
            if res is None:
                res = self.lookup(r)          # prepare records carry no listing digest: key lookup only
            if 'miss' in res:
                misses[key] = {k: v for k, v in res.items() if k in ('miss', 'content_digest', 'digest_seconds')}
            else:
                hits[key] = {k: v for k, v in res.items() if k in ('bytes', 'sha256', 'object', 'matched_by',
                                                                     'content_digest')}
        extra = {'misses': misses} if misses else {}
        if not hits:
            if self.log:
                self.log({'result': 'no_index_hit', 'scope': self.scope, **extra})
            return None
        plan = HfPlan(self.index, hits, self._token.reveal(), timeout_sec())
        if self.log:
            self.log({'result': 'planned', 'scope': self.scope, 'token_entry': self.entry, **plan.evidence(),
                      **extra})
        return plan

    def __repr__(self):
        return f'PodContext(scope={self.scope!r}, entry={self.entry!r})'


SECRET_REASON = 'hf_token_in_evidence'


def scan_for_token(root: Path, plan: HfPlan, *, since_epoch: float | None = None) -> dict:
    """Search the regular files under ``root`` (no symlinks followed; with ``since_epoch``, only
    files modified since then, minus 1 s) for the HF token of ``plan`` and redact hits in place
    (``trace.scan_and_redact``: ``[REDACTED]``). Returns counts and relative names only."""
    from caesrbench.agentpod import trace
    root = Path(root)
    secret = [plan.secret_value()]
    out: dict = {'files_scanned': 0, 'hits': 0, 'files': {}}
    if root.is_symlink() or not root.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            p = Path(dirpath) / name
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not os.path.isfile(p) or os.path.islink(p):
                continue
            if since_epoch is not None and st.st_mtime < since_epoch - 1:
                continue
            r = trace.scan_and_redact(p, secret)
            out['files_scanned'] += r['files_scanned']
            if r['files']:
                rel = p.relative_to(root).as_posix()
                out['files'][rel] = next(iter(r['files'].values()))
                out['hits'] += r['hits']
    return out


def plan_pod(prepared: list[dict], *, scope: str, fw_mode: str, log=None) -> HfPlan | None:
    """Both steps at once (for archives already prepared)."""
    ctx = pod_context(scope=scope, fw_mode=fw_mode, log=log)
    return None if ctx is None else ctx.plan(prepared)


def pod_context(*, scope: str, fw_mode: str, log=None) -> PodContext | None:
    """Step 1 of the decision for one Pod. Switch off or scope not enabled: ``None`` and nothing
    logged; any other ``None`` comes with one ``log`` record ``{'result': ...}``."""
    if not enabled():
        return None
    if scope not in SCOPES:
        raise HfMaterialsError(f'unknown material scope {scope!r}')
    if scope not in ENABLED_SCOPES:
        return None
    from caesrbench.agentpod import material_cache, podspec, routes

    def out(result, **kw):
        if log:
            log({'result': result, 'scope': scope, **kw})
        return None
    if material_cache.mode() != FORMAT:
        return out('compress_not_zstd')
    if fw_mode != podspec.FW_MODE_PRELOADED:
        return out('fw_mode_not_preloaded')
    try:
        index = read_index()
    except HfMaterialsError as exc:
        return out('index_unavailable', reason=str(exc)[:120])
    entry = token_entry()
    try:
        token = routes.read_api_key(routes.CREDENTIAL_FILE, entry)
    except routes.CredentialError:
        return out('token_missing', token_entry=entry)
    return PodContext(scope, index, entry, token, log)


# --------------------------------------------------------------------------- in-Pod downloader
# python3 -I -c DOWNLOADER MODE ...   (loader container, uid 1000)
#   start STATUS_DIR KEY URL BYTES SHA256 STAGE DEST EXTRACT_CMD TIMEOUT BACKENDS   (token: one stdin line)
#   status STATUS_DIR KEY
#   abort STATUS_DIR KEY STAGE
# Prints only fixed words and the status JSON (state, pid, attempts, bytes, seconds, reason, backend).
DOWNLOADER = r'''
import hashlib, json, os, shutil, signal, subprocess, sys, time
ATTEMPTS = 3
PAUSES = (2, 5)
CHUNK = 1 << 20
NET_TIMEOUT = 30

class Fail(Exception):
    def __init__(self, reason, retry=True, net=False):
        Exception.__init__(self, reason)
        self.reason, self.retry, self.net = reason, retry, net

def spath(sdir, key):
    return os.path.join(sdir, key + '.json')

def wstatus(sdir, key, **st):
    p = spath(sdir, key)
    with open(p + '.tmp', 'w') as f:
        json.dump(st, f)
    os.replace(p + '.tmp', p)

def rmtree(p):
    if os.path.lexists(p):
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            os.unlink(p)

def host_of(url):
    import urllib.parse
    return urllib.parse.urlsplit(url).hostname

def redirect_handler(origin_host, auth):
    import urllib.request, urllib.parse
    class R(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            u = urllib.parse.urlsplit(newurl)
            if u.scheme != 'https':
                raise Fail('redirect_refused', retry=False)
            new = urllib.request.HTTPRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)
            if new is not None:
                for k in [k for k in new.headers if k.lower() == 'authorization']:
                    del new.headers[k]
                for k in [k for k in new.unredirected_hdrs if k.lower() == 'authorization']:
                    del new.unredirected_hdrs[k]
                if u.hostname == origin_host:
                    new.add_unredirected_header('Authorization', auth)
            return new
    return R

def open_urllib(url, token):
    try:
        import ssl, urllib.request, urllib.error
    except Exception:
        raise Fail('no_backend', net=True)
    auth = 'Bearer ' + token
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), redirect_handler(host_of(url), auth))
    req = urllib.request.Request(url)
    req.add_unredirected_header('Authorization', auth)
    try:
        resp = opener.open(req, timeout=NET_TIMEOUT)
    except urllib.error.HTTPError as e:
        e.close()
        raise Fail('http_%d' % e.code, retry=(e.code >= 500 or e.code == 429))
    except Fail:
        raise
    except Exception as e:
        raise Fail('tls' if 'SSL' in type(e).__name__ or 'ssl' in str(getattr(e, 'reason', '')).lower()
                   else 'unreachable', net=True)
    return resp, resp.close

def _curl_probe(exe, url, header):
    args = [exe, '-sS', '-I', '-o', '/dev/null', '--proto', '=https', '--connect-timeout', str(NET_TIMEOUT),
            '--max-time', '120', '-w', '%{http_code} %{redirect_url}']
    if header:
        args += ['-H', '@-']
    p = subprocess.run(args + [url], input=(header or '').encode(), stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL)
    if p.returncode != 0:
        raise Fail('unreachable', net=True)
    code, _, loc = p.stdout.decode(errors='replace').strip().partition(' ')
    return int(code or 0), loc.strip()

def open_curl(url, token):
    import urllib.parse
    exe = shutil.which('curl')
    if not exe:
        raise Fail('no_backend', retry=False)
    origin = host_of(url)
    header = 'Authorization: Bearer %s\n' % token
    use = header
    for _ in range(6):
        if urllib.parse.urlsplit(url).scheme != 'https':
            raise Fail('redirect_refused', retry=False)
        code, loc = _curl_probe(exe, url, use)
        if code in (301, 302, 303, 307, 308) and loc:
            url = loc
            use = header if host_of(url) == origin else None
            continue
        if code != 200:
            raise Fail('http_%d' % code, retry=(code >= 500 or code == 429 or code == 0))
        break
    else:
        raise Fail('redirect_refused', retry=False)
    args = [exe, '-sS', '-f', '--proto', '=https', '--connect-timeout', str(NET_TIMEOUT)]
    if use:
        args += ['-H', '@-']
    p = subprocess.Popen(args + [url], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    p.stdin.write((use or '').encode())
    p.stdin.close()
    def finish():
        p.stdout.close()
        try:
            rc = p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
            rc = p.wait()
        return rc
    return p.stdout, finish

OPEN = {'urllib': open_urllib, 'curl': open_curl}

def attempt(backend, url, token, nbytes, sha, stage, extract_cmd, deadline):
    rmtree(stage)
    tar = subprocess.Popen(['sh', '-c', extract_cmd], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    h, n, ok = hashlib.sha256(), 0, False
    try:
        reader, finish = OPEN[backend](url, token)
        try:
            while True:
                if time.monotonic() > deadline:
                    raise Fail('timeout', retry=False)
                try:
                    b = reader.read(CHUNK)
                except Exception:
                    raise Fail('unreachable', net=True)
                if not b:
                    break
                n += len(b)
                if n > nbytes:
                    raise Fail('size_mismatch')
                h.update(b)
                try:
                    tar.stdin.write(b)
                except (BrokenPipeError, OSError):
                    raise Fail('extract_failed')
        finally:
            rc = finish()
        if backend == 'curl' and rc not in (0, None):
            raise Fail('http_error' if rc == 22 else 'unreachable', net=(rc != 22))
        if n != nbytes:
            raise Fail('size_mismatch')
        if h.hexdigest() != sha:
            raise Fail('hash_mismatch')
        try:
            tar.stdin.close()
        except OSError:
            pass
        if tar.wait() != 0:
            raise Fail('extract_failed')
        ok = True
        return n
    finally:
        if not ok:
            try:
                tar.kill()
            except OSError:
                pass
            try:
                tar.stdin.close()
            except OSError:
                pass
            tar.wait()
            rmtree(stage)

def install(stage, dest):
    if os.path.isdir(dest) and not os.path.islink(dest):
        if os.listdir(dest):
            raise Fail('dest_not_empty', retry=False)
        os.rmdir(dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.rename(stage, dest)

def run(sdir, key, url, nbytes, sha, stage, dest, extract_cmd, timeout, backends, token):
    t0 = time.monotonic()
    deadline = t0 + timeout
    order = [b for b in backends.split(',') if b in OPEN] or ['urllib']
    bi, n, last = 0, 0, None
    for k in range(1, ATTEMPTS + 1):
        backend = order[min(bi, len(order) - 1)]
        wstatus(sdir, key, state='running', pid=os.getpid(), attempts=k, backend=backend,
                seconds=round(time.monotonic() - t0, 2))
        try:
            n = attempt(backend, url, token, nbytes, sha, stage, extract_cmd, deadline)
            install(stage, dest)
            wstatus(sdir, key, state='ok', pid=os.getpid(), attempts=k, backend=backend, bytes=n,
                    seconds=round(time.monotonic() - t0, 2))
            return 0
        except Fail as e:
            last = e
        except Exception:
            last = Fail('internal')
        rmtree(stage)
        if not last.retry or k == ATTEMPTS:
            break
        if last.net and bi + 1 < len(order):
            bi += 1
        pause = PAUSES[min(k - 1, len(PAUSES) - 1)]
        if time.monotonic() + pause > deadline:
            last = Fail('timeout')
            break
        time.sleep(pause)
    wstatus(sdir, key, state='failed', pid=os.getpid(), attempts=k, backend=backend,
            reason=last.reason if last else 'internal', seconds=round(time.monotonic() - t0, 2))
    return 1

def start(argv):
    sdir, key, url, nbytes, sha, stage, dest, extract_cmd, timeout, backends = argv
    token = sys.stdin.readline().strip()
    if not token:
        print('NO_TOKEN')
        return 4
    os.makedirs(sdir, exist_ok=True)
    try:
        os.unlink(spath(sdir, key))
    except FileNotFoundError:
        pass
    r, w = os.pipe()
    pid = os.fork()
    if pid:
        os.close(w)
        ready = os.read(r, 1)
        print('STARTED' if ready == b'1' else 'START_FAILED', flush=True)
        return 0 if ready == b'1' else 5
    os.close(r)
    os.setsid()
    fd = os.open(os.devnull, os.O_RDWR)
    for i in (0, 1, 2):
        os.dup2(fd, i)
    try:
        wstatus(sdir, key, state='running', pid=os.getpid(), attempts=0)
        os.write(w, b'1')
        os.close(w)
        rc = run(sdir, key, url, int(nbytes), sha, stage, dest, extract_cmd, float(timeout), backends, token)
    except BaseException:
        rc = 6
        try:
            wstatus(sdir, key, state='failed', pid=os.getpid(), attempts=0, reason='internal')
        except Exception:
            pass
    os._exit(rc)

def read_status(sdir, key):
    try:
        with open(spath(sdir, key)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {'state': 'missing'}

def alive(pid):
    try:
        with open('/proc/%d/stat' % pid) as f:
            return f.read().rsplit(')', 1)[1].split()[0] != 'Z'
    except (OSError, IndexError):
        return False

def abort(argv):
    sdir, key, stage = argv
    st = read_status(sdir, key)
    pid = st.get('pid')
    if st.get('state') == 'running' and isinstance(pid, int) and pid > 1:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        for _ in range(40):
            if not alive(pid):
                break
            time.sleep(0.25)
        else:
            print('ALIVE')
            return 9
    st = read_status(sdir, key)
    if st.get('state') == 'ok':
        print('OK_ALREADY')
        return 0
    rmtree(stage)
    print('ABORTED')
    return 0

def main(argv):
    if argv[:1] == ['start'] and len(argv) == 11:
        return start(argv[1:])
    if argv[:1] == ['status'] and len(argv) == 3:
        print(json.dumps(read_status(*argv[1:])))
        return 0
    if argv[:1] == ['abort'] and len(argv) == 4:
        return abort(argv[1:])
    print('USAGE')
    return 2

if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
'''

STATUS_FIELDS = ('state', 'attempts', 'bytes', 'seconds', 'reason', 'backend')


def _status(kube, pod: str, key: str, container: str) -> dict | None:
    from caesrbench.agentpod.backend_common import KubeError
    try:
        out = kube.exec(pod, ['python3', '-I', '-c', DOWNLOADER, 'status', STATUS_DIR, key],
                        container=container, timeout=QUERY_TIMEOUT_SEC)
    except KubeError:
        return None
    if out.returncode != 0:
        return None
    try:
        st = json.loads(out.stdout.decode(errors='replace').strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None
    return st if isinstance(st, dict) else None


def _abort(kube, pod: str, key: str, stage: str, container: str) -> str:
    from caesrbench.agentpod.backend_common import KubeError
    last = 'abort_failed'
    for _ in range(3):
        try:
            out = kube.exec(pod, ['python3', '-I', '-c', DOWNLOADER, 'abort', STATUS_DIR, key, stage],
                            container=container, timeout=ABORT_TIMEOUT_SEC)
        except KubeError:
            continue
        text = out.stdout.decode(errors='replace')
        if out.returncode in (126, 127):          # no python3 in the loader: no downloader can be running
            return 'aborted'
        if out.returncode == 0 and 'OK_ALREADY' in text:
            return 'ok_already'
        if out.returncode == 0 and 'ABORTED' in text:
            return 'aborted'
        last = 'alive' if 'ALIVE' in text else 'abort_failed'
    return last


def pull(kube, pod: str, plan: HfPlan, *, key: str, mount_dest: str, tree_argv: list[str], container: str,
         sleep=None, clock=None) -> dict:
    """Download one archive in the Pod (detached) and follow it. Returns
    ``{'ok': bool, 'reason', 'attempts', 'bytes', 'seconds'}`` (no response bodies, no token).
    Raises ``KubeError`` only when a failed download could not be confirmed stopped (the host push
    must not race it)."""
    from caesrbench.agentpod import material_cache
    from caesrbench.agentpod.backend import scheduler_present
    from caesrbench.agentpod.backend_common import KubeError
    if not scheduler_present(kube):
        raise HfMaterialsError('the in-container Hugging Face loader is not used under the Docker backend '
                               '(no token may reach a container); materials are pushed by the host')
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    t0 = clock()
    want = plan.hits[key]
    stage = f'{STATUS_DIR}/stage-{key}'
    stage_argv = [tree_argv[0], tree_argv[1], tree_argv[2].replace(f'"{mount_dest}"', f'"{stage}"')]
    if stage_argv == tree_argv:
        raise ValueError(f'tree command does not name {mount_dest}')
    extract_cmd = material_cache.extract_argv(stage_argv, FORMAT)[2]

    def result(ok, reason, st=None):
        st = st or {}
        return {'ok': ok, 'reason': reason, 'attempts': st.get('attempts'), 'bytes': st.get('bytes'),
                'backend': st.get('backend'), 'seconds': round(clock() - t0, 2)}
    argv = ['python3', '-I', '-c', DOWNLOADER, 'start', STATUS_DIR, key, plan.url(key), str(want['bytes']),
            want['sha256'], stage, mount_dest, extract_cmd, str(int(plan.timeout)), BACKENDS]
    try:
        out = kube.exec(pod, argv, stdin=plan.token_line(), container=container, timeout=START_TIMEOUT_SEC)
    except KubeError:
        out = None
    if out is None or out.returncode != 0 or b'STARTED' not in out.stdout:
        rc = None if out is None else out.returncode
        reason = 'no_python' if rc in (126, 127) else 'start_failed'
        done = _abort(kube, pod, key, stage, container)       # it may have started after all
        if done == 'ok_already':
            return result(True, None, _status(kube, pod, key, container) or {})
        if done != 'aborted':
            raise KubeError(f'HF download of {key} in {pod} could not be confirmed stopped ({done})')
        return result(False, reason)
    deadline = t0 + plan.timeout + GRACE_SEC
    st: dict = {}
    while True:
        sleep(POLL_SEC)
        got = _status(kube, pod, key, container)
        if got is not None:
            st = got
        if st.get('state') == 'ok':
            return result(True, None, st)
        if st.get('state') == 'failed':
            reason = str(st.get('reason') or 'failed')[:40]
            break
        if clock() >= deadline:
            reason = 'timeout'
            break
    done = _abort(kube, pod, key, stage, container)
    if done == 'ok_already':
        return result(True, None, _status(kube, pod, key, container) or st)
    if done != 'aborted':
        raise KubeError(f'HF download of {key} in {pod} could not be stopped ({done})')
    return result(False, reason, st)

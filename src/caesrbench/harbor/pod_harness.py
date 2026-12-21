"""In-Pod Claude Code harness (kind claude-pod-v1); pilot, selected explicitly.

The Claude Code CLI runs inside the development Pod's gVisor guest with its
native tools, as one ordinary `exec` of the existing DevelopmentController.
The route API key enters the Pod for this harness only: it travels on exec stdin (never argv), lands in a 0600 file that
the guest wrapper reads and unlinks, and is never written to host evidence.
Guest egress is the configurable host allowlist in the outer proxy (HTTPS
CONNECT on 443 only; everything else refused and audited). Deadline,
submission, acceptance and cleanup stay exactly with the host controller.
The existing claude-native-mcp-v1 harness is unchanged and remains the default.
"""
from __future__ import annotations
import asyncio
import base64
import hashlib
import json
from pathlib import Path
import time

from .schema import ContractError, canonical_bytes

KIND = 'claude-pod-v1'
DEFAULT_ALLOWED_HOSTS = ('api.anthropic.com', 'pypi.org', 'files.pythonhosted.org')
GUEST_DIR = '/opt/caesrbench-agent'
GUEST_CLI = GUEST_DIR + '/claude'
GUEST_WRAPPER = GUEST_DIR + '/run_agent.py'
GUEST_BIN = GUEST_DIR + '/bin'
GUEST_STATE = '/work/.agent-harness'
OUTER_STATE = '/workspace/session/work/.agent-harness'
WRAPPER_SOURCE = Path(__file__).with_name('pod_agent_guest.py')
MAX_ROUNDS = 8
HELPERS = {
    'caesrbench-time': "#!/usr/bin/python3\nimport sys\nsys.path.insert(0,'/opt/caesrbench-agent')\nimport run_agent\nsys.exit(run_agent.main(['run_agent','--time']))\n",
    'caesrbench-submit': "#!/usr/bin/python3\nimport sys\nsys.path.insert(0,'/opt/caesrbench-agent')\nimport run_agent\nsys.exit(run_agent.main(['run_agent','--submit']))\n",
}

WRITE = ("import os,sys\np,mode=sys.argv[1],int(sys.argv[2],8)\nos.makedirs(os.path.dirname(p),mode=0o700,exist_ok=True)\n"
         "fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,mode);os.fchmod(fd,mode)\n"
         "data=memoryview(sys.stdin.buffer.read());n=0\n"
         "while n<len(data):n+=os.write(fd,data[n:])\nos.close(fd);print(n)")
LIST = ("import json,os,sys\nr=sys.argv[1];out={}\n"
        "for n in sorted(os.listdir(r)) if os.path.isdir(r) else []:\n"
        " p=os.path.join(r,n)\n"
        " if os.path.isfile(p) and not os.path.islink(p):out[n]=os.path.getsize(p)\n"
        "print(json.dumps(out))")
READ = ("import base64,sys\nwith open(sys.argv[1],'rb') as f:\n f.seek(int(sys.argv[2]));sys.stdout.write(base64.b64encode(f.read(int(sys.argv[3]))).decode())")
ABSENT = "import os,sys\np=sys.argv[1]\nif os.path.exists(p):os.unlink(p);print('removed')\nelse:print('absent')"


def agent_preface(*, allowed_hosts, deadline_utc, seconds):
    pip = 'pypi.org' in allowed_hosts and 'files.pythonhosted.org' in allowed_hosts
    network = ('Network: only ' + ', '.join(allowed_hosts) + ' are reachable (HTTPS); everything else is blocked. '
               + ('`pip install --user <package>` works through PyPI; installed packages go under /work/.local and count '
                  'against the workspace limit. ' if pip else 'Package indexes are unavailable. '))
    return ('You are working directly inside the isolated task workspace (current directory /work) with your normal '
            'Claude Code tools (shell, file read/edit/write, search). Start by reading /public/TASK.md and follow it exactly. '
            + network +
            f'Time: the development budget is {seconds:g} seconds with a fixed deadline ({deadline_utc}); run `caesrbench-time` '
            'any time for the remaining seconds. Reminders arrive every 20 minutes and at 10 minutes remaining; retries and '
            'context compaction never extend the deadline. Submission: when your outputs are in place as TASK.md requires, run '
            '`caesrbench-submit`. That ends this session; the harness then stops all processes, freezes and validates the '
            'submission. If it is rejected while time remains you are resumed with the reason. A prose summary is not a '
            'submission. Do not modify /work/.agent-harness.')


def _contains(data, key):
    return key in data


def _jsonable(value, depth=0):
    """Best-effort JSON form for a receipt that failed canonical serialization."""
    import math
    if depth > 32:
        return repr(value)[:200]
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode('utf-8', 'replace')
    if isinstance(value, dict):
        return {str(k): _jsonable(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v, depth + 1) for v in value]
    return repr(value)[:1000]


def receipt_bytes(build):
    """Serialize a harness receipt; never raise. A failure is recorded in the receipt."""
    try:
        receipt = build()
    except Exception as exc:
        receipt = dict(schema='harbor-pod-cli-v1', kind=KIND,
                       receipt_build_error=type(exc).__name__ + ': ' + str(exc)[:500])
    try:
        return receipt, canonical_bytes(receipt) + b'\n'
    except Exception as exc:
        try:
            fallback = _jsonable(receipt)
            fallback['receipt_serialization_error'] = type(exc).__name__ + ': ' + str(exc)[:500]
            return fallback, canonical_bytes(fallback) + b'\n'
        except Exception as final:
            minimal = dict(schema='harbor-pod-cli-v1', kind=KIND,
                           receipt_serialization_error=type(final).__name__ + ': ' + str(final)[:500])
            return minimal, canonical_bytes(minimal) + b'\n'


class ClaudePodHarness:
    def __init__(self, *, binary, executable_sha256, model='claude-opus-5-5', route='claude', allow_live=False,
                 credential_file=None, allowed_hosts=DEFAULT_ALLOWED_HOSTS, credential_key='ANTHROPIC_API_KEY',
                 pilot_seconds=None):
        if route != 'claude':
            raise ContractError('Explicit claude route required')
        if not model or model.startswith('-') or len(model) > 200:
            raise ContractError('Explicit Claude model required')
        from caesrbench.runtime.development_proxy import allowlist_entry
        hosts = tuple(allowed_hosts)
        if (not hosts or len(hosts) > 16 or len(set(hosts)) != len(hosts) or not all(allowlist_entry(h) for h in hosts)
                or 'api.anthropic.com' not in hosts):
            raise ContractError('Explicit guest egress allowlist including the model API host required')
        if credential_key != 'ANTHROPIC_API_KEY':
            raise ContractError('Claude route uses the ANTHROPIC_API_KEY entry')
        # Pilot/test runs may use a shorter agent budget than the sealed 3600 s
        # development stage; the controller deadline itself is never changed.
        if pilot_seconds is not None and (type(pilot_seconds) is not int or not 300 <= pilot_seconds <= 3600):
            raise ContractError('pilot_seconds must be an integer in [300, 3600]')
        self.pilot_seconds = pilot_seconds
        self.binary = Path(binary).absolute(); self.executable_sha256 = executable_sha256
        self.model = model; self.route = route; self.allow_live = allow_live
        self.allowed_hosts = hosts; self.credential_key = credential_key
        from .native_api_auth import credential_path
        self.credential_file = credential_path(credential_file)
        self.last_receipt = None
        self._prepared = None

    def wrapper_sha256(self):
        return hashlib.sha256(WRAPPER_SOURCE.read_bytes()).hexdigest()

    def identity(self):
        if hashlib.sha256(self.binary.read_bytes()).hexdigest() != self.executable_sha256:
            raise ContractError('Pod CLI executable identity changed')
        from .pod_agent_guest import DISALLOWED_TOOLS
        return dict(kind=KIND, route=self.route, model=self.model, executable_sha256=self.executable_sha256,
                    model_calls_allowed=True, placement='development-pod-gvisor-guest', tools='claude-code-native',
                    disallowed_tools=list(DISALLOWED_TOOLS), permission_prompts='disabled',
                    allowed_hosts=list(self.allowed_hosts), egress='outer-proxy-https-connect-443-allowlist',
                    wrapper_sha256=self.wrapper_sha256(), authentication_source='explicit_api_key_yaml',
                    credential_file=None if self.credential_file is None else str(self.credential_file),
                    credential_entry=self.credential_key, key_delivery='exec-stdin-0600-file-unlinked-by-guest',
                    agent_seconds=self.pilot_seconds if self.pilot_seconds is not None else 'controller_development_seconds')

    @staticmethod
    def _sandbox(controller):
        from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
        sandbox = getattr(getattr(controller.backend, 'transport', None), 'sandbox', None)
        if not isinstance(sandbox, KubernetesSandbox):
            raise ContractError('In-Pod harness requires the native Kubernetes development sandbox')
        return sandbox

    def _key(self):
        from .native_api_auth import provider_credentials
        key, endpoint = provider_credentials(self.credential_file, 'anthropic', key_name=self.credential_key)
        if endpoint is not None:
            raise ContractError('In-Pod pilot supports only the default model API host')
        if not key or '\n' in key:
            raise ContractError('Selected route key is unusable')
        return key

    async def prepare_pod(self, controller, *, timeout=900):
        """Before the development clock: CLI, wrapper and egress allowlist."""
        if self.allow_live is not True:
            raise ContractError('Model calls require explicit live authorization')
        self.identity()
        sandbox = self._sandbox(controller)
        started = time.monotonic()
        async with asyncio.timeout(timeout):
            cli = await sandbox.install_guest_binary(self.binary, self.executable_sha256, GUEST_CLI)
            files = {GUEST_WRAPPER: (WRAPPER_SOURCE.read_bytes(), '644'),
                     **{GUEST_BIN + '/' + n: (s.encode(), '755') for n, s in HELPERS.items()}}
            installed = {}
            for guest, (data, mode) in files.items():
                n = await sandbox.trusted_exec(['/usr/bin/python3', '-c', WRITE, sandbox.rootfs_path + guest, mode], data, timeout=60)
                if int(n) != len(data):
                    raise ContractError('Guest harness file write unconfirmed')
                installed[guest] = hashlib.sha256(data).hexdigest()
            egress = await sandbox.provision_model_egress(list(self.allowed_hosts), tools=True)
        self._prepared = dict(cli=dict(sha256=cli['sha256'], bytes=cli['bytes'], guest_path=GUEST_CLI,
                                       libraries=sorted(cli['libraries'])),
                              harness_files=installed, egress=egress, prepare_seconds=time.monotonic() - started)
        return self._prepared

    async def _write(self, sandbox, path, data, mode='600', timeout=60):
        n = await sandbox.trusted_exec(['/usr/bin/python3', '-c', WRITE, path, mode], data, timeout=timeout)
        if int(n) != len(data):
            raise ContractError('Harness state write unconfirmed')

    async def _read_state(self, sandbox, destination, *, limit=512 * 1024**2):
        names = json.loads(await sandbox.trusted_exec(['/usr/bin/python3', '-c', LIST, OUTER_STATE], timeout=60))
        if sum(names.values()) > limit:
            raise ContractError('Harness state exceeds collection protection')
        destination.mkdir(parents=True, exist_ok=True, mode=0o700)
        files = {}
        for name, size in names.items():
            if name in ('key',) or name.endswith('.tmp'):
                continue
            chunks = []
            offset = 0
            while offset < size:
                raw = await sandbox.trusted_exec(['/usr/bin/python3', '-c', READ, OUTER_STATE + '/' + name, str(offset), str(1024**2)],
                                                 timeout=60, output_limit=2 * 1024**2)
                block = base64.b64decode(raw, validate=True)
                if not block:
                    break
                chunks.append(block); offset += len(block)
            files[name] = b''.join(chunks)
        return files

    async def run(self, controller, instruction, root, initial):
        if self.allow_live is not True:
            raise ContractError('Model calls require explicit live authorization')
        if self._prepared is None:
            raise ContractError('In-Pod harness was not prepared before the development clock')
        sandbox = self._sandbox(controller)
        root = Path(root); root.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = self._key()
        started = time.monotonic(); rounds = []; failure = None; key_scan = None
        seconds = controller.job.development_seconds
        budget = controller.remaining()
        if self.pilot_seconds is not None:
            seconds = self.pilot_seconds
            budget = min(budget, self.pilot_seconds)
        agent_deadline = started + budget
        deadline_epoch = time.time() + budget
        import datetime
        deadline_utc = datetime.datetime.fromtimestamp(deadline_epoch, datetime.timezone.utc).isoformat(timespec='seconds')
        def remaining():
            return min(controller.remaining(), agent_deadline - time.monotonic())
        text = (agent_preface(allowed_hosts=self.allowed_hosts, deadline_utc=deadline_utc, seconds=seconds)
                + '\n\nOriginal task instruction (its tool names refer to the remote harness: exec = your shell, '
                  'read_image = your image/file reading, get_time = caesrbench-time, submit = caesrbench-submit):\n'
                + instruction)
        session_id = None; no_marker_resumes = 0
        try:
            for number in range(1, MAX_ROUNDS + 1):
                if remaining() <= 15:
                    break
                await self._write(sandbox, OUTER_STATE + '/key', key.encode())
                await self._write(sandbox, OUTER_STATE + '/prompt-%d' % number, text.encode())
                config = dict(round=number, deadline_epoch=deadline_epoch, total_seconds=seconds, model=self.model,
                              cli=GUEST_CLI, bin_dir=GUEST_BIN, session_id=session_id)
                argv = ['/usr/bin/python3', GUEST_WRAPPER, json.dumps(config)]
                await controller.call('exec', {'argv': argv, 'seconds': max(.001, remaining())})
                leftover = (await sandbox.trusted_exec(['/usr/bin/python3', '-c', ABSENT, OUTER_STATE + '/key'], timeout=30)).decode().strip()
                status_raw = await sandbox.trusted_exec(['/usr/bin/python3', '-c', READ, OUTER_STATE + '/status-%d.json' % number, '0', str(1024**2)], timeout=30)
                status = json.loads(base64.b64decode(status_raw, validate=True))
                status['key_file_after_exec'] = leftover
                rounds.append(status)
                session_id = status.get('session_id') or session_id
                if status.get('submit_requested'):
                    if remaining() <= 0:
                        status['submission'] = 'refused_after_agent_deadline'
                        break
                    content = await controller.call('submit', {})
                    if controller.accepted_event.is_set():
                        status['submission'] = 'accepted'
                        break
                    reason = ' '.join(c.get('text', '') for c in content if isinstance(c, dict))[:4000]
                    status['submission'] = 'rejected'
                    text = ('Your submission was rejected by the task validator: ' + reason
                            + ' Repair it and run caesrbench-submit again before the unchanged deadline.')
                    continue
                if no_marker_resumes >= 1 or status.get('status') == 'deadline':
                    break
                no_marker_resumes += 1
                text = ('No submission was recorded: your session ended without running caesrbench-submit. Continue the '
                        'task if needed, then run caesrbench-submit before the unchanged deadline. Run caesrbench-time for '
                        'the remaining seconds.')
        except BaseException as exc:
            failure = type(exc).__name__
            raise
        finally:
            evidence = {}
            try:
                if not sandbox.closed and sandbox.clean:
                    files = await asyncio.wait_for(self._read_state(sandbox, root / 'pod-agent'), 300)
                    records = root / 'pod-records'
                    receipts = await asyncio.wait_for(sandbox.collect_development_records(records), 300)
                    evidence['records'] = receipts
                    key_scan = self._scan_and_store(key, files, root / 'pod-agent', records, controller.root / 'accepted')
                    evidence['harness_files'] = {n: dict(bytes=len(d), sha256=hashlib.sha256(d).hexdigest()) for n, d in files.items()}
                else:
                    evidence['collection'] = 'sandbox_unavailable'
            except Exception as exc:
                evidence['collection_error'] = type(exc).__name__
            del key
            # Never let the receipt itself discard an accepted artifact's path to the
            # judge: build/serialize failures are recorded inside harness.json.
            self.last_receipt, data = receipt_bytes(lambda: self._receipt(rounds, evidence, key_scan, failure, started, root))
            try:
                (root / 'harness.json').write_bytes(data)
            except OSError as exc:
                self.last_receipt = dict(self.last_receipt, receipt_write_error=type(exc).__name__)
        if key_scan is None or key_scan['found']:
            raise ContractError('Route key scan failed or the key appeared in transcript/records/accepted artifact')

    def _scan_and_store(self, key, files, destination, records, accepted):
        needle = key.encode(); found = []
        for name, data in files.items():
            if _contains(data, needle):
                found.append('pod-agent/' + name)
                data = data.replace(needle, b'[REDACTED-ROUTE-KEY]')
            target = destination / name
            target.write_bytes(data)
            target.chmod(0o600)
        for base, label in ((records, 'pod-records'), (accepted, 'accepted')):
            if not base.exists():
                continue
            for path in base.rglob('*'):
                if path.is_file() and not path.is_symlink():
                    data = path.read_bytes()
                    if _contains(data, needle):
                        found.append(label + '/' + str(path.relative_to(base)))
                        if label == 'pod-records':
                            path.write_bytes(data.replace(needle, b'[REDACTED-ROUTE-KEY]'))
        return dict(found=bool(found), locations=found, scanned=['pod-agent', 'pod-records', 'accepted'])

    def _receipt(self, rounds, evidence, key_scan, failure, started, root):
        from .native_usage import NativeUsage
        usage = NativeUsage(); init = None
        for path in sorted((root / 'pod-agent').glob('transcript-*.jsonl')) if (root / 'pod-agent').exists() else []:
            for line in path.read_bytes().splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    usage.observe(event)
                    if event.get('type') == 'system' and event.get('subtype') == 'init' and init is None:
                        init = dict(model=event.get('model'), tools=event.get('tools'))
        audit = root / 'pod-records/network.jsonl'
        network = dict(allowed=0, denied=0, hosts={})
        if audit.exists():
            for line in audit.read_text().splitlines():
                row = json.loads(line)
                verdict = 'allowed' if row.get('status') == 'allowed' else 'denied'
                network[verdict] += 1
                host = str(row.get('host')) + ':' + verdict
                network['hosts'][host] = network['hosts'].get(host, 0) + 1
        return dict(schema='harbor-pod-cli-v1', kind=KIND, route=self.route, model=self.model,
                    executable_sha256=self.executable_sha256, allowed_hosts=list(self.allowed_hosts),
                    prepared=self._prepared, rounds=rounds, failure=failure, observed_init=init,
                    elapsed_seconds=time.monotonic() - started, usage=usage.receipt(), network=network,
                    key_scan=key_scan, evidence=evidence, agent_seconds=self.pilot_seconds,
                    authentication=dict(source='explicit_api_key_yaml', credential_file=str(self.credential_file),
                                        credential_entry=self.credential_key, key_material_recorded=False))

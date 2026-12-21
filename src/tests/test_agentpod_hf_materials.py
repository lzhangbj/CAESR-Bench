"""evaluation Pods pull large material archives from Hugging Face (``hf_materials``),
behind ``CAESRBENCH_AGENTPOD_HF_MATERIALS`` (off by default). Model-free, no cluster, no network
beyond 127.0.0.1: a fake kube runs the loader commands (and the in-Pod downloader) locally with
``/m`` replaced by a temporary directory and the Hugging Face URL pointed at a local HTTP server
that serves the cached archive. The token is a fake value in a fake credential file."""
from __future__ import annotations

import asyncio
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from caesrbench.agentpod import environment
from caesrbench.agentpod import evaluate_common as ecm
from caesrbench.agentpod import hf_materials as hm
from caesrbench.agentpod import load_slots
from caesrbench.agentpod import material_cache as mc
from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import hf_content as hc
from caesrbench.agentpod import podspec, routes
from caesrbench.agentpod.backend_common import ExecOutput
from caesrbench.agentpod.runtime_layout import Mount, Source

TMP = os.environ.get('TMPDIR') or None
HAVE_ZSTD = shutil.which('zstd') is not None
TOKEN = 'hf_FAKEs39bTOKEN' + hashlib.sha256(os.urandom(8)).hexdigest()[:20]
REPO = 'example-org/agentpod-materials'
REV = 'a' * 40


def make_tree(root: Path, n: int = 30) -> Path:
    root.mkdir(parents=True)
    for i in range(n):
        sub = root / f'pkg{i % 4}'
        sub.mkdir(exist_ok=True)
        (sub / f'f{i}.py').write_bytes(hashlib.sha256(str(i).encode()).digest() * (300 + i))
    os.symlink('pkg1', root / 'pkg-link')
    return root


def tree_state(root: Path) -> dict:
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = ('link', os.readlink(p))
            elif p.is_dir():
                out[rel] = ('dir',)
            else:
                out[rel] = ('file', hashlib.sha256(p.read_bytes()).hexdigest())
    return out


class Server:
    """Serves ``/datasets/<repo>/resolve/<rev>/<prefix>/<key>.tar.zst``. Modes: ok, corrupt,
    stall, 404. Records only whether the expected Authorization header arrived."""

    def __init__(self, blobs: dict):
        self.blobs, self.mode, self.auth_ok, self.requests = blobs, 'ok', [], 0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.requests += 1
                outer.auth_ok.append(self.headers.get('Authorization') == f'Bearer {TOKEN}')
                key = self.path.rsplit('/', 1)[-1].replace('.tar.zst', '')
                data = outer.blobs.get(key)
                if data is None or outer.mode == '404':
                    self.send_response(404)
                    self.end_headers()
                    return
                if outer.mode == 'corrupt':
                    data = bytes([data[0] ^ 1]) + data[1:]
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                if outer.mode == 'stall':
                    self.wfile.write(data[:100])
                    self.wfile.flush()
                    time.sleep(8)
                    return
                self.wfile.write(data)

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.httpd.daemon_threads = True
        self.base = f'http://127.0.0.1:{self.httpd.server_address[1]}'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeKube:
    """Loader commands run locally (``/m`` -> ``mroot``); the downloader's URL goes to ``server``."""

    def __init__(self, mroot: Path, server: Server | None, slot_state: dict):
        self.mroot, self.server, self.slot_state = mroot, server, slot_state
        self.calls: list = []            # (argv, stdin) of every command
        self.download_execs: list = []   # (mode, slot held?)
        self.streams: list = []          # argv of every host-pushed stream

    def _local(self, a: str) -> str:
        if a == '/m' or a.startswith('/m/'):
            a = str(self.mroot) + a[2:]
        a = a.replace('"/m/', f'"{self.mroot}/')
        if self.server and a.startswith(f'https://{hm.HF_HOST}/'):
            a = self.server.base + a[len(f'https://{hm.HF_HOST}'):]
        return a

    def exec_stream_in(self, pod, argv, writer, *, timeout, container=None):
        buf = io.BytesIO()
        writer(buf)
        self.calls.append((list(argv), None))
        self.streams.append(list(argv))
        script = argv[2].replace('"/m/', f'"{self.mroot}/')
        p = subprocess.run(['/bin/sh', '-c', script], input=buf.getvalue(), capture_output=True, timeout=120)
        return ExecOutput(p.returncode, p.stdout, p.stderr)

    def exec(self, pod, argv, *, stdin=None, container=None, timeout=None):
        self.calls.append((list(argv), stdin))
        if argv[:4] == ['python3', '-I', '-c', hm.DOWNLOADER]:
            self.download_execs.append((argv[4], bool(self.slot_state.get('held'))))
            local = [sys.executable, '-I', '-c', hm.DOWNLOADER] + [self._local(a) for a in argv[4:]]
            p = subprocess.run(local, input=stdin or b'', capture_output=True, timeout=timeout or 60)
            return ExecOutput(p.returncode, p.stdout, p.stderr)
        if 'LOADING' in argv[-1]:
            return ExecOutput(0, b'LOADING\n', b'')
        return ExecOutput(0, b'1\tbig\nMARKED\n', b'')

    def get_pod(self, name):
        return {'metadata': {'uid': 'uid-1'}, 'spec': {'nodeName': 'node-a'}}


class FakeEnv:
    def __init__(self, *, order_id, pod_spec, kube, ready_timeout_sec):
        self.pod_spec, self.kube = pod_spec, kube
        self.pod_name, self.pod_uid, self.pvc_uids = pod_spec['metadata']['name'], None, {}
        self.events = []

    def record_pvcs(self):
        pass

    async def stop(self, delete=True):
        pass

    async def start(self):
        self.pod_uid = 'uid-1'
        await self.before_ready(self)


@unittest.skipUnless(HAVE_ZSTD, 'zstd not on this host')
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=TMP, prefix='s39b-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cache = self.tmp / 'cache'
        self.cred = self.tmp / 'cred.yaml'
        self.cred.write_text(f'HF_TOKEN: {TOKEN}\nOTHER_TOKEN: other-value\n')
        self.index = self.tmp / 'index.json'
        env = {load_slots.ENV_DIR: str(self.tmp / 'slots'), mc.ENV_DIR: str(self.cache),
               mc.ENV_MIN_MIB: '0.05', mc.ENV_FLOOR_GIB: '0', mc.ENV_COMPRESS: 'zstd',
               hm.ENV_INDEX: str(self.index), hc.ENV_DIGESTS: str(self.tmp / 'digests.json')}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in (mc.ENV_LEVEL, mc.ENV_CAP_GIB, hm.ENV_SWITCH, hm.ENV_TOKEN_ENTRY, hm.ENV_TIMEOUT,
                  hm.ENV_DIGEST_TIMEOUT, podspec.FW_MODE_ENV):
            os.environ.pop(k, None)
        for obj, attr, value in ((routes, 'CREDENTIAL_FILE', self.cred), (hm, 'POLL_SEC', 0.1),
                                 (hm, 'GRACE_SEC', 1.0)):
            q = mock.patch.object(obj, attr, value)
            q.start()
            self.addCleanup(q.stop)
        mc._BUILT.clear()
        self.big = make_tree(self.tmp / 'src' / 'big')
        self.small = self.tmp / 'src' / 'small'
        self.small.mkdir()
        (self.small / 'a.txt').write_text('small')
        self.prepared = mc.prepare(self.mounts())
        assert [r['result'] for r in self.prepared] == ['built'], self.prepared
        mc._BUILT.clear()
        self.key = self.prepared[0]['key']
        self.blob = Path(self.prepared[0]['archive']).read_bytes()
        self.write_index()
        self.server = Server({self.key: self.blob})
        self.addCleanup(self.server.close)
        self.slot_state = {'held': False}
        real = mat.acquire_for_load
        state = self.slot_state

        class Tracked:
            def __init__(self, inner):
                self.inner = inner

            def __enter__(self):
                r = self.inner.__enter__()
                state['held'] = True
                return r

            def __exit__(self, *exc):
                state['held'] = False
                return self.inner.__exit__(*exc)
        q = mock.patch.object(mat, 'acquire_for_load', lambda *a, **k: Tracked(real(*a, **k)))
        q.start()
        self.addCleanup(q.stop)

    def write_index(self, sha=None, obj=None, version=1):
        entry = {'bytes': len(self.blob), 'sha256': sha or hashlib.sha256(self.blob).hexdigest()}
        if obj:
            entry['object'] = obj
        self.index.write_text(json.dumps({
            'version': version, 'repo_id': REPO, 'repo_type': 'dataset', 'revision': REV,
            'prefix': 'agentpod-materials/v1', 'objects': {self.key: entry}}))

    def mounts(self):
        return [Mount('big', '/opt/big', True, (Source('tree', self.big),)),
                Mount('small', '/opt/small', True, (Source('dir', self.small),))]

    def start(self, name='run', **kw):
        """``evaluate_common.start_offline_pod`` with fake kube/environment; returns
        (kube, spec, events, run_dir, mroot)."""
        run_dir = self.tmp / name
        run_dir.mkdir()
        mroot = run_dir / 'm'
        (mroot / 'big').mkdir(parents=True)
        (mroot / 'small').mkdir()
        kube = FakeKube(mroot, self.server, self.slot_state)
        ph = ecm.Phases(run_dir)
        with mock.patch.object(ecm, 'AgentPodEnvironment', FakeEnv), \
                mock.patch.object(mat, 'wait_loader_running', lambda *a, **k: None):
            asyncio.run(ecm.start_offline_pod(
                name=f'{podspec.NAME_PREFIX}t-{name}', order_id='o1', run_id='r1', mounts=self.mounts(),
                materials_size='1Gi', kube=kube, ph=ph, uids={}, start_timeout_sec=60, **kw))
        spec = json.loads((run_dir / f'{podspec.NAME_PREFIX}t-{name}.spec.json').read_text())
        events = [json.loads(l) for l in (run_dir / 'phases.jsonl').read_text().splitlines()]
        return kube, spec, events, run_dir, mroot

    @staticmethod
    def strip(events):
        import re
        drop = ('utc', 't', 'seconds', 'load_slot', 'pvcs', 'queue', 'name', 'pod', 'uid')
        return [re.sub(r'wb-ap-t-[a-z0-9]+', 'POD', json.dumps({k: v for k, v in e.items() if k not in drop},
                                                              sort_keys=True)) for e in events]

    @staticmethod
    def inits(spec):
        return [c['name'] for c in spec['spec']['initContainers']]

    def reference_tree(self):
        ref = self.tmp / 'ref'
        if ref.exists():
            return ref
        ref.mkdir()
        for m in self.mounts():
            for s in m.sources:
                buf = io.BytesIO()
                mc.writer_for('tree' if s.kind == 'tree' else 'tar', s.path)(buf)
                (ref / m.name).mkdir()
                subprocess.run(['tar', '-xf', '-', '-C', str(ref / m.name), '--no-same-owner'],
                               input=buf.getvalue(), check=True)
        return ref

    def assert_no_token_anywhere(self, kube, spec, run_dir, events):
        for argv, _ in kube.calls:
            for a in argv:
                self.assertNotIn(TOKEN, a)
        self.assertNotIn(TOKEN, json.dumps(spec))
        self.assertNotIn(TOKEN, json.dumps(events, default=str))
        for p in run_dir.rglob('*'):
            if p.is_file() and not p.is_symlink():
                self.assertNotIn(TOKEN.encode(), p.read_bytes(), str(p))
        for k in ('env', 'command', 'args'):
            for c in spec['spec']['initContainers'] + spec['spec']['containers']:
                self.assertNotIn(TOKEN, json.dumps(c.get(k)))


class SwitchOff(Base):
    def test_off_values_identical(self):
        k0, s0, e0, _, m0 = self.start('a')
        for i, value in enumerate(('', '0', 'off')):
            with mock.patch.dict(os.environ, {hm.ENV_SWITCH: value}):
                k, s, e, _, m = self.start(f'b{i}')
            self.assertEqual([c for c, _ in k.calls], [c for c, _ in k0.calls])
            self.assertEqual(json.dumps(s['spec'], sort_keys=True).replace('t-b%d' % i, 't-a'),
                             json.dumps(s0['spec'], sort_keys=True))
            self.assertEqual(self.strip(e), self.strip(e0))
        self.assertEqual(self.inits(s0), [podspec.FIREWALL_CONTAINER, podspec.PREP_CONTAINER,
                                          podspec.LOADER_CONTAINER])
        self.assertFalse(k0.download_execs)
        self.assertEqual(self.server.requests, 0)
        for ev in e0:
            self.assertNotEqual(ev['event'], 'hf_materials')
            self.assertNotIn('material_source', ev)
        self.assertEqual(tree_state(m0 / 'big'), tree_state(self.reference_tree() / 'big'))

    def test_default_build_unchanged(self):
        kw = dict(name='wb-ap-x', order_id='o', materials={'size': '1Gi', 'mounts': [('big', '/opt/big')]})
        self.assertEqual(podspec.build_agent_pod(**kw), podspec.build_agent_pod(**kw, loader_before_firewall=False))

    def test_unknown_value_refused(self):
        with mock.patch.dict(os.environ, {hm.ENV_SWITCH: 'yes'}):
            with self.assertRaises(hm.HfMaterialsError):
                hm.enabled()


class SwitchOn(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {hm.ENV_SWITCH: '1'})
        p.start()
        self.addCleanup(p.stop)

    def test_index_hit_pulls_from_hf_without_slot(self):
        kube, spec, events, run_dir, mroot = self.start()
        # no host stream for the big mount; the small one is pushed with the slot held
        streamed = kube.streams
        self.assertEqual(len(streamed), 1)
        self.assertIn('"/m/small"', streamed[0][2])
        self.assertEqual([m for m, _ in kube.download_execs][0], 'start')
        self.assertTrue(kube.download_execs)
        self.assertFalse(any(held for _, held in kube.download_execs))      # no slot during the download
        self.assertEqual(tree_state(mroot / 'big'), tree_state(self.reference_tree() / 'big'))
        self.assertEqual(tree_state(mroot / 'small'), tree_state(self.reference_tree() / 'small'))
        self.assertFalse((mroot / '.hf' / f'stage-{self.key}').exists())  # no staging, no archive left
        self.assertEqual([p.name for p in (mroot / '.hf').iterdir()], [f'{self.key}.json'])
        self.assertTrue(self.server.auth_ok and all(self.server.auth_ok))
        steps = json.loads((run_dir / f'{podspec.NAME_PREFIX}t-run.load.json').read_text())
        src = {s['source']: s.get('material_source') for s in steps if 'source' in s and 'kind' in s
               and s['kind'] in ('tree', 'tar')}
        self.assertEqual(src[str(self.big)]['source'], 'hf')
        self.assertEqual(src[str(self.big)]['bytes'], len(self.blob))
        self.assertEqual(src[str(self.big)]['attempts'], 1)
        self.assertEqual(src[str(self.small)], {'source': 'host'})
        planned = [e for e in events if e['event'] == 'hf_materials']
        self.assertEqual(planned[0]['result'], 'planned')
        self.assertEqual(planned[0]['keys'], [self.key])
        self.assert_no_token_anywhere(kube, spec, run_dir, events)
        # the token went only on the stdin of the start command
        with_stdin = [(c, s) for c, s in kube.calls if s]
        self.assertEqual(len(with_stdin), 1)
        self.assertEqual(with_stdin[0][0][4], 'start')
        self.assertEqual(with_stdin[0][1], (TOKEN + '\n').encode())

    def test_order_loader_before_firewall_before_main(self):
        _, spec, *_ = self.start()
        self.assertEqual(self.inits(spec), [podspec.PREP_CONTAINER, podspec.LOADER_CONTAINER,
                                            podspec.FIREWALL_CONTAINER])
        self.assertEqual(podspec.check_agent_pod(spec), [])
        fw = spec['spec']['initContainers'][-1]
        self.assertEqual(fw['env'][0], {'name': 'WB_EGRESS', 'value': ''})
        self.assertEqual(fw['command'], ['/bin/sh', '-c', podspec.FIREWALL_RULES_SCRIPT])
        self.assertEqual([c['name'] for c in spec['spec']['containers']], [podspec.MAIN_CONTAINER])
        bad = json.loads(json.dumps(spec))
        inits = bad['spec']['initContainers']
        inits[1], inits[2] = inits[2], inits[1]          # firewall before the loader but not first
        self.assertTrue(podspec.check_agent_pod(bad))
        with self.assertRaises(ValueError):
            podspec.build_agent_pod(name='wb-ap-x', order_id='o', loader_before_firewall=True,
                                    materials={'size': '1Gi', 'mounts': [('big', '/opt/big')]}, fw_mode='apt')

    def test_init_failure_reason_with_loader_first(self):
        def pod(*states):
            names = [podspec.PREP_CONTAINER, podspec.LOADER_CONTAINER, podspec.FIREWALL_CONTAINER]
            return {'spec': {'nodeName': 'n'}, 'status': {'initContainerStatuses': [
                {'name': n, 'state': s} for n, s in zip(names, states)]}}
        done = {'terminated': {'exitCode': 0}}
        waiting = {'waiting': {'reason': 'PodInitializing'}}
        self.assertIsNone(environment.init_failure_reason(pod(done, {'running': {}}, waiting)))
        self.assertIsNone(environment.init_failure_reason(pod(done, {'terminated': {'exitCode': 1}}, waiting)))
        self.assertIn('egress-fw failed', environment.init_failure_reason(
            pod(done, done, {'terminated': {'exitCode': 2, 'reason': 'Error'}})))

    def fallback(self, expect_reason):
        kube, spec, events, run_dir, mroot = self.start()
        steps = json.loads((run_dir / f'{podspec.NAME_PREFIX}t-run.load.json').read_text())
        big = [s for s in steps if s.get('kind') == 'tree'][0]
        self.assertEqual(big['material_source']['source'], 'hf_fallback_host')
        self.assertEqual(big['material_source']['reason'], expect_reason)
        streamed = kube.streams
        self.assertEqual(len(streamed), 2)                    # both mounts from the host
        self.assertEqual(tree_state(mroot / 'big'), tree_state(self.reference_tree() / 'big'))
        self.assertFalse((mroot / '.hf' / f'stage-{self.key}').exists())
        self.assert_no_token_anywhere(kube, spec, run_dir, events)
        return big, events

    def test_hash_mismatch_falls_back(self):
        self.server.mode = 'corrupt'
        big, _ = self.fallback('hash_mismatch')
        self.assertEqual(big['material_source']['hf_attempts'], 3)

    def test_http_404_falls_back_without_retry(self):
        self.server.mode = '404'
        big, _ = self.fallback('http_404')
        self.assertEqual(big['material_source']['hf_attempts'], 1)

    def test_timeout_falls_back(self):
        self.server.mode = 'stall'
        with mock.patch.dict(os.environ, {hm.ENV_TIMEOUT: '2'}):
            big, _ = self.fallback('timeout')

    def test_missing_token_entry_uses_host_push(self):
        self.cred.write_text('OTHER_TOKEN: other-value\n')
        kube, spec, events, run_dir, mroot = self.start()
        self.assertEqual([e['result'] for e in events if e['event'] == 'hf_materials'], ['token_missing'])
        self.assertEqual(self.inits(spec)[0], podspec.FIREWALL_CONTAINER)
        self.assertFalse(kube.download_execs)
        self.assertEqual(self.server.requests, 0)

    def test_token_entry_named_exactly(self):
        with mock.patch.dict(os.environ, {hm.ENV_TOKEN_ENTRY: 'MISSING_ENTRY'}):
            kube, spec, events, *_ = self.start()
        rec = [e for e in events if e['event'] == 'hf_materials'][0]
        self.assertEqual((rec['result'], rec['token_entry']), ('token_missing', 'MISSING_ENTRY'))
        self.assertFalse(kube.download_execs)

    def test_index_is_trusted_and_checked_in_the_pod(self):
        # v1.1: the controller does not compare the local cache file; a wrong index sha256 is caught
        # by the Pod's check on the stream and the mount falls back to the host push
        self.write_index(sha='0' * 64)
        big, events = self.fallback('hash_mismatch')
        self.assertEqual([e['result'] for e in events if e['event'] == 'hf_materials'], ['planned'])

    def test_key_not_in_index_not_pulled(self):
        self.index.write_text(json.dumps({**json.loads(self.index.read_text()), 'objects': {}}))
        kube, spec, events, *_ = self.start()
        self.assertEqual([e['result'] for e in events if e['event'] == 'hf_materials'], ['no_index_hit'])
        self.assertEqual(self.inits(spec)[0], podspec.FIREWALL_CONTAINER)
        self.assertFalse(kube.download_execs)

    def test_archive_not_built_up_front_for_index_hit(self):
        os.unlink(self.prepared[0]['archive'])
        kube, spec, events, run_dir, mroot = self.start()
        self.assertEqual([e['result'] for e in events if e['event'] == 'material_cache'], ['skipped_hf'])
        self.assertFalse(Path(self.prepared[0]['archive']).exists())     # never built
        self.assertEqual(tree_state(mroot / 'big'), tree_state(self.reference_tree() / 'big'))
        steps = json.loads((run_dir / f'{podspec.NAME_PREFIX}t-run.load.json').read_text())
        big = [s for s in steps if s.get('kind') == 'tree'][0]
        self.assertEqual(big['material_source']['source'], 'hf')
        self.assertEqual(big['compressed']['cache'], 'not_built')
        self.assert_no_token_anywhere(kube, spec, run_dir, events)

    def test_fallback_builds_archive_lazily(self):
        os.unlink(self.prepared[0]['archive'])
        self.server.mode = '404'
        big, events = self.fallback('http_404')
        self.assertEqual(big['material_source']['lazy_build']['result'], 'built')
        self.assertTrue(big['compressed']['used'])                      # pushed as the archive
        self.assertTrue(Path(self.prepared[0]['archive']).exists())

    def test_shared_object_alias(self):
        self.server.blobs = {'shared-runtime-0001': self.blob}           # only the shared object exists
        self.write_index(obj='shared-runtime-0001', version='1.1')
        kube, spec, events, run_dir, mroot = self.start()
        self.assertEqual(tree_state(mroot / 'big'), tree_state(self.reference_tree() / 'big'))
        steps = json.loads((run_dir / f'{podspec.NAME_PREFIX}t-run.load.json').read_text())
        big = [s for s in steps if s.get('kind') == 'tree'][0]
        self.assertEqual(big['material_source']['source'], 'hf')
        self.assertEqual(big['material_source']['object'], 'shared-runtime-0001')
        self.assertEqual(big['material_source']['key'], self.key)
        rec = [e for e in events if e['event'] == 'hf_materials'][0]
        self.assertEqual(rec['objects'], {self.key: 'shared-runtime-0001'})
        start = [c for c, _ in kube.calls if c[:5] == ['python3', '-I', '-c', hm.DOWNLOADER, 'start']][0]
        self.assertTrue(start[7].endswith('/agentpod-materials/v1/shared-runtime-0001.tar.zst'))

    def test_bad_index_refused(self):
        for bad in ({'version': 2}, {'objects': {self.key: {'bytes': 1, 'sha256': 'x'}}},
                    {'objects': {self.key: {'bytes': 1, 'sha256': '0' * 64, 'object': '../x'}}},
                    {'revision': 'main'}):
            self.index.write_text(json.dumps({**json.loads(self.index.read_text()), **bad}))
            with self.assertRaises(hm.HfMaterialsError, msg=str(bad)):
                hm.read_index()
            self.write_index()

    def test_development_scope_unaffected(self):
        k0, s0, e0, *_ = self.start('dev', material_scope=hm.SCOPE_DEVELOPMENT)
        self.assertEqual(self.inits(s0)[0], podspec.FIREWALL_CONTAINER)
        self.assertFalse(k0.download_execs)
        self.assertFalse([e for e in e0 if e['event'] == 'hf_materials'])
        with mock.patch.dict(os.environ, {hm.ENV_SWITCH: '0'}):
            k1, s1, e1, *_ = self.start('dev0', material_scope=hm.SCOPE_DEVELOPMENT)
        self.assertEqual([c for c, _ in k0.calls], [c for c, _ in k1.calls])
        self.assertEqual(self.strip(e0), self.strip(e1))

    def test_plan_repr_hides_token(self):
        plan = hm.plan_pod(self.prepared, scope=hm.SCOPE_EVALUATION, fw_mode=podspec.FW_MODE_PRELOADED)
        self.assertIsNotNone(plan)
        self.assertNotIn(TOKEN, repr(plan) + str(plan.evidence()) + repr(vars(plan)))
        self.assertTrue(plan.url(self.key).startswith(f'https://huggingface.co/datasets/{REPO}/resolve/{REV}/'
                                                      f'agentpod-materials/v1/{self.key}.tar.zst'))


class ContentLookup(Base):
    """index v1.2 ``contents``: a tree whose archive key misses is looked up by content."""

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {hm.ENV_SWITCH: '1'})
        p.start()
        self.addCleanup(p.stop)

    def content_index(self, kind='tree', digest=None, objects=None):
        cd = digest or hc.content_digest(self.big, kind)[0]
        self.server.blobs = {'shared-obj': self.blob}
        self.index.write_text(json.dumps({
            'version': 1, 'repo_id': REPO, 'repo_type': 'dataset', 'revision': REV,
            'prefix': 'agentpod-materials/v1', 'objects': objects or {},
            'contents': {f'{kind}:{cd}': {'object': 'shared-obj', 'bytes': len(self.blob),
                                          'sha256': hashlib.sha256(self.blob).hexdigest()}}}))
        return cd

    def test_content_hit_when_key_misses(self):
        cd = self.content_index()
        os.unlink(self.prepared[0]['archive'])
        kube, spec, events, run_dir, mroot = self.start()
        self.assertEqual([e['result'] for e in events if e['event'] == 'material_cache'], ['skipped_hf'])
        self.assertFalse(Path(self.prepared[0]['archive']).exists())        # not built up front
        self.assertEqual(tree_state(mroot / 'big'), tree_state(self.reference_tree() / 'big'))
        rec = [e for e in events if e['event'] == 'hf_materials'][0]
        self.assertEqual(rec['result'], 'planned')
        self.assertEqual(rec['matched_by'], {self.key: 'content'})
        self.assertEqual(rec['content_digests'], {self.key: cd})
        steps = json.loads((run_dir / f'{podspec.NAME_PREFIX}t-run.load.json').read_text())
        src = [s for s in steps if s.get('kind') == 'tree'][0]['material_source']
        self.assertEqual((src['source'], src['matched_by'], src['content_digest'], src['object']),
                         ('hf', 'content', cd, 'shared-obj'))
        start = [c for c, _ in kube.calls if c[:5] == ['python3', '-I', '-c', hm.DOWNLOADER, 'start']][0]
        self.assertTrue(start[7].endswith('/shared-obj.tar.zst'))
        self.assert_no_token_anywhere(kube, spec, run_dir, events)

    def test_no_digest_when_key_hits_or_contents_empty(self):
        def boom():
            return mock.patch.object(hc, 'content_digest', side_effect=AssertionError('digest computed'))
        self.write_index()                                   # key hit, no contents
        with boom():
            kube, spec, events, run_dir, _ = self.start('a')
        self.assertEqual([e['matched_by'] for e in events if e['event'] == 'hf_materials'], [{self.key: 'key'}])
        self.index.write_text(json.dumps({**json.loads(self.index.read_text()), 'objects': {}}))   # miss, empty
        with boom():
            kube, spec, events, *_ = self.start('b')
        rec = [e for e in events if e['event'] == 'hf_materials'][0]
        self.assertEqual((rec['result'], rec['misses'][self.key]['miss']), ('no_index_hit', 'not in index'))
        cd = hc.content_digest(self.big, 'tree')[0]          # key hit with contents present: still no digest
        self.write_index()
        idx = json.loads(self.index.read_text())
        idx['contents'] = {f'tree:{cd}': {'object': self.key, 'bytes': len(self.blob),
                                          'sha256': hashlib.sha256(self.blob).hexdigest()}}
        self.index.write_text(json.dumps(idx))
        with boom():
            kube, spec, events, *_ = self.start('c')
        self.assertEqual([e['matched_by'] for e in events if e['event'] == 'hf_materials'], [{self.key: 'key'}])

    def test_digest_cached_across_pods(self):
        self.content_index()
        real = hc.content_digest
        with mock.patch.object(hc, 'content_digest', side_effect=real) as cd:
            self.start('a')
            self.start('b')
        self.assertEqual(cd.call_count, 1)
        entries = json.loads((self.tmp / 'digests.json').read_text())['entries']
        self.assertEqual(len(entries), 1)
        self.assertTrue(next(iter(entries)).endswith(f':nopycache:v{hc.CACHE_VERSION}'))

    def test_one_byte_difference_no_hit(self):
        self.content_index()
        f = sorted(self.big.rglob('*.py'))[0]
        data = f.read_bytes()
        f.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        kube, spec, events, *_ = self.start()
        rec = [e for e in events if e['event'] == 'hf_materials'][0]
        self.assertEqual(rec['result'], 'no_index_hit')
        self.assertEqual(next(iter(rec['misses'].values()))['miss'], 'content not in index')
        self.assertFalse(kube.download_execs)
        self.assertEqual(self.inits(spec)[0], podspec.FIREWALL_CONTAINER)

    def test_kind_mismatch_no_hit(self):
        self.content_index(kind='tar', digest=hc.content_digest(self.big, 'tree')[0])
        kube, spec, events, *_ = self.start()
        self.assertEqual([e['result'] for e in events if e['event'] == 'hf_materials'], ['no_index_hit'])
        self.assertFalse(kube.download_execs)

    def test_digest_timeout_is_a_miss(self):
        self.content_index()
        with mock.patch.dict(os.environ, {hm.ENV_DIGEST_TIMEOUT: '0.000001'}):
            kube, spec, events, *_ = self.start()
        rec = [e for e in events if e['event'] == 'hf_materials'][0]
        self.assertEqual(next(iter(rec['misses'].values()))['miss'], 'content digest timeout')
        self.assertFalse(kube.download_execs)
        self.assertEqual(len(kube.streams), 2)                                 # host push as before

    def test_hf_token_scan_detects_and_redacts(self):
        self.write_index()
        holder = {}
        kube, spec, events, run_dir, _ = self.start(env_holder=holder)
        env = holder['env']
        self.assertIn('hf_token_scan', vars(env))

        class K:
            def run(self, argv):
                return ExecOutput(0, b'', b'')

            def confirm_gone(self, *a):
                return True
        clean = asyncio.run(ecm.stop_pod(env, K(), 'r1'))
        self.assertEqual(clean['hf_token_scan']['hits'], 0)
        self.assertTrue(clean['all_gone'])
        self.assertNotIn('secret_in_evidence', clean)
        self.assertGreater(clean['hf_token_scan']['files_scanned'], 2)
        leak = run_dir / 'outputs' / 'stage' / 'result.txt'
        leak.parent.mkdir(parents=True)
        leak.write_text(f'before {TOKEN} after\n')
        with (run_dir / 'phases.jsonl').open('a') as f:
            f.write(json.dumps({'event': 'x', 'v': TOKEN}) + '\n')
        dirty = asyncio.run(ecm.stop_pod(env, K(), 'r1'))
        self.assertEqual(dirty['hf_token_scan']['hits'], 2)
        self.assertEqual(set(dirty['hf_token_scan']['files']), {'outputs/stage/result.txt', 'phases.jsonl'})
        self.assertEqual(dirty['secret_in_evidence'], hm.SECRET_REASON)
        self.assertFalse(dirty['all_gone'])
        self.assertEqual(leak.read_text(), 'before [REDACTED] after\n')
        for p in run_dir.rglob('*'):
            if p.is_file():
                self.assertNotIn(TOKEN.encode(), p.read_bytes())
        scans = [json.loads(l) for l in (run_dir / 'phases.jsonl').read_text().splitlines()
                 if json.loads(l).get('event') == 'key_scan']
        self.assertEqual([s['hits'] for s in scans], [0, 2])

    def test_no_scan_without_hf_pull(self):
        with mock.patch.dict(os.environ, {hm.ENV_SWITCH: '0'}):
            holder = {}
            self.start(env_holder=holder)
        self.assertNotIn('hf_token_scan', vars(holder['env']))


class DigestCacheConcurrency(unittest.TestCase):
    def tmpd(self):
        d = Path(tempfile.mkdtemp(dir=TMP, prefix='s39d-'))
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def test_concurrent_puts_keep_a_valid_file(self):
        d = self.tmpd()
        path = d / 'digests.json'
        errors = []

        def worker(n):
            try:
                c = hc.DigestCache(path)
                for i in range(10):
                    c.put(f'{n:02d}{i:02d}' + '0' * 60, 'tree', {'content_digest': str(n * 100 + i)})
                    json.loads(path.read_text())             # readers never see a partial file
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(json.loads(path.read_text())['entries']), 80)
        self.assertFalse([p for p in d.iterdir() if p.name.endswith('.tmp')])
        procs = [subprocess.Popen([sys.executable, '-c', (
            'import sys; from caesrbench.agentpod import hf_content as hc\n'
            'c = hc.DigestCache(sys.argv[1])\n'
            'for i in range(20): c.put(sys.argv[2] + "%02d" % i, "tar", {"content_digest": "x"})\n'),
            str(path), f'p{n}'], env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1])})
            for n in range(4)]
        self.assertEqual([p.wait(timeout=60) for p in procs], [0, 0, 0, 0])
        self.assertEqual(len(json.loads(path.read_text())['entries']), 160)

    def test_hardlinks_are_content(self):
        d = self.tmpd()
        a, b, c = d / 'a', d / 'b', d / 'c'
        for r in (a, b, c):
            r.mkdir()
            (r / 'x').write_bytes(b'same')
            os.chmod(r / 'x', 0o644)
        os.link(a / 'x', a / 'y')                        # a: y is a hard link of x
        (b / 'y').write_bytes(b'same')                   # b: y is a copy
        os.chmod(b / 'y', 0o644)
        os.link(c / 'x', c / 'y')
        for kind in ('tree', 'tar'):
            self.assertNotEqual(hc.content_digest(a, kind)[0], hc.content_digest(b, kind)[0])
            self.assertEqual(hc.content_digest(a, kind)[0], hc.content_digest(c, kind)[0])

    def test_hardlink_free_digest_unchanged_from_v1(self):
        d = self.tmpd()
        (d / 'sub').mkdir()
        (d / 'sub' / 'f').write_bytes(b'abc')
        os.chmod(d / 'sub' / 'f', 0o644)
        os.symlink('sub/f', d / 'l')
        h = hashlib.sha256(b'wb-material-content-v1\0nopycache\0')
        for rel, kc, mode, size, tgt, sha in (
                ('l', 'l', os.lstat(d / 'l').st_mode, 0, 'sub/f', ''), ('sub', 'd', os.lstat(d / 'sub').st_mode, 0, '', ''),
                ('sub/f', 'f', 0o100644, 3, '', hashlib.sha256(b'abc').hexdigest())):
            h.update(f'{rel}\0{kc}\0{mode & 0o7777:o}\0{size}\0{tgt}\0{sha}\n'.encode())
        self.assertEqual(hc.content_digest(d, 'tree')[0], h.hexdigest())


class Redirects(unittest.TestCase):
    """The downloader never sends Authorization after a redirect to another host."""

    def setUp(self):
        self.ns = {'__name__': 's39b_downloader'}
        exec(compile(hm.DOWNLOADER, 'downloader', 'exec'), self.ns)

    def redirect(self, newurl):
        R = self.ns['redirect_handler']('huggingface.co', 'Bearer SECRET')
        req = urllib.request.Request('https://huggingface.co/datasets/x/y/resolve/r/k.tar.zst')
        req.add_unredirected_header('Authorization', 'Bearer SECRET')
        return R().redirect_request(req, None, 302, 'Found', {}, newurl)

    def test_cross_host_drops_authorization(self):
        new = self.redirect('https://us.aws.cdn.hf.co/x?sig=1')
        self.assertNotIn('Authorization', new.headers)
        self.assertNotIn('Authorization', new.unredirected_hdrs)

    def test_same_host_keeps_authorization(self):
        new = self.redirect('https://huggingface.co/other')
        self.assertEqual(new.unredirected_hdrs.get('Authorization'), 'Bearer SECRET')

    def test_non_https_redirect_refused(self):
        with self.assertRaises(self.ns['Fail']):
            self.redirect('http://us.aws.cdn.hf.co/x')


class Allowlist(unittest.TestCase):
    def test_switches_passed_to_c4_children(self):
        from caesrbench.agentpod.tasks import c4_official as co
        for name in (hm.ENV_SWITCH, hm.ENV_TOKEN_ENTRY, hm.ENV_TIMEOUT):
            self.assertIn(name, co.PASSED_NAMES)
        self.assertNotIn(hm.ENV_INDEX, co.PASSED_NAMES)


if __name__ == '__main__':
    unittest.main()

"""Docker backend (stage 1): translation of real Pod builders, the argument safety check, GPU leases,
the backend against a recording fake ``docker`` and the reaper. No Docker daemon is used."""
import json
import os
import shutil
import sys
import threading
import time

import pytest

from caesrbench.agentpod import backend as backend_sel
from caesrbench.agentpod import docker_backend as db
from caesrbench.agentpod import nodes, podspec, proxy_pod, sim_pod

FAKE_DOCKER = r'''
import base64, json, os, sys, time, hashlib
STATE, LOG = os.environ['FAKE_DOCKER_STATE'], os.environ['FAKE_DOCKER_LOG']
args = sys.argv[1:]
with open(LOG, 'a') as f:
    f.write(json.dumps(args) + '\n')
try:
    st = json.load(open(STATE))
except FileNotFoundError:
    st = {'containers': {}, 'volumes': {}, 'networks': {}, 'exit': {}, 'n': 0}
BRIDGE = {'Name': 'bridge', 'Id': 'bridgeid', 'Labels': {}, 'Internal': False,
          'IPAM': {'Config': [{'Subnet': '172.17.0.0/16', 'Gateway': '172.17.0.1'}]}, 'Containers': {}}
def save():
    json.dump(st, open(STATE + '.tmp', 'w')); os.replace(STATE + '.tmp', STATE)
def die(msg, rc=1):
    sys.stderr.write(msg + '\n'); save(); sys.exit(rc)
def now():
    return time.strftime('%Y-%m-%dT%H:%M:%S.000000000Z', time.gmtime())
def new_id():
    st['n'] += 1
    return hashlib.sha256(str(st['n']).encode()).hexdigest()
def labels_of(opts):
    return dict(v.split('=', 1) if '=' in v else (v, '') for k, v in opts if k == '--label')
def match(labels, filters):
    for f in filters:
        k, eq, v = f[len('label='):].partition('=')
        if k not in labels or (eq and labels[k] != v):
            return False
    return True
def parse(rest, bools=('--read-only', '--internal', '--ipv6=false', '-a', '-i', '-f', '-q', '--no-trunc', '-v')):
    opts, i = [], 0
    while i < len(rest) and rest[i].startswith('-'):
        if rest[i] in bools:
            opts.append((rest[i], None)); i += 1
        else:
            opts.append((rest[i], rest[i + 1])); i += 2
    return opts, rest[i:]
def find(ref):
    for cid, c in st['containers'].items():
        if cid == ref or c['Name'] == '/' + ref:
            return cid
    return None
def net_by(ref):
    for nid, n in st['networks'].items():
        if nid == ref or n['Name'] == ref:
            return nid
    return None
cmd, rest = args[0], args[1:]
if cmd == 'ps':
    opts, _ = parse(rest)
    fl = [v for k, v in opts if k == '--filter']
    print('\n'.join(cid for cid, c in st['containers'].items() if match(c['Config']['Labels'], fl)))
elif cmd == 'inspect':
    out = []
    for ref in rest:
        cid = find(ref)
        if cid is None:
            die('Error: No such object: ' + ref)
        out.append(st['containers'][cid])
    print(json.dumps(out))
elif cmd in ('volume', 'network'):
    sub, rest = rest[0], rest[1:]
    store = st['volumes'] if cmd == 'volume' else st['networks']
    opts, pos = parse(rest)
    if sub == 'ls':
        fl = [v for k, v in opts if k == '--filter']
        print('\n'.join(k for k, o in store.items() if match(o['Labels'], fl)))
    elif sub == 'create':
        name = pos[0]
        if any(o['Name'] == name for o in store.values()):
            die('Error: already exists: ' + name)
        obj = {'Name': name, 'Labels': labels_of(opts)}
        if cmd == 'network':
            n = len(st['networks']) + 20
            obj.update(Internal=('--internal', None) in opts,
                       Options=dict(v.split('=', 1) for k, v in opts if k == '-o'),
                       IPAM={'Config': [{'Subnet': f'172.{n}.0.0/16', 'Gateway': f'172.{n}.0.1'}]},
                       Containers={}, next=2)
            if ('--ipv6=false', None) not in opts and st.get('daemon_ipv6'):   # daemon default: IPv6 on
                obj['IPAM']['Config'].append({'Subnet': f'fd00:{n}::/64', 'Gateway': f'fd00:{n}::1'})
            key = new_id(); obj['Id'] = key
        else:
            key = name
        store[key] = obj
        print(key)
    elif sub == 'inspect':
        out = []
        for ref in pos:
            if cmd == 'network' and ref == 'bridge':
                out.append(BRIDGE); continue
            key = net_by(ref) if cmd == 'network' else (ref if ref in store else None)
            if key is None:
                die(f'Error: no such {cmd}: {ref}')
            out.append(store[key])
        print(json.dumps(out))
    elif sub == 'rm':
        for ref in pos:
            key = net_by(ref) if cmd == 'network' else ref
            if key not in store:
                die(f'Error: no such {cmd}: {ref}')
            if cmd == 'network' and store[key]['Containers']:
                die('Error: network has active endpoints')
            if cmd == 'volume' and any(f'src={ref},' in a for c in st['containers'].values() for a in c['argv']):
                die('Error: volume is in use')
            del store[key]
    elif sub == 'connect':
        nid, cid = net_by(pos[0]), find(pos[1])
        st['containers'][cid]['nets'].append(st['networks'][nid]['Name'])
    elif sub == 'disconnect':
        nid, cid = net_by(pos[0]), find(pos[1])
        st['networks'][nid]['Containers'].pop(cid, None)
elif cmd == 'create':
    opts, pos = parse(rest)
    name = dict(opts)['--name']
    if find(name):
        die('Error: Conflict. The container name "/%s" is already in use' % name)
    for k, v in opts:
        if k == '--mount' and 'volume-subpath=' in v:
            pass
    cid = new_id()
    nets = [v for k, v in opts if k == '--network']
    st['containers'][cid] = {'Id': cid, 'Name': '/' + name, 'argv': rest,
                             'Config': {'Labels': labels_of(opts), 'Image': pos[0], 'User': dict(opts).get('--user', '')},
                             'State': {'Status': 'created', 'ExitCode': 0, 'OOMKilled': False,
                                       'StartedAt': '0001-01-01T00:00:00Z', 'FinishedAt': '0001-01-01T00:00:00Z'},
                             'NetworkSettings': {'Networks': {}}, 'nets': nets}
    print(cid)
elif cmd == 'start':
    opts, pos = parse(rest)
    cid = find(pos[0])
    c = st['containers'][cid]
    st.setdefault('starts', []).append(c['Name'][1:])
    fail = st.get('start_fail', {}).get(c['Name'][1:])
    if fail:                       # the daemon refuses: State.Error set (unless hidden), still 'created'
        if not st.get('start_fail_no_state'):
            c['State'].update(Error=fail, ExitCode=255)
        die('Error response from daemon: ' + fail)
    c['State'].update(Status='running', StartedAt=now())
    for net in c['nets']:
        if net == 'none' or net.startswith('container:'):
            continue
        nid = net_by(net)
        n = st['networks'][nid]
        ip = n['IPAM']['Config'][0]['Subnet'].rsplit('.', 2)[0] + '.0.%d' % n['next']
        n['next'] += 1
        n['Containers'][cid] = {'Name': c['Name'][1:], 'IPv4Address': ip + '/16'}
        c['NetworkSettings']['Networks'][n['Name']] = {'IPAddress': ip}
    if c['Config']['Labels'].get('caesr.kind') in ('seed', 'init') and c['Name'][1:] not in st.get('hold', []):
        code = st['exit'].get(c['Name'][1:], 0)
        c['State'].update(Status='exited', ExitCode=code, FinishedAt=now())
        save(); sys.exit(code if ('-a', None) in opts else 0)
elif cmd == 'kill':
    for ref in rest:
        c = st['containers'][find(ref)]
        c['State'].update(Status='exited', ExitCode=137, FinishedAt=now())
elif cmd == 'rm':
    opts, pos = parse(rest)
    for ref in pos:
        cid = find(ref)
        if cid:
            for n in st['networks'].values():
                n['Containers'].pop(cid, None)
            del st['containers'][cid]
elif cmd == 'exec':
    opts, pos = parse(rest)
    data = b''
    if ('-i', None) in opts:
        data = sys.stdin.buffer.read()
        st['last_stdin'] = len(data)
    st['last_exec'] = pos
    cid = find(pos[0])
    if not cid:
        die('Error: No such container: ' + pos[0])
    if st.get('strict_exec') and st['containers'][cid]['State']['Status'] != 'running':
        die('Error: container %s is not running' % pos[0], 1)
    st.setdefault('execs', []).append({'target': pos[0], 'argv': pos[1:], 'stdin_b64': base64.b64encode(data[:1 << 16]).decode()})
    joined = ' '.join(pos[1:])
    rule = next((r for r in st.get('exec_rules', []) if r['match'] in joined), None)
    if rule is None:
        sys.stdout.write(st.get('exec_stdout', 'ok\n'))
    else:
        sys.stdout.flush()
        sys.stdout.buffer.write(base64.b64decode(rule['stdout_b64']) if 'stdout_b64' in rule
                                else rule.get('stdout', '').encode())
        if rule.get('exit_container'):           # e.g. the loader released by the host
            st['containers'][cid]['State'].update(Status='exited', ExitCode=0, FinishedAt=now())
        if rule.get('rc'):
            sys.stdout.flush(); save(); sys.exit(rule['rc'])
elif cmd == 'logs':
    print('log of ' + rest[-1])
else:
    die('fake docker: unsupported ' + cmd, 2)
save()
'''


@pytest.fixture(autouse=True)
def _no_cluster_lookups(monkeypatch):
    monkeypatch.setattr(nodes, 'excluded_nodes', lambda kube=None: [])


@pytest.fixture
def fake(tmp_path, monkeypatch):
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    exe = bindir / 'docker'
    exe.write_text(f'#!{sys.executable} -B\n' + FAKE_DOCKER)
    exe.chmod(0o755)
    monkeypatch.setenv('FAKE_DOCKER_STATE', str(tmp_path / 'state.json'))
    monkeypatch.setenv('FAKE_DOCKER_LOG', str(tmp_path / 'calls.jsonl'))
    real = shutil.which('docker')
    if real:
        monkeypatch.setenv(db.NO_DOCKER_ENV, os.path.realpath(real))

    class F:
        path = str(exe)
        root = tmp_path

        @staticmethod
        def state():
            return json.loads((tmp_path / 'state.json').read_text())

        @staticmethod
        def set(**kw):
            s = (F.state() if (tmp_path / 'state.json').exists()
                 else {'containers': {}, 'volumes': {}, 'networks': {}, 'exit': {}, 'n': 0})
            s.update(kw)
            (tmp_path / 'state.json').write_text(json.dumps(s))

        @staticmethod
        def calls():
            return [json.loads(x) for x in (tmp_path / 'calls.jsonl').read_text().splitlines()]

    return F


def backend(fake, **kw):
    kw.setdefault('gpus', ['0', '1', '2', '3'])
    kw.setdefault('gpu_wait_sec', 0)
    return db.DockerBackend(docker=fake.path, state_dir=fake.root / 'dstate', start_reaper=False, **kw)


def opts_of(argv):
    """[(flag, value)] of a docker create argv (the translator's own format)."""
    out, i = [], 2
    while i < len(argv) and argv[i].startswith('-'):
        if argv[i] in db.BOOL_FLAGS:
            out.append((argv[i], None))
            i += 1
        else:
            out.append((argv[i], argv[i + 1]))
            i += 2
    return out, argv[i:]


def flag(argv, name):
    return [v for k, v in opts_of(argv)[0] if k == name]


def by_name(plan):
    return {c.name: c for c in plan.containers}


AGENT_KW = dict(name='wb-ap-r1-agent', order_id='r1', cpu='16', memory='32Gi', gpu_count=1,
                workspace_size='64Gi', ephemeral_storage='8Gi', active_deadline_seconds=3600,
                materials={'size': '9Gi', 'mounts': [('public', '/public'), ('bin', '/opt/caesrbench/bin')]},
                memory_mounts={'/dev/shm': 1024}, env={'WB_TASK': 'D1.1'})


def agent_manifest(egress):
    return podspec.build_agent_pod(egress=egress, **AGENT_KW)


# ----------------------------------------------------------------------------- translation
def test_agent_pod_translation():
    nets = {'172.20.0.2': 'caesr-net-wb-ap-r1-proxy', '172.21.0.2': 'caesr-net-wb-ap-r1-sim'}
    plan = db.translate_pod(agent_manifest([('172.20.0.2', 3128), ('172.21.0.2', 7443)]), uid='u1', now=1000.0,
                            gpu_ids=['3'], resolve_ip=nets.get)
    assert db.check_plan(plan) == []
    assert [c.name for c in plan.containers] == ['seed', 'prep', 'loader', 'agent']   # egress-fw dropped
    assert any('egress-fw' in d for d in plan.dropped)
    assert ('affinity' in plan.dropped) == backend_sel.scheduler_present()   # only Kubernetes builds one
    assert plan.own_network is None and plan.deadline == 4600.0
    c = by_name(plan)
    main = c['agent'].argv
    assert flag(main, '--user') == ['1000:1000'] and flag(main, '--cap-drop') == ['ALL']
    assert flag(main, '--cap-add') == [] and flag(main, '--security-opt') == ['no-new-privileges=true']
    assert flag(main, '--gpus') == ['"device=3"'] and flag(main, '--cpus') == ['16']
    assert flag(main, '--memory') == [str(32 << 30)] == flag(main, '--memory-swap')
    assert flag(main, '--shm-size') == [str(1 << 30)]
    assert flag(main, '--network') == ['caesr-net-wb-ap-r1-proxy']
    assert c['agent'].networks == ['caesr-net-wb-ap-r1-proxy', 'caesr-net-wb-ap-r1-sim']
    mounts = flag(main, '--mount')
    assert 'type=volume,src=wb-ap-r1-agent-work,dst=/work,volume-subpath=work' in mounts
    assert 'type=volume,src=wb-ap-r1-agent-work,dst=/tmp,volume-subpath=work/tmp' in mounts
    assert 'type=volume,src=wb-ap-r1-agent-materials,dst=/public,volume-subpath=public,readonly' in mounts
    assert all('bind' not in m for m in mounts)
    assert 'WB_TASK=D1.1' in flag(main, '--env') and 'HOME=/work/home' in flag(main, '--env')
    _, tail = opts_of(main)
    assert tail[0] == 'caesr-base' and tail[1:3] == ['-c', podspec.AGENT_IDLE_SCRIPT]
    assert 'caesr.l.caesrbench-agentpod=r1' in flag(main, '--label')
    # init containers: prep root with CHOWN only, loader non-root, both offline
    assert flag(c['prep'].argv, '--user') == ['0:0'] and flag(c['prep'].argv, '--cap-add') == ['CHOWN']
    assert flag(c['prep'].argv, '--network') == ['none'] and c['prep'].role == 'prep'
    assert flag(c['loader'].argv, '--user') == ['1000:1000'] and flag(c['loader'].argv, '--network') == ['none']
    seed = c['seed'].argv
    assert flag(seed, '--network') == ['none'] and flag(seed, '--user') == ['0:0']
    assert seed[-5:] == ['/caesr-seed/0/bin', '/caesr-seed/0/public', '/caesr-seed/1/logs',
                         '/caesr-seed/1/work', '/caesr-seed/1/work/tmp']
    assert plan.soft_limits['volume/work'] == '64Gi' and plan.soft_limits['ephemeral-storage/agent'] == '8Gi'
    assert flag(main, '--storage-opt') == []
    hard = db.translate_pod(agent_manifest([]), uid='u', now=0, gpu_ids=['0'], hard_storage=True)
    assert flag(by_name(hard)['agent'].argv, '--storage-opt') == [f'size={8 << 30}']


def test_resource_limits_switch_omits_cpu_and_memory():
    nets = {'172.20.0.2': 'caesr-net-wb-ap-r1-proxy'}
    plan = db.translate_pod(agent_manifest([('172.20.0.2', 3128)]), uid='u1', now=1000.0, gpu_ids=['3'],
                            resolve_ip=nets.get, resource_limits=False)
    assert db.check_plan(plan) == []
    for c in plan.containers:
        assert not flag(c.argv, '--cpus') and not flag(c.argv, '--memory') and not flag(c.argv, '--memory-swap')
        assert flag(c.argv, '--pids-limit')
    assert plan.soft_limits['cpu/agent'] == '16' and plan.soft_limits['memory/agent'] == str(32 << 30)
    assert any('DOCKER_RESOURCE_LIMITS' in d for d in plan.dropped)
    on = db.translate_pod(agent_manifest([('172.20.0.2', 3128)]), uid='u1', now=1000.0, gpu_ids=['3'],
                          resolve_ip=nets.get)
    assert flag(by_name(on)['seed'].argv, '--cpus') == ['0.5'] and flag(by_name(on)['agent'].argv, '--cpus') == ['16']


def test_loader_that_pulls_gets_the_egress_network():
    m = podspec.build_agent_pod(egress=[], loader_before_firewall=True, **AGENT_KW)
    plan = db.translate_pod(m, uid='u', now=0, gpu_ids=['0'])
    assert db.check_plan(plan) == []
    loader = by_name(plan)['loader']
    assert loader.role == 'loader-net' and flag(loader.argv, '--network') == [db.EGRESS_NETWORK]
    assert flag(by_name(plan)['agent'].argv, '--network') == ['none']


def test_egress_target_not_ours_fails_closed():
    with pytest.raises(db.TranslationError):
        db.translate_pod(agent_manifest([('192.0.2.9', 443)]), uid='u', now=0, gpu_ids=['0'],
                         resolve_ip=lambda ip: None)
    with pytest.raises(db.TranslationError):
        db.translate_pod(agent_manifest([]), uid='u', now=0, gpu_ids=[])      # GPU not leased


def test_proxy_pod_translation():
    m = proxy_pod.build_proxy_pod('r1', ['api.example.com'], default_cutoff_seconds=3700)
    plan = db.translate_pod(m, uid='u2', now=0)
    assert db.check_plan(plan) == []
    (p,) = plan.containers
    assert plan.role == 'proxy' and plan.own_network == 'caesr-net-wb-ap-r1-proxy'
    assert p.networks == ['caesr-net-wb-ap-r1-proxy', db.EGRESS_NETWORK]
    assert '--read-only' in p.argv and flag(p.argv, '--user') == ['1000:1000']
    assert flag(p.argv, '--tmpfs') == [f'/run/wbproxy:rw,nosuid,nodev,size={64 << 20},mode=1777']
    assert flag(p.argv, '--cpus') == ['0.5'] and opts_of(p.argv)[1][0] == 'caesr-proxy'
    assert opts_of(p.argv)[1][-2:] == ['--allow', 'api.example.com']


def test_simulator_pod_translation():
    m = sim_pod.build_sim_pod(name='wb-ap-r1-sim', order_id='r1', gpu_count=1)
    plan = db.translate_pod(m, uid='u3', now=0, gpu_ids=['1'])
    assert db.check_plan(plan) == []
    sim = by_name(plan)['sim']
    assert sim.role == 'simulator' and flag(sim.argv, '--user') == ['0:0']
    assert flag(sim.argv, '--cap-drop') == ['ALL'] and set(flag(sim.argv, '--cap-add')) == set(db.TRUSTED_ROOT_CAPS)
    assert sim.networks == ['caesr-net-wb-ap-r1-sim'] and flag(sim.argv, '--gpus') == ['"device=1"']
    assert 'NVIDIA_DRIVER_CAPABILITIES=compute,utility,graphics' in flag(sim.argv, '--env')
    assert 'type=volume,src=wb-ap-r1-sim-ws,dst=/runtime,volume-subpath=runtime' in flag(sim.argv, '--mount')


def test_final_simulator_role_translation():
    """The C3 evaluation simulator (role label 'final-simulator', set by c3_policy_eval) runs like the
    development simulator: root with the trusted capability set, accepted by the argument check."""
    m = sim_pod.build_sim_pod(name='wb-ap-r1-sim1', order_id='r1', gpu_count=1)
    m['metadata']['labels'][db.ROLE_KEY] = 'final-simulator'
    plan = db.translate_pod(m, uid='u3f', now=0, gpu_ids=['1'])
    assert db.check_plan(plan) == []
    sim = by_name(plan)['sim']
    assert sim.role == 'final-simulator' and flag(sim.argv, '--user') == ['0:0']
    assert flag(sim.argv, '--cap-drop') == ['ALL'] and set(flag(sim.argv, '--cap-add')) == set(db.TRUSTED_ROOT_CAPS)


def test_evaluation_pods_translation():
    m = podspec.build_agent_pod(name='wb-ap-r1-eval0', order_id='r1', egress=(), cpu='4', memory='32Gi',
                                gpu_count=1, labels={'caesrbench-agentpod-run': 'run1'}, active_deadline_seconds=7200)
    plan = db.translate_pod(m, uid='u4', now=0, gpu_ids=['2'])
    assert db.check_plan(plan) == []
    ev = by_name(plan)['agent']
    assert ev.networks == ['none'] and plan.egress == [] and plan.own_network is None
    # trusted replay simulator with the offline firewall: no egress, only its own internal network
    from caesrbench.agentpod.evaluate_common import offline_firewall
    sim = offline_firewall(sim_pod.build_sim_pod(name='wb-ap-r1-replay', order_id='r1'), volume=sim_pod.WORK_VOLUME)
    p2 = db.translate_pod(sim, uid='u5', now=0, gpu_ids=['0'])
    assert db.check_plan(p2) == [] and [c.name for c in p2.containers] == ['seed', 'sim']
    assert by_name(p2)['sim'].networks == ['caesr-net-wb-ap-r1-replay']


def test_unsupported_volume_refused():
    m = agent_manifest([])
    m['spec']['volumes'].append({'name': 'host', 'hostPath': {'path': '/var/run/docker.sock'}})
    with pytest.raises(db.TranslationError):
        db.translate_pod(m, uid='u', now=0, gpu_ids=['0'])
    m = agent_manifest([])
    m['spec']['hostNetwork'] = True
    with pytest.raises(db.TranslationError):
        db.translate_pod(m, uid='u', now=0, gpu_ids=['0'])


# ----------------------------------------------------------------------------- safety check
def _agent_argv():
    plan = db.translate_pod(agent_manifest([]), uid='u', now=0, gpu_ids=['0'])
    return by_name(plan)['agent'].argv


def _with(argv, *extra):
    i = argv.index('--restart')
    return argv[:i] + list(extra) + argv[i:]


@pytest.mark.parametrize('extra,needle', [
    (['--privileged'], 'flag --privileged'),
    (['-v', '/var/run/docker.sock:/var/run/docker.sock'], 'socket'),
    (['--mount', 'type=bind,src=/,dst=/host'], 'bind'),
    (['--mount', 'type=volume,src=other-pod-work,dst=/x'], 'not a volume of this Pod'),
    (['--cap-add', 'NET_ADMIN'], 'added capabilities'),
    (['--pid', 'host'], 'flag --pid'),
    (['--device', '/dev/nvidia0'], 'flag --device'),
    (['--security-opt', 'seccomp=unconfined'], 'seccomp=unconfined'),
    (['--gpus', 'all'], '--gpus all'),
    (['--env', 'ANTHROPIC_API_KEY=x'], 'looks like a secret'),
    (['--network', 'host'], 'exactly one --network'),
])
def test_safety_refusals(extra, needle):
    errs = db.check_docker_args(_with(_agent_argv(), *extra), role='agent', pod_name='wb-ap-r1-agent')
    assert any(needle in e for e in errs), errs


def test_safety_refusals_by_replacement():
    base = _agent_argv()
    assert db.check_docker_args(base, role='agent', pod_name='wb-ap-r1-agent') == []

    def swap(flag_name, value):
        a = list(base)
        a[a.index(flag_name) + 1] = value
        return db.check_docker_args(a, role='agent', pod_name='wb-ap-r1-agent')
    assert any('non-root' in e for e in swap('--user', '0:0'))
    assert any('not allowed' in e for e in swap('--network', 'host'))
    assert any('not allowed' in e for e in swap('--network', 'bridge'))
    assert any('egress network' in e for e in swap('--network', db.EGRESS_NETWORK))
    assert any('--cap-drop ALL' in e for e in swap('--cap-drop', 'NET_RAW'))
    assert any('no-new-privileges' in e for e in swap('--security-opt', 'label=disable'))
    # the same extra network through a later connect is refused too
    errs = db.check_docker_args(base, role='agent', pod_name='wb-ap-r1-agent', extra_networks=['host'])
    assert any('host' in e for e in errs)
    # a root user is allowed only for the trusted roles
    a = list(base)
    a[a.index('--user') + 1] = '0:0'
    assert not any('non-root' in e for e in db.check_docker_args(a, role='simulator', pod_name='wb-ap-r1-agent'))


# ----------------------------------------------------------------------------- GPU leases
def test_leases_exclusive_and_release(tmp_path):
    lm = db.GpuLeases(tmp_path / 'l', ['0', '1', '2'])
    assert lm.acquire('a', 2) == ['0', '1']
    with pytest.raises(db.GpuUnavailable):
        lm.acquire('b', 2)
    assert lm.acquire('b', 1) == ['2']
    with pytest.raises(db.DockerError):
        lm.acquire('a', 1)                      # one lease per owner
    assert lm.release('a') == ['0', '1']
    assert lm.acquire('c', 2) == ['0', '1']
    assert set(lm.held()) == {'0', '1', '2'}


def test_leases_concurrent_threads_never_share(tmp_path):
    lm = db.GpuLeases(tmp_path / 'l', [str(i) for i in range(4)])
    got, errs = {}, []

    def take(i):
        try:
            got[i] = lm.acquire(f'o{i}', 1)
        except db.GpuUnavailable:
            errs.append(i)
    ts = [threading.Thread(target=take, args=(i,)) for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    ids = [g for v in got.values() for g in v]
    assert len(ids) == len(set(ids)) == 4 and len(errs) == 4


def test_leases_stale_recovery(tmp_path):
    t = [1000.0]
    lm = db.GpuLeases(tmp_path / 'l', ['0'], grace_sec=300, clock=lambda: t[0])
    lm.acquire('dead', 1)
    alive = {'dead': False}
    with pytest.raises(db.GpuUnavailable):
        lm.acquire('new', 1, alive=alive.get)   # within the grace period: not stale yet
    t[0] += 301
    alive['dead'] = True
    with pytest.raises(db.GpuUnavailable):
        lm.acquire('new', 1, alive=alive.get)   # owner still has objects
    alive['dead'] = False
    assert lm.acquire('new', 1, alive=alive.get) == ['0']
    assert lm.recover(lambda o: False) == []    # 'new' is within its grace period


# ----------------------------------------------------------------------------- backend with fake docker
def test_backend_lifecycle(fake):
    b = backend(fake)
    pm = proxy_pod.build_proxy_pod('r1', ['api.example.com'])
    puid = b.apply(pm)
    proxy_ip = proxy_pod.wait_running(pm['metadata']['name'], puid, kube=b, timeout=5)
    assert proxy_ip.startswith('172.')
    smu = b.apply(sim_pod.build_sim_pod(name='wb-ap-r1-sim', order_id='r1', gpu_count=1))
    sim_ip = b.get_pod('wb-ap-r1-sim')['status']['podIP']

    uid = b.apply(agent_manifest([(proxy_ip, 3128), (sim_ip, 7443)]))
    st = fake.state()
    nets = {n['Name']: n for n in st['networks'].values()}
    assert nets['caesr-net-wb-ap-r1-proxy']['Internal'] is True
    assert nets['caesr-net-wb-ap-r1-proxy']['Options']['com.docker.network.bridge.inhibit_ipv4'] == 'true'
    assert nets[db.EGRESS_NETWORK]['Internal'] is False
    creates = [c for c in fake.calls() if c[:2] == ['network', 'create']]
    assert creates and all('--ipv6=false' in c for c in creates)      # no IPv6 gateway on the host
    assert not any(c['Name'] == '/wb-ap-r1-agent.seed' for c in st['containers'].values())   # seed removed
    pod = b.wait_ready('wb-ap-r1-agent', 10, interval=0.01)   # prep, loader (exit 0 in the fake), agent
    assert pod['metadata']['uid'] == uid and pod['spec']['nodeName'] == db.NODE_NAME
    assert [s['state'].get('terminated', {}).get('exitCode') for s in pod['status']['initContainerStatuses']] == [0, 0]
    st = fake.state()
    agent = next(c for c in st['containers'].values() if c['Name'] == '/wb-ap-r1-agent.agent')
    assert set(agent['NetworkSettings']['Networks']) == {'caesr-net-wb-ap-r1-proxy', 'caesr-net-wb-ap-r1-sim'}
    leases = b.leases.held()
    assert sorted(r['owner'] for r in leases.values()) == sorted([smu, uid])
    # every docker call is an argument list; create calls pass the safety check
    for call in fake.calls():
        if call[0] == 'create':
            name = call[call.index('--name') + 1]
            role = next(v.split('=', 1)[1] for v in call if v.startswith('caesr.role='))
            assert db.check_docker_args(['docker', *call], role=role, pod_name=name.split('.')[0]) == []

    # exec, streams, logs
    out = b.exec('wb-ap-r1-agent', ['sh', '-c', 'echo hi'], stdin=b'secret-on-stdin', timeout=10)
    assert out.returncode == 0 and fake.state()['last_exec'] == ['wb-ap-r1-agent.agent', 'sh', '-c', 'echo hi']
    assert fake.state()['last_stdin'] == len(b'secret-on-stdin')
    r = b.exec_stream_in('wb-ap-r1-agent', ['tar', '-x'], lambda f: f.write(b'x' * 1000), timeout=10,
                         container='loader')
    assert r.returncode == 0 and fake.state()['last_exec'][0] == 'wb-ap-r1-agent.loader'
    assert 'log of wb-ap-r1-agent.prep' in b.logs('wb-ap-r1-agent', 'prep')

    # claim names = volume names; kubectl-shaped raw calls answered from Docker
    claim = 'wb-ap-r1-agent-work'
    vuid = b.get_uid(claim, 'pvc')
    assert vuid and b.owned_pvc_uid(claim, uid) == vuid
    out = b.run(['get', 'pvc', claim, '-o', 'jsonpath={.metadata.uid} {.metadata.ownerReferences[*].uid}'])
    assert out.stdout.decode().split() == [vuid, uid]
    listed = b.run(['get', 'pods,pvc', '-l', 'caesrbench-agentpod=r1', '-o', 'name']).stdout.decode().split()
    assert 'pod/wb-ap-r1-agent' in listed and 'pod/wb-ap-r1-proxy' in listed
    assert f'persistentvolumeclaim/{claim}' in listed
    js = json.loads(b.run(['get', 'pods,pvc', '-l', 'caesrbench-agentpod=r1', '-o', 'json']).stdout)
    assert {i['kind'] for i in js['items']} == {'Pod', 'PersistentVolumeClaim'}
    assert b.run(['config', 'view', '--minify', '-o', 'jsonpath={..namespace}']).stdout == b'local'
    assert b.run(['get', 'nodes', '-o', 'jsonpath={x}']).returncode == 0
    assert b.run(['apply', '-f', '-']).returncode == 64
    assert b.get_pod('wb-ap-nothing') is None and b.get_uid('wb-ap-nothing') is None

    # second create of the same name is refused; delete is UID-checked and confirmed
    with pytest.raises(db.DockerError):
        b.apply(agent_manifest([]))
    with pytest.raises(db.DockerError):
        b.delete('wb-ap-r1-agent', 'not-the-uid')
    assert b.delete('wb-ap-r1-agent', uid) is True
    assert b.confirm_gone('wb-ap-r1-agent', uid, timeout=1, interval=0.01)
    assert b.delete('wb-ap-r1-agent', uid) is False
    assert b.is_gone(claim, vuid, 'pvc')
    assert sorted(r['owner'] for r in b.leases.held().values()) == [smu]
    for name, u in (('wb-ap-r1-sim', smu), ('wb-ap-r1-proxy', puid)):
        assert b.delete(name, u) and b.confirm_gone(name, u, timeout=1, interval=0.01)
    st = fake.state()
    assert st['containers'] == {} and st['volumes'] == {}
    assert [n['Name'] for n in st['networks'].values()] == [db.EGRESS_NETWORK]
    assert b.leases.held() == {}
    # no docker call ever mounted a host path or the socket
    assert not any('docker.sock' in a or 'type=bind' in a for c in fake.calls() for a in c)


def test_init_failure_and_unsafe_plan(fake):
    b = backend(fake)
    fake_state = {'containers': {}, 'volumes': {}, 'networks': {}, 'exit': {'wb-ap-r2-agent.prep': 3}, 'n': 0}
    (fake.root / 'state.json').write_text(json.dumps(fake_state))
    m = podspec.build_agent_pod(name='wb-ap-r2-agent', order_id='r2', egress=())
    uid = b.apply(m)
    with pytest.raises(db.DockerError, match='prep failed|ended in phase Failed'):
        b.wait_ready('wb-ap-r2-agent', 5, interval=0.01)
    assert b.get_pod('wb-ap-r2-agent')['status']['phase'] == 'Failed'
    assert b.delete('wb-ap-r2-agent', uid)
    # an unsafe plan creates nothing and keeps no lease
    bad = db.DockerBackend(docker=fake.path, state_dir=fake.root / 'dstate', start_reaper=False, gpu_wait_sec=0,
                           gpus=['0'], image_for=lambda role, image=None: 'caesr-base')
    m = podspec.build_agent_pod(name='wb-ap-r3-agent', order_id='r3', egress=(), gpu_count=1)
    m['spec']['containers'][0]['securityContext']['runAsUser'] = 0
    with pytest.raises(db.DockerError, match='non-root'):
        bad.apply(m)
    assert fake.state()['containers'] == {} and bad.leases.held() == {}


def test_deadline_and_reaper(fake):
    t = [10_000.0]
    b = backend(fake, clock=lambda: t[0])
    uid = b.apply(podspec.build_agent_pod(name='wb-ap-r4-eval', order_id='r4', egress=(), gpu_count=1,
                                          active_deadline_seconds=100))
    assert b.wait_ready('wb-ap-r4-eval', 5, interval=0.01)['status']['phase'] == 'Running'
    assert b.reap_once()['killed'] == []
    t[0] += 101                                  # past the deadline: killed, reported like Kubernetes
    rep = b.reap_once()
    assert len(rep['killed']) == 1 and rep['removed_pods'] == []
    pod = b.get_pod('wb-ap-r4-eval')
    assert pod['status']['phase'] == 'Failed' and pod['status']['reason'] == 'DeadlineExceeded'
    t[0] += db.REAP_GRACE_SEC                     # grace over: every object removed, lease released
    rep = b.reap_once()
    assert rep['removed_pods'] == [{'name': 'wb-ap-r4-eval', 'uid': uid}]
    assert fake.state()['containers'] == {} and fake.state()['volumes'] == {}
    assert b.leases.held() == {} and b.is_gone('wb-ap-r4-eval', uid)


def test_gpu_lease_wait_is_queue_time_not_start_time(fake):
    """An apply that waits for a GPU lease records the wait; the start watch counts it as queued
    (callers subtract queued time from their start budgets), never as start time."""
    from caesrbench.agentpod.backend_common import QueueWatch
    b = backend(fake, gpus=['0'], gpu_wait_sec=30)
    b.gpu_poll_sec = 0.05
    first = podspec.build_agent_pod(name='wb-ap-g1-a', order_id='g1', egress=(), gpu_count=1)
    uid1 = b.apply(first)
    assert b.lease_wait_sec('wb-ap-g1-a') < 0.5
    threading.Timer(0.4, lambda: b.delete('wb-ap-g1-a', uid1)).start()
    uid2 = b.apply(podspec.build_agent_pod(name='wb-ap-g1-b', order_id='g1', egress=(), gpu_count=1))
    waited = b.lease_wait_sec('wb-ap-g1-b')
    assert waited >= 0.3 and b.leases.held()['0']['owner'] == uid2
    w = QueueWatch(b, 'wb-ap-g1-b', uid2)
    assert w.queued_s == waited and w.record()['gpu_lease_wait_s'] == round(waited, 1)

    class Fake:                  # a backend without leases (Kubernetes, test fakes): nothing queued
        pass
    assert QueueWatch(Fake(), 'x', 'u').queued_s == 0.0


def test_gpu_model_check_unreadable_model_is_not_called_a_different_model(fake, tmp_path):
    """Without a usable nvidia-smi the warning says the model could not be read, not that it differs."""
    b = backend(fake, gpus=['0'])
    b.nvidia_smi = str(tmp_path / 'no-such-nvidia-smi')
    rec = b.gpu_model_check()
    assert rec['ok'] is False and rec['gpus'] == {'0': None}
    assert 'could not be read' in rec['warning'] and 'not the qualified model' not in rec['warning']


def test_gpu_model_unread_is_one_quiet_note(fake, tmp_path, capsys, monkeypatch):
    """A controller without nvidia-smi: one 'note' line per process, not a warning at every start."""
    monkeypatch.setattr(db, '_GPU_NOTES_PRINTED', set())
    b = backend(fake, gpus=['0'])
    b.nvidia_smi = str(tmp_path / 'no-such-nvidia-smi')
    for _ in range(3):
        assert 'could not be read' in b.gpu_model_check()['warning']
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and ': note: ' in err[0] and 'warning' not in err[0].split(': note: ')[0]


def test_reaper_frees_stale_lease_of_vanished_pod(fake):
    t = [50_000.0]
    b = backend(fake, clock=lambda: t[0])
    b.leases.acquire('crashed-before-create', 2)
    t[0] += db.LEASE_GRACE_SEC + 1
    assert sorted(b.reap_once()['leases_freed']) == ['0', '1']


def test_isolation_probe_verdict(fake):
    b = backend(fake)
    puid = b.apply(proxy_pod.build_proxy_pod('r5', ['api.example.com']))
    ip = b.get_pod('wb-ap-r5-proxy')['status']['podIP']
    b.apply(podspec.build_agent_pod(name='wb-ap-r5-agent', order_id='r5', egress=[(ip, 3128)]))
    good = {'allowed': {f'{ip}:3128': 'connected'}, 'denied': {'1.1.1.1:443': 'TimeoutError None: timed out'},
            'dns': {'example.com': 'gaierror'}}
    fake.set(exec_stdout='WB_ISOLATION_PROBE=' + json.dumps(good) + '\n')
    v = b.probe_isolation('wb-ap-r5-agent')
    assert v['ok'] is True
    cfg = json.loads(fake.state()['last_exec'][-1])
    assert cfg['allowed'] == [[ip, 3128]] and ['172.17.0.1', 2375] in cfg['denied']
    assert ['169.254.169.254', 80] in cfg['denied']
    bad = dict(good, denied={'172.17.0.1:22': 'connected'})
    fake.set(exec_stdout='WB_ISOLATION_PROBE=' + json.dumps(bad) + '\n')
    assert b.probe_isolation('wb-ap-r5-agent')['ok'] is False
    assert db.isolation_verdict('nothing')['ok'] is False
    assert puid


def _kube_only(name: str):
    """A module of the Kubernetes backend (absent from the public release; callers check
    ``backend_sel.kube_available()`` first)."""
    import importlib
    return importlib.import_module(f'{backend_sel.__package__}.{name}')


def test_backend_selection(monkeypatch):
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'docker')
    assert backend_sel.backend_name() == 'docker'
    assert isinstance(backend_sel.get_backend(start_reaper=False), db.DockerBackend)
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'kube')
    if backend_sel.kube_available():
        assert isinstance(backend_sel.get_backend(), _kube_only('kube').Kube)
    else:                       # the public release: Kubernetes refused with a clear message
        with pytest.raises(ValueError, match='not available in this release'):
            backend_sel.backend_name()
    monkeypatch.delenv('CAESRBENCH_BACKEND')
    assert backend_sel.backend_name() == ('kube' if backend_sel.kube_available() else 'docker')
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'podman')
    assert backend_sel.backend_name() == 'podman'
    pb = backend_sel.get_backend(start_reaper=False)
    assert isinstance(pb, db.DockerBackend) and pb.runtime == 'podman'
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'unknown-backend')
    with pytest.raises(ValueError):
        backend_sel.backend_name()


def test_quantities():
    assert db.bytes_of('64Mi') == 64 << 20 and db.bytes_of('2Gi') == 2 << 30 and db.bytes_of('500M') == 500_000_000
    assert db.cpus_of('500m') == '0.5' and db.cpus_of('16') == '16'


# ============================================================================ stage 2a: dry cells
# The real environment / evaluation code driven against the fake ``docker`` (no daemon): the
# backend is selected by CAESRBENCH_BACKEND=docker exactly as a run would select it.
import asyncio            # noqa: E402
import base64             # noqa: E402
import io                 # noqa: E402
import tarfile            # noqa: E402
import types              # noqa: E402

from caesrbench.agentpod import load_slots, runner  # noqa: E402
from caesrbench.agentpod import evaluate_common as ec  # noqa: E402
from caesrbench.agentpod import hf_materials  # noqa: E402
from caesrbench.agentpod.environment import AgentPodEnvironment  # noqa: E402
from caesrbench.agentpod.backend_common import wait_ready_watched  # noqa: E402
from caesrbench.agentpod.runtime_layout import Mount, Source  # noqa: E402


def iso_ok(allowed=()):
    return 'WB_ISOLATION_PROBE=' + json.dumps({'allowed': {f'{h}:{p}': 'connected' for h, p in allowed},
                                               'denied': {'1.1.1.1:443': 'OSError ENETUNREACH: [Errno 101] Network is unreachable', '172.17.0.1:2375': 'TimeoutError None: timed out'},
                                               'dns': {'example.com': 'gaierror'}}) + '\n'


def tar_of(name: str, data: bytes) -> str:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.PAX_FORMAT) as tf:
        info = tarfile.TarInfo(name)
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return base64.b64encode(buf.getvalue()).decode()


def tar_names(b64: str) -> list:
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(b64)), mode='r|') as tf:
        return [m.name for m in tf]


@pytest.fixture
def docker_run(fake, monkeypatch, tmp_path):
    """The Docker backend selected through the environment, with every scheduler switch ON
    (they must be ignored), host load slots in tmp, and a fake nvidia-smi (one GPU not qualified)."""
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'docker')
    monkeypatch.setenv('CAESRBENCH_BORROW', '1')
    monkeypatch.setenv('CAESRBENCH_AGENTPOD_ADMISSION_GATE', '1')
    monkeypatch.setenv('CAESRBENCH_AGENTPOD_HF_MATERIALS', '1')
    monkeypatch.setenv('CAESRBENCH_AGENTPOD_LOAD_SLOT_DIR', str(tmp_path / 'slots'))
    monkeypatch.delenv('CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS', raising=False)
    smi = tmp_path / 'bin' / 'nvidia-smi'
    smi.write_text(f'#!{sys.executable} -B\nprint("0, NVIDIA H100 80GB HBM3\\n1, NVIDIA H100 80GB HBM3\\n'
                   f'2, NVIDIA A100-SXM4-80GB\\n3, NVIDIA A100-SXM4-80GB")\n')
    smi.chmod(0o755)
    monkeypatch.setenv('CAESRBENCH_NVIDIA_SMI', str(smi))
    return fake


def test_scheduler_switches_follow_the_backend(docker_run, monkeypatch):
    b = backend(docker_run)
    assert backend_sel.scheduler_present() is False and backend_sel.scheduler_present(b) is False
    assert ec.raw_queue_planner(b) is None and load_slots.admission_gate_enabled() is False
    assert hf_materials.enabled() is False and hf_materials.delivery() == 'host-push'
    assert ec.queue_extension_sec(3) == 0 and ec.load_slot_extension_sec(1) > 0     # host load slots stay
    assert runner.lifetime_limits(types.SimpleNamespace(), 3600, 600)['queue_extension_sec'] == 0
    assert nodes.exclusion_details()['nodes'] == [] and 'no scheduler' in nodes.exclusion_details()['cluster_query']
    assert backend_sel.client_binary() == 'docker'
    fw = ec.firewall_evidence(podspec.build_agent_pod(name='wb-ap-x-a', order_id='x', egress=()))
    assert fw['mode'] == 'docker-network'
    script = backend_sel.probe_script(ec.EGRESS_PROBE)
    assert '10.96.' not in script and "'documentation 192.0.2.1:443': tcp('192.0.2.1', 443)" in script
    from caesrbench.agentpod.tasks import c3_policy_eval, c4_d12_eval
    from caesrbench.agentpod import run_c3
    for text in (runner.NETWORK_PROBE, c4_d12_eval.NET_PROBE, c3_policy_eval.POLICY_PROBE, run_c3.DEMO.read_text(),
                 json.dumps({'targets': [['198.51.100.7', 443, 'kubernetes 198.51.100.7:443']]})):
        out = backend_sel.probe_script(text)      # any cluster service address is replaced
        assert 'kubernetes' in text and '198.51.100.7' not in out and '192.0.2.1' in out
    assert c4_d12_eval.probe_verdict({'documentation_192.0.2.1_443': 'connected'})['ok'] is False
    with pytest.raises(hf_materials.HfMaterialsError):      # never a token into a container here
        hf_materials.pull(b, 'wb-ap-x-a', None, key='k', mount_dest='/m', tree_argv=[], container='loader')
    # the same switches on the Kubernetes path (backend kube): unchanged
    if not backend_sel.kube_available():
        return
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'kube')
    assert backend_sel.scheduler_present() is True and backend_sel.scheduler_present(b) is False
    assert _kube_only('borrow').enabled() is True and load_slots.admission_gate_enabled() is True
    assert ec.queue_extension_sec(1) > 0 and backend_sel.client_binary() == 'kubectl'
    assert backend_sel.probe_script(ec.EGRESS_PROBE) == ec.EGRESS_PROBE
    assert ec.firewall_evidence(podspec.build_agent_pod(name='wb-ap-x-a', order_id='x', egress=()))['mode'] in (
        podspec.FW_MODE_PRELOADED, podspec.FW_MODE_APT)


def test_ports_option_and_kube_output_unchanged():
    kw = dict(name='wb-ap-p1-pol', order_id='p1', egress=())
    plain = podspec.build_agent_pod(**kw)
    assert json.dumps(plain, sort_keys=True) == json.dumps(podspec.build_agent_pod(**kw, ports=()), sort_keys=True)
    assert 'ports' not in plain['spec']['containers'][0]
    m = podspec.build_agent_pod(**kw, ports=[7450])
    assert m['spec']['containers'][0]['ports'] == [{'containerPort': 7450, 'protocol': 'TCP'}]
    assert podspec.check_agent_pod(m) == []
    plan = db.translate_pod(m, uid='u', now=0.0)
    assert plan.own_network == 'caesr-net-wb-ap-p1-pol'
    assert db.translate_pod(plain, uid='u', now=0.0).own_network is None


def test_cell_agent_pod_and_proxy(docker_run, tmp_path):
    """(i) proxy + agent Pod through the real proxy_pod and AgentPodEnvironment code: create, wait
    ready, exec, copy in and out, isolation evidence, delete confirmed by UID."""
    b = backend_sel.get_backend(docker=docker_run.path, state_dir=tmp_path / 'dstate', start_reaper=False,
                                gpus=['0', '1', '2', '3'], gpu_wait_sec=0)
    assert isinstance(b, db.DockerBackend)
    pm = proxy_pod.build_proxy_pod('c1', ['api.example.com'])
    puid = proxy_pod.create_proxy_pod(pm, kube=b)
    proxy_ip = proxy_pod.wait_running(pm['metadata']['name'], puid, kube=b, timeout=5)
    spec = podspec.build_agent_pod(name='wb-ap-c1-agent', order_id='c1', egress=[(proxy_ip, 3128)], gpu_count=1,
                                   node_selector={db.GPU_PRODUCT_KEY: 'NVIDIA-H100-80GB-HBM3'})
    env = AgentPodEnvironment(order_id='c1', pod_spec=spec, kube=b, ready_timeout_sec=10, poll_interval_sec=0.01)
    env.load_gate = True                              # the runner sets it; no permit under Docker
    asyncio.run(env.start())
    assert env.pod_uid and env.queue_planner is None and env.admission_record()['permits'] == []
    assert [a['outcome'] for a in env.start_attempts] == ['ready']
    assert set(env.pvc_uids) == {'wb-ap-c1-agent-work'}
    assert b.gpu_checks['wb-ap-c1-agent']['ok'] is True       # GPU 0 leased: the qualified model
    st = docker_run.state()
    agent = next(c for c in st['containers'].values() if c['Name'] == '/wb-ap-c1-agent.agent')
    assert set(agent['NetworkSettings']['Networks']) == {'caesr-net-wb-ap-c1-proxy'}
    # exec (direct), copy in, copy out
    docker_run.set(exec_rules=[
        {'match': 'WB_ISOLATION_PROBE', 'stdout': iso_ok([(proxy_ip, 3128)])},
        {'match': 'tar -c -f -', 'stdout_b64': tar_of('result.txt', b'result-bytes')},
        {'match': 'echo hi', 'stdout': 'hi\n'}])
    r = asyncio.run(env.exec_argv(['sh', '-c', 'echo hi'], timeout_sec=10))
    assert r.return_code == 0 and r.stdout == 'hi\n'
    asyncio.run(env.put_file_bytes('/work/in.txt', b'payload'))
    up = docker_run.state()['execs'][-1]
    assert up['target'] == 'wb-ap-c1-agent.agent' and tar_names(up['stdin_b64']) == ['in.txt']
    out = tmp_path / 'out' / 'result.txt'
    rec = asyncio.run(env.download_file('/work/result.txt', out))
    assert out.read_bytes() == b'result-bytes' and rec['files'] == 1
    # isolation evidence: the backend probe, neutral probe targets, the network plan
    v = b.probe_isolation('wb-ap-c1-agent', container=podspec.MAIN_CONTAINER)
    assert v['ok'] is True
    cfg = json.loads(docker_run.state()['last_exec'][-1])
    assert ['192.0.2.1', 443] in cfg['denied'] and [proxy_ip, 3128] in cfg['allowed']
    targets = b.neutral_probe_targets('wb-ap-c1-agent')
    assert targets[0] == ['documentation 192.0.2.1:443', '192.0.2.1', 443]
    assert any(t[0].startswith('host-gateway ') and t[2] == 2375 for t in targets)
    ev = b.network_evidence('wb-ap-c1-agent')
    assert ev['egress'] == [[proxy_ip, 3128]] or ev['egress'] == [(proxy_ip, 3128)]
    assert ev['networks'] == ['caesr-net-wb-ap-c1-proxy']
    script = backend_sel.probe_script(runner.NETWORK_PROBE, b)
    assert '10.96.' not in script and 'documentation 192.0.2.1:443' in script and 'sys.argv[3]' in script
    rb = backend_sel.backend_evidence(b)
    assert rb['backend'] == 'docker' and rb['scheduler'] is False and rb['gpu_check']['ok'] is False
    assert 'not the qualified model' in rb['gpu_check']['warning']
    # delete, confirmed by UID (Pod and its volumes), then the proxy
    asyncio.run(env.stop(delete=True))
    assert any(e['event'] == 'deleted' and e['confirmed'] for e in env.events)
    assert all(e['confirmed'] for e in env.events if e['event'] == 'pvc_gone')
    assert proxy_pod.delete_proxy_pod(pm['metadata']['name'], puid, kube=b, timeout=1) is True
    st = docker_run.state()
    assert st['containers'] == {} and st['volumes'] == {} and b.leases.held() == {}
    assert [n['Name'] for n in st['networks'].values()] == [db.EGRESS_NETWORK]
    assert not any('docker.sock' in a or 'type=bind' in a for c in docker_run.calls() for a in c)


def test_cell_evaluation_pod_offline(docker_run, tmp_path):
    """(ii) an evaluation Pod through evaluate_common.start_offline_pod / stop_pod: --network none,
    materials pushed by the host into the running loader, isolation probe, cleanup."""
    b = backend_sel.get_backend(docker=docker_run.path, state_dir=tmp_path / 'dstate', start_reaper=False,
                                gpus=['0', '1', '2', '3'], gpu_wait_sec=0)
    src = tmp_path / 'sub'
    src.mkdir()
    (src / 'answer.json').write_text('{"x": 1}')
    mounts = [Mount('submission', '/stage/submission', True, (Source('dir', src),))]
    run_dir = tmp_path / 'eval'
    run_dir.mkdir()
    ph = ec.Phases(run_dir)
    docker_run.set(hold=['wb-ap-e1-eval.loader'], exec_rules=[
        {'match': 'LOADING', 'stdout': 'LOADING\n'},
        {'match': '/m/.loaded', 'stdout': '1\tsubmission\nMARKED\n', 'exit_container': True},
        {'match': 'WB_ISOLATION_PROBE', 'stdout': iso_ok()}])
    uids: dict = {}
    env = asyncio.run(ec.start_offline_pod(name='wb-ap-e1-eval', order_id='e1', run_id='e1-run', mounts=mounts,
                                           materials_size='1Gi', kube=b, ph=ph, uids=uids, start_timeout_sec=10,
                                           active_deadline_seconds=600, gpu_count=1))
    st = docker_run.state()
    main = next(c for c in st['containers'].values() if c['Name'] == '/wb-ap-e1-eval.agent')
    assert main['nets'] == ['none'] and main['NetworkSettings']['Networks'] == {}
    loads = [e for e in st['execs'] if e['target'] == 'wb-ap-e1-eval.loader' and e['stdin_b64']]
    assert loads and 'answer.json' in ' '.join(tar_names(loads[0]['stdin_b64']))
    events = [json.loads(x) for x in (run_dir / 'phases.jsonl').read_text().splitlines()]
    kinds = [e['event'] for e in events]
    assert 'pod_ready' in kinds and 'isolation_probe' in kinds and 'gpu_check' in kinds
    assert next(e for e in events if e['event'] == 'isolation_probe')['ok'] is True
    assert not any(k.startswith('admission_permit') or k.startswith('hf_materials') for k in kinds)
    assert ec.firewall_evidence(env.pod_spec)['mode'] == 'docker-network'
    # no secret-like value and no token in any container's environment
    for call in docker_run.calls():
        if call[0] == 'create':
            envs = [call[i + 1] for i, a in enumerate(call) if a == '--env']
            assert not any('TOKEN' in e.split('=', 1)[0] or 'KEY' in e.split('=', 1)[0] for e in envs)
    rec = asyncio.run(ec.stop_pod(env, b, 'e1-run'))
    assert rec['all_gone'] is True, rec
    assert docker_run.state()['containers'] == {} and b.leases.held() == {}


def test_cell_evaluation_isolation_failure_fails_closed(docker_run, tmp_path):
    b = backend_sel.get_backend(docker=docker_run.path, state_dir=tmp_path / 'dstate', start_reaper=False,
                                gpus=['0'], gpu_wait_sec=0)
    src = tmp_path / 'sub'
    src.mkdir()
    (src / 'a').write_text('1')
    bad = json.dumps({'allowed': {}, 'denied': {'172.17.0.1:22': 'connected'}, 'dns': {}})
    docker_run.set(hold=['wb-ap-e2-eval.loader'], exec_rules=[
        {'match': 'LOADING', 'stdout': 'LOADING\n'},
        {'match': '/m/.loaded', 'stdout': 'MARKED\n', 'exit_container': True},
        {'match': 'WB_ISOLATION_PROBE', 'stdout': 'WB_ISOLATION_PROBE=' + bad + '\n'}])
    (tmp_path / 'e2').mkdir()
    with pytest.raises(ec.PodStartFailed, match='isolation probe failed'):
        asyncio.run(ec.start_offline_pod(name='wb-ap-e2-eval', order_id='e2', run_id='e2-run',
                                         mounts=[Mount('s', '/stage/s', True, (Source('dir', src),))],
                                         materials_size='1Gi', kube=b, ph=ec.Phases(tmp_path / 'e2'), uids={},
                                         start_timeout_sec=10, active_deadline_seconds=600))
    assert docker_run.state()['containers'] == {}


def test_cell_with_simulator_companion(docker_run, tmp_path):
    """(iii) a simulator companion (GPU, declared port) and a listening Pod declared with ports=,
    reached by the agent / simulator through their own internal networks; egress probe of the
    simulator with the neutral target; upload into the simulator; cleanup."""
    b = backend_sel.get_backend(docker=docker_run.path, state_dir=tmp_path / 'dstate', start_reaper=False,
                                gpus=['0', '1', '2', '3'], gpu_wait_sec=0)
    pm = proxy_pod.build_proxy_pod('s1', ['api.example.com'])
    puid = proxy_pod.create_proxy_pod(pm, kube=b)
    proxy_ip = proxy_pod.wait_running(pm['metadata']['name'], puid, kube=b, timeout=5)
    # a listening Pod that declares its port (policy/target/solver shape)
    pol = podspec.build_agent_pod(name='wb-ap-s1-pol', order_id='s1', egress=(), ports=[7450])
    pol_uid = b.apply(pol)
    pol_ip = wait_ready_watched(b, 'wb-ap-s1-pol', 5)['status']['podIP']
    # the simulator: its GPUs leased by the backend; the selector replaced by the model check
    sm = sim_pod.build_sim_pod(name='wb-ap-s1-sim', order_id='s1', gpu_count=2,
                               node_selector=dict(sim_pod.H100_SELECTOR))
    for c in sm['spec']['containers']:
        assert c.get('ports'), 'the simulator declares its service port'
    sm_uid = b.apply(sm)
    sim_ip = wait_ready_watched(b, 'wb-ap-s1-sim', 5)['status']['podIP']
    assert b.gpu_checks['wb-ap-s1-sim']['ok'] is True            # leases 0,1: qualified
    sim = sim_pod.SimPod(b, 'wb-ap-s1-sim', sm_uid, tmp_path)
    (tmp_path / 'rt').mkdir()
    (tmp_path / 'rt' / 'server.py').write_text('print(1)\n')
    rec = sim.upload_tree(tmp_path / 'rt', '/opt/caesrbench/sim')
    assert rec['dest'] == '/opt/caesrbench/sim'
    assert tar_names(docker_run.state()['execs'][-1]['stdin_b64'])[-1].endswith('server.py')
    docker_run.set(exec_rules=[{'match': 'WB_EGRESS_PROBE', 'stdout': 'WB_EGRESS_PROBE=' + json.dumps(
        {'1.1.1.1:443': 'OSError', 'documentation 192.0.2.1:443': 'OSError', 'dns example.com': 'gaierror'}) + '\n'}])
    out = sim.exec(['/usr/bin/python3', '-I', '-c', backend_sel.probe_script(ec.EGRESS_PROBE, b)], timeout=10)
    assert ec.egress_probe_verdict(out.stdout.decode())['ok'] is True
    assert '192.0.2.1' in docker_run.state()['last_exec'][-1]
    # a second simulator that must reach the listening Pod joins its network
    s2 = sim_pod.build_sim_pod(name='wb-ap-s1-sim2', order_id='s1', gpu_count=1)
    s2['spec']['initContainers'] = [podspec.firewall_container(f'{pol_ip},7450')] + list(
        s2['spec'].get('initContainers') or [])
    s2_uid = b.apply(s2)
    assert b.gpu_checks['wb-ap-s1-sim2']['ok'] is False           # lease 2: an A100, warning only
    # the agent reaches the proxy and the simulator only
    env = AgentPodEnvironment(order_id='s1', pod_spec=podspec.build_agent_pod(
        name='wb-ap-s1-agent', order_id='s1', egress=[(proxy_ip, 3128), (sim_ip, 7443)]), kube=b,
        ready_timeout_sec=10, poll_interval_sec=0.01)
    asyncio.run(env.start())
    st = docker_run.state()
    nets = {c['Name'][1:]: set(c['NetworkSettings']['Networks']) for c in st['containers'].values()
            if c['Config']['Labels'].get('caesr.kind') == 'main'}
    assert nets['wb-ap-s1-agent.agent'] == {'caesr-net-wb-ap-s1-proxy', 'caesr-net-wb-ap-s1-sim'}
    assert nets['wb-ap-s1-pol.agent'] == {'caesr-net-wb-ap-s1-pol'}
    assert any('caesr-net-wb-ap-s1-pol' in n for k, n in nets.items() if k.startswith('wb-ap-s1-sim2.'))
    asyncio.run(env.stop(delete=True))
    for name, uid in (('wb-ap-s1-sim2', s2_uid), ('wb-ap-s1-sim', sm_uid), ('wb-ap-s1-pol', pol_uid),
                      (pm['metadata']['name'], puid)):
        assert b.delete(name, uid) and b.confirm_gone(name, uid, timeout=1, interval=0.01)
    st = docker_run.state()
    assert st['containers'] == {} and st['volumes'] == {} and b.leases.held() == {}


def test_init_failure_retry_runs_on_the_same_host(docker_run, tmp_path):
    """Stage 2b: under Docker a start retry after an init-container failure excludes no node (there
    is one host); every retried attempt records ``retry_on`` = same host, the spec gets no affinity."""
    b = backend_sel.get_backend(docker=docker_run.path, state_dir=tmp_path / 'dstate', start_reaper=False,
                                gpus=['0'], gpu_wait_sec=0)
    docker_run.set(exit={'wb-ap-rt-agent.prep': 3})
    spec = podspec.build_agent_pod(name='wb-ap-rt-agent', order_id='rt', egress=())
    env = AgentPodEnvironment(order_id='rt', pod_spec=spec, kube=b, ready_timeout_sec=5, poll_interval_sec=0.01)
    env.start_retries = 1
    with pytest.raises(Exception):
        asyncio.run(env.start())
    retried = [a for a in env.start_attempts if a.get('retried')]
    assert len(env.start_attempts) == 2 and len(retried) == 1
    assert retried[0]['excluded_node'] is None and retried[0]['retry_on'] == backend_sel.SAME_HOST
    assert 'affinity' not in env.pod_spec['spec'] and nodes.applied(env.pod_spec) == []
    assert backend_sel.retry_placement('n1', b) == {'excluded_node': None, 'retry_on': backend_sel.SAME_HOST}


def test_peer_sweep_and_verdict(fake):
    """Task 2 (stage 2b): peers sharing a network are swept; only allowed address:port may be open."""
    import socket
    ns: dict = {}
    src = db.ISOLATION_PROBE.split("\nr = {")[0]          # the probe's helpers, without running it
    exec(compile(src.replace('c = json.loads(sys.argv[1])', 'c = {}'), 'probe', 'exec'), ns)
    srv = socket.socket()
    srv.bind(('127.0.0.1', 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    try:
        assert ns['sweep']('127.0.0.1', ports=range(port - 3, port + 4)) == [port]
    finally:
        srv.close()
    peer = '172.30.0.3'
    out = {'allowed': {f'{peer}:7443': 'connected'}, 'denied': {}, 'dns': {}, 'peers': {peer: [7443]}}
    assert db.isolation_verdict('WB_ISOLATION_PROBE=' + json.dumps(out))['ok'] is True
    out['peers'] = {peer: [7443, 9443]}
    v = db.isolation_verdict('WB_ISOLATION_PROBE=' + json.dumps(out))
    assert v['ok'] is False and v['unexpected_peer_ports'] == {peer: [9443]}
    # the backend sweeps exactly the other members of the Pod's own networks
    b = backend(fake)
    b.apply(proxy_pod.build_proxy_pod('r6', ['api.example.com']))
    ip = b.get_pod('wb-ap-r6-proxy')['status']['podIP']
    b.apply(podspec.build_agent_pod(name='wb-ap-r6-agent', order_id='r6', egress=[(ip, 3128)]))
    b.wait_ready('wb-ap-r6-agent', 5, interval=0.01)
    assert b.peer_addresses('wb-ap-r6-agent') == [ip]
    agent_ip = b.get_pod('wb-ap-r6-agent')['status']['podIP']
    assert agent_ip in b.peer_addresses('wb-ap-r6-proxy')
    fake.set(exec_stdout='WB_ISOLATION_PROBE=' + json.dumps(
        {'allowed': {f'{ip}:3128': 'connected'}, 'denied': {}, 'dns': {}, 'peers': {ip: [3128]}}) + '\n')
    assert b.probe_isolation('wb-ap-r6-agent')['ok'] is True
    assert json.loads(fake.state()['last_exec'][-1])['peers'] == [ip]


REFUSED = 'ConnectionRefusedError ECONNREFUSED: [Errno 111] Connection refused'
TIMEOUT = 'TimeoutError None: timed out'


def test_forbidden_target_verdict_is_three_valued():
    """Connected and refused/reset fail (a refusal proves reachability); only timeout or no route
    passes; an unknown outcome fails closed. Both probes' output formats are classified."""
    cls = db.connect_outcome
    assert cls('connected') == 'connected'
    for raw in (REFUSED, 'ConnectionResetError ECONNRESET: [Errno 104] Connection reset by peer',
                'ConnectionRefusedError: [Errno 111] Connection refused'):
        assert cls(raw) == 'refused'
    for raw in (TIMEOUT, 'TimeoutError: timed out', 'OSError EHOSTUNREACH: [Errno 113] No route to host',
                'OSError: [Errno 101] Network is unreachable', 'OSError EADDRNOTAVAIL: [Errno 99] x'):
        assert cls(raw) == 'blocked'
    assert cls('OSError') == 'unknown' and cls('') == 'unknown'
    # the probe itself records the errno name (a refusal from a closed local port)
    import socket
    ns: dict = {}
    src = db.ISOLATION_PROBE.split("\nr = {")[0]
    exec(compile(src.replace('c = json.loads(sys.argv[1])', 'c = {}'), 'probe', 'exec'), ns)
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    raw = ns['tcp']('127.0.0.1', port)
    assert 'ECONNREFUSED' in raw and cls(raw) == 'refused'

    def verdict(denied, **kw):
        out = {'allowed': {'172.30.0.2:3128': 'connected'}, 'denied': denied, 'dns': {}}
        return db.isolation_verdict('WB_ISOLATION_PROBE=' + json.dumps(out), **kw)
    v = verdict({'1.1.1.1:443': TIMEOUT, 'fd00:1::1:22': REFUSED, '172.17.0.1:22': 'OSError'})
    assert v['ok'] is False and v['denied_failed'] == ['172.17.0.1:22', 'fd00:1::1:22']
    assert v['denied_outcomes']['fd00:1::1:22'] == 'refused' and 'ipv6_gateway_relaxed' not in v
    assert v['result']['denied']['fd00:1::1:22'] == REFUSED              # raw outcome kept
    assert verdict({'1.1.1.1:443': TIMEOUT})['ok'] is True
    # a relaxation accepts a refusal, and only a refusal, from exactly the listed addresses
    v = verdict({'fd00:1::1:22': REFUSED, '1.1.1.1:443': TIMEOUT}, relaxed=['fd00:1::1'])
    assert v['ok'] is True and v['ipv6_gateway_relaxed']['refused_targets_accepted'] == ['fd00:1::1:22']
    assert verdict({'fd00:1::1:22': 'connected'}, relaxed=['fd00:1::1'])['ok'] is False
    assert verdict({'fd00:2::1:22': REFUSED}, relaxed=['fd00:1::1'])['ok'] is False


def test_ipv6_switch_keeps_old_network_creation_and_relaxes_own_gateway_only(fake, monkeypatch):
    fake.set(daemon_ipv6=True)
    # default: every network is created with --ipv6=false; nothing is relaxed
    b = backend(fake)
    assert b.disable_ipv6 is True
    b.apply(proxy_pod.build_proxy_pod('v1', ['api.example.com']))
    creates = [c for c in fake.calls() if c[:2] == ['network', 'create']]
    assert creates and all('--ipv6=false' in c for c in creates)
    # switch off (site_config): the old creation, and the relaxation is limited and recorded
    monkeypatch.setenv('CAESRBENCH_DOCKER_DISABLE_IPV6', '0')
    import importlib
    from caesrbench import site_config
    importlib.reload(site_config)
    try:
        assert site_config.DOCKER_DISABLE_IPV6 is False
        b2 = backend(fake)
    finally:
        monkeypatch.delenv('CAESRBENCH_DOCKER_DISABLE_IPV6')
        importlib.reload(site_config)
    assert b2.disable_ipv6 is False
    n0 = len(fake.calls())
    b2.apply(proxy_pod.build_proxy_pod('v2', ['api.example.com']))
    b2.apply(proxy_pod.build_proxy_pod('v3', ['api.example.com']))
    creates = [c for c in fake.calls()[n0:] if c[:2] == ['network', 'create']]
    assert creates and not any('--ipv6=false' in c for c in creates)
    ip = b2.get_pod('wb-ap-v2-proxy')['status']['podIP']
    b2.apply(podspec.build_agent_pod(name='wb-ap-v2-agent', order_id='v2', egress=[(ip, 3128)]))
    b2.wait_ready('wb-ap-v2-agent', 5, interval=0.01)
    own =b2.relaxed_ipv6_gateways('wb-ap-v2-agent')
    other = [g for g in b2._gateways() if ':' in g and g not in own]
    assert len(own) == 1 and other                         # the v3 network's IPv6 gateway is not relaxed

    def probe(denied):
        fake.set(exec_stdout='WB_ISOLATION_PROBE=' + json.dumps(
            {'allowed': {f'{ip}:3128': 'connected'}, 'denied': denied, 'dns': {}}) + '\n')
        return b2.probe_isolation('wb-ap-v2-agent')
    v = probe({f'{own[0]}:22': REFUSED, '1.1.1.1:443': TIMEOUT})
    cfg_denied = json.loads(fake.state()['last_exec'][-1])['denied']
    assert [own[0], 22] in cfg_denied and [other[0], 22] in cfg_denied
    assert v['ok'] is True and v['ipv6_disabled'] is False
    assert v['ipv6_gateway_relaxed']['addresses'] == own
    assert v['ipv6_gateway_relaxed']['refused_targets_accepted'] == [f'{own[0]}:22']
    assert probe({f'{other[0]}:22': REFUSED})['ok'] is False
    assert probe({f'{own[0]}:22': 'connected'})['ok'] is False
    ev = b2.network_evidence('wb-ap-v2-agent')
    assert ev['ipv6_disabled'] is False and ev['ipv6_gateway_check_relaxed'] == own
    # with IPv6 disabled the same refusal fails
    fake.set(exec_stdout='WB_ISOLATION_PROBE=' + json.dumps(
        {'allowed': {f'{ip}:3128': 'connected'}, 'denied': {f'{own[0]}:22': REFUSED}, 'dns': {}}) + '\n')
    v = backend(fake).probe_isolation('wb-ap-v2-agent')
    assert v['ok'] is False and 'ipv6_gateway_relaxed' not in v and v['ipv6_disabled'] is True


def test_start_failure_is_terminal(fake):
    """A container the daemon refuses to start: Pod Failed (StartError, daemon message), no retry
    of the start, and the callers' wait loops end at once."""
    msg = 'failed to set up container networking: failed to configure ipv6'
    b = backend(fake)
    fake.set(start_fail={'wb-ap-s1-agent.agent': msg})
    uid = b.apply(podspec.build_agent_pod(name='wb-ap-s1-agent', order_id='s1', egress=()))
    pod = b.get_pod('wb-ap-s1-agent')                      # starts the main container: refused
    st = pod['status']
    assert st['phase'] == 'Failed' and st['reason'] == db.START_ERROR and msg in st['message']
    term = st['containerStatuses'][0]['state']['terminated']
    assert term['reason'] == db.START_ERROR and term['exitCode'] != 0 and msg in term['message']
    for _ in range(3):
        assert b.get_pod('wb-ap-s1-agent')['status']['phase'] == 'Failed'
    assert fake.state()['starts'].count('wb-ap-s1-agent.agent') == 1   # never retried
    t0 = time.monotonic()
    with pytest.raises(db.DockerError, match='StartError'):
        b.wait_ready('wb-ap-s1-agent', 60, interval=0.01)
    # another backend instance (no memory of the call) reads the daemon's State.Error
    assert backend(fake).get_pod('wb-ap-s1-agent')['status']['reason'] == db.START_ERROR
    assert b.delete('wb-ap-s1-agent', uid)
    # the proxy wait loop ends at once with the daemon's message (it used to poll for 900 s)
    probe_b = backend(fake)
    m = proxy_pod.build_proxy_pod('s2', ['api.example.com'])
    main = next(c.docker_name for c in probe_b.plan(m).containers if c.kind == 'main')
    fake.set(start_fail={main: msg}, start_fail_no_state=True)   # only this instance knows
    puid = probe_b.apply(m)
    with pytest.raises(RuntimeError, match='StartError.*failed to configure ipv6'):
        proxy_pod.wait_running('wb-ap-s2-proxy', puid, kube=probe_b, timeout=60)
    assert time.monotonic() - t0 < 30
    # a pure view: the recorded message alone makes the Pod Failed
    c = next(c for c in fake.state()['containers'].values() if c['Name'] == '/' + main)
    assert db.pod_view('wb-ap-s2-proxy', [c], 0.0)['status']['phase'] != 'Failed'
    view = db.pod_view('wb-ap-s2-proxy', [c], 0.0, start_errors={c['Id']: msg})
    assert view['status']['phase'] == 'Failed' and view['status']['reason'] == db.START_ERROR


# ----------------------------------------------------------------------- dt7/dt8 Docker smoke defects
def test_replay_role_translation():
    """The D8 action-replay simulator (role label 'replay', set by evaluate_c3_replay) runs like the other
    simulators: root with the trusted capability set, accepted by the argument check (dt8 E2)."""
    m = sim_pod.build_sim_pod(name='wb-ap-r1-replay', order_id='r1', gpu_count=1)
    m['metadata']['labels'][db.ROLE_KEY] = 'replay'
    plan = db.translate_pod(m, uid='u3r', now=0, gpu_ids=['0'])
    assert db.check_plan(plan) == []
    sim = by_name(plan)['sim']
    assert sim.role == 'replay' and flag(sim.argv, '--user') == ['0:0']
    assert set(flag(sim.argv, '--cap-add')) == set(db.TRUSTED_ROOT_CAPS)
    assert db.SIMULATOR_ROLES <= db.ROOT_ROLES and set(db.CAPS_BY_ROLE) == {'prep'} | db.SIMULATOR_ROLES


def test_every_pod_role_label_is_known_to_the_docker_backend():
    """Every Pod role label the harness writes is a role of the Docker backend (POD_ROLES); simulators are
    exactly the root roles besides the internal seed/prep containers."""
    import re
    from pathlib import Path
    pkg = Path(db.__file__).resolve().parent
    key = re.escape(db.ROLE_KEY)
    pats = [re.compile(rf"'{key}'\]\s*=\s*'([^']+)'"), re.compile(rf"'{key}':\s*'([^']+)'"),
            re.compile(r"ROLE_KEY:\s*'([^']+)'")]
    used = set()
    for f in pkg.rglob('*.py'):
        if f.name == 'docker_backend.py':
            continue
        text = f.read_text(errors='replace')
        for p in pats:
            used |= set(p.findall(text))
    assert {'proxy', 'simulator', 'final-simulator', 'replay'} <= used
    assert used <= db.POD_ROLES, sorted(used - db.POD_ROLES)
    assert db.ROOT_ROLES == {'seed', 'prep'} | db.SIMULATOR_ROLES


def test_simulator_lease_avoids_a_gpu_whose_preflight_failed(tmp_path):
    lm = db.GpuLeases(tmp_path / 'l', ['0', '1'])
    avoid = {'0': {'count': 1, 'uuid': 'GPU-aaaa'}}
    assert lm.acquire('s1', 1, avoid=avoid) == ['1']           # another listed GPU is free: not 0
    assert lm.acquire('pol', 1) == ['0']                        # no avoid set (non-simulators): plain order
    lm.release('s1')
    lm.release('pol')
    lm2 = db.GpuLeases(tmp_path / 'l2', ['0', '1'])
    assert lm2.acquire('holder', 1, avoid={'0': {'count': 1}}) == ['1']   # GPU 1 is taken by someone else...
    assert lm2.acquire('s3', 1, avoid=avoid) == ['0']           # ...only 0 left: a second try on it
    lm2.release('s3')
    stalled = {'0': {'count': db.PREFLIGHT_MAX_FAILURES, 'uuid': 'GPU-aaaa'}}
    with pytest.raises(db.GpuPreflightStalled, match=r'GPU 0 \(GPU-aaaa\).*CAESRBENCH_DOCKER_GPUS'):
        lm2.acquire('s4', 1, avoid=stalled)
    assert set(lm2.held()) == {'1'}                             # nothing leased by the refused attempt


def test_preflight_failure_moves_the_next_simulator_and_stops_on_one_gpu(fake, tmp_path, monkeypatch):
    """dt7 C1: a failed pre-flight on GPU X: the next simulator of this process gets another free listed GPU;
    with no other GPU the second failure on X stops further simulator starts with an error naming X."""
    from caesrbench.agentpod.tasks import c3_simstart
    monkeypatch.setattr(db, 'PREFLIGHT_FAILED', {})
    monkeypatch.setattr(c3_simstart, 'preflight_render',
                        lambda sim, timeout, extra_args=(): {'ok': False, 'gpu_uuid': 'GPU-bad0',
                                                             'reason': 'killed at the time limit'})
    b = backend(fake, gpus=['0', '1'])

    def start(name):
        uid = b.apply(sim_pod.build_sim_pod(name=name, order_id='p1', gpu_count=1))
        return uid, [g for g, r in b.leases.held().items() if r['owner'] == uid]

    uid, got = start('wb-ap-p1-sim1')
    assert got == ['0']
    rec = sim_pod.SimPod(b, 'wb-ap-p1-sim1', uid, tmp_path).preflight_render(75)
    assert rec['docker_gpus_avoided'] == ['0'] and db.PREFLIGHT_FAILED['0'] == {'count': 1, 'uuid': 'GPU-bad0'}
    assert b.delete('wb-ap-p1-sim1', uid)
    uid, got = start('wb-ap-p1-sim2')
    assert got == ['1']                                    # not the failed GPU
    assert b.delete('wb-ap-p1-sim2', uid)
    # a policy container (not a simulator) keeps the plain first-free order
    pol = b.apply(podspec.build_agent_pod(name='wb-ap-p1-pol', order_id='p1', egress=(), gpu_count=1))
    assert b.leases.held()['0']['owner'] == pol
    uid, got = start('wb-ap-p1-sim3')                      # only GPU 1 is free
    assert got == ['1']
    assert b.delete('wb-ap-p1-sim3', uid) and b.delete('wb-ap-p1-pol', pol)
    # one GPU only: a second try on it, then a stop that names it
    monkeypatch.setattr(db, 'PREFLIGHT_FAILED', {})
    one = backend(fake, gpus=['0'])
    b = one
    for n in (1, 2):
        uid, got = start(f'wb-ap-p1-one{n}')
        assert got == ['0']
        sim_pod.SimPod(b, f'wb-ap-p1-one{n}', uid, tmp_path).preflight_render(75)
        assert b.delete(f'wb-ap-p1-one{n}', uid)
    with pytest.raises(db.GpuPreflightStalled, match=r'GPU 0 \(GPU-bad0\).*2 times.*CAESRBENCH_DOCKER_GPUS'):
        start('wb-ap-p1-one3')
    assert b.leases.held() == {}
    # an agent Pod is not refused
    agent = b.apply(podspec.build_agent_pod(name='wb-ap-p1-agent', order_id='p1', egress=(), gpu_count=1))
    assert b.leases.held()['0']['owner'] == agent


def test_preflight_failure_hook_is_docker_only(tmp_path, monkeypatch):
    """Kubernetes (no hook) and test fakes (mock attributes): the pre-flight result is unchanged."""
    from unittest import mock
    from caesrbench.agentpod.tasks import c3_simstart
    monkeypatch.setattr(c3_simstart, 'preflight_render', lambda sim, timeout, extra_args=(): {'ok': False})

    class Kube:
        pass
    for kube in (Kube(), mock.MagicMock()):
        rec = sim_pod.SimPod(kube, 'wb-ap-k-sim', 'u', tmp_path).preflight_render(75)
        assert rec == {'ok': False}


def test_gpu_model_unread_note_once_whatever_gpus(fake, tmp_path, capsys, monkeypatch):
    """dt7 C4: containers on GPU 0, on GPU 1 and on both print the unread-model note once per process."""
    monkeypatch.setattr(db, '_GPU_NOTES_PRINTED', set())
    b = backend(fake, gpus=['0', '1'])
    b.nvidia_smi = str(tmp_path / 'no-such-nvidia-smi')
    for ids in (['0'], ['1'], ['0', '1'], ['1']):
        assert 'could not be read' in b.gpu_model_check(ids)['warning']
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and ': note: ' in err[0]


# ----------------------------------------------------------------------- dt10 Docker evaluation of 40 tasks
def test_set_based_selector(fake):
    """dt10 A4: `key in (a,b)` (sweep after several simulator attempts, evaluate_c2 leftover check) is the union
    of the `key=a`, `key=b` lists, each object once; an unknown form still fails closed."""
    b = backend(fake)
    for run in ('r1-a', 'r1-b', 'r1-c'):
        b.apply(podspec.build_agent_pod(name=f'wb-ap-{run}', order_id='r1', egress=(),
                                        labels={'caesrbench-agentpod-run': run}))
    out = b.run(['get', 'pods,pvc', '-l', 'caesrbench-agentpod-run in (r1-a, r1-b,r1-zz)', '-o', 'name'])
    names = out.stdout.decode().split()
    assert out.returncode == 0 and 'pod/wb-ap-r1-a' in names and 'pod/wb-ap-r1-b' in names
    assert 'pod/wb-ap-r1-c' not in names and len(names) == len(set(names))
    assert b.run(['get', 'pods', '-l', 'caesrbench-agentpod-run notin (r1-a)', '-o', 'name']).returncode != 0
    assert b.run(['get', 'pods', '-l', 'caesrbench-agentpod in (none)', '-o', 'name']).stdout.decode().split() == []


def test_late_egress_accepts_a_refused_allowed_target_only(fake):
    """dt10 A10: the D6.5 execution Pod (label LATE_EGRESS_KEY) may get `refused` from its allowed target (the
    solver listens only after the Pod is ready); a timeout still fails; denied targets are checked as always.
    Without the label a refused allowed target fails."""
    from caesrbench.agentpod import evaluate_common as ec
    assert ec.LATE_EGRESS_LABEL == db.LATE_EGRESS_KEY
    base = {'denied': {'1.1.1.1:443': 'TimeoutError None: timed out'}, 'dns': {'example.com': 'gaierror'}}
    line = lambda allowed, **kw: 'WB_ISOLATION_PROBE=' + json.dumps({**base, 'allowed': allowed, **kw}) + '\n'  # noqa: E731
    refused = {'172.19.0.1:7000': 'ConnectionRefusedError [Errno 111] Connection refused'}
    timeout = {'172.19.0.1:7000': 'TimeoutError None: timed out'}
    assert db.isolation_verdict(line(refused))['ok'] is False
    v = db.isolation_verdict(line(refused), late_egress=True)
    assert v['ok'] is True and v['late_egress_refused'] == ['172.19.0.1:7000']
    assert db.isolation_verdict(line(timeout), late_egress=True)['ok'] is False
    bad = line(refused, denied={'172.17.0.1:22': 'ConnectionRefusedError [Errno 111] Connection refused'})
    assert db.isolation_verdict(bad, late_egress=True)['ok'] is False          # denied half unchanged
    assert db.isolation_verdict(line(refused, dns={'example.com': 'resolved 1.2.3.4'}), late_egress=True)['ok'] is False
    # the backend reads the label from the Pod's main container
    b = backend(fake)
    b.apply(podspec.build_agent_pod(name='wb-ap-l1-sol', order_id='l1', egress=(), ports=[7000]))
    ip = b.get_pod('wb-ap-l1-sol')['status']['podIP']
    b.apply(podspec.build_agent_pod(name='wb-ap-l1-mat', order_id='l1', egress=[(ip, 7000)],
                                    labels={db.LATE_EGRESS_KEY: '1'}))
    fake.set(exec_stdout=line({f'{ip}:7000': refused['172.19.0.1:7000']}))
    assert b.probe_isolation('wb-ap-l1-mat')['ok'] is True
    b.apply(podspec.build_agent_pod(name='wb-ap-l1-plain', order_id='l1', egress=[(ip, 7000)]))
    assert b.probe_isolation('wb-ap-l1-plain')['ok'] is False


def test_late_egress_label_only_without_a_scheduler(monkeypatch, tmp_path):
    """start_offline_pod sets the label only for a Pod with egress and only without a cluster scheduler, so
    Kubernetes Pod specs are unchanged."""
    import inspect
    from caesrbench.agentpod import evaluate_common as ec
    src = inspect.getsource(ec.start_offline_pod)
    assert 'late_egress and egress and not scheduler_present(kube)' in src
    from caesrbench.agentpod.tasks import d6_5
    assert "late_egress=role == 'material'" in inspect.getsource(d6_5)

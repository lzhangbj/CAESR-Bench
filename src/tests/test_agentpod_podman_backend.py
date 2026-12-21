"""Rootless Podman backend tests: selection, Pod translation, safety checks, fake-Podman
lifecycle (netavark network inspect schema, ``configured`` state, host-dir ephemeral volumes,
CDI GPUs, isolation relaxation, one-shot userns, and reaper). No real Podman daemon is used."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from caesrbench.agentpod import backend as backend_sel
from caesrbench.agentpod import docker_backend as db
from caesrbench.agentpod import podspec, proxy_pod

# Simulates Podman (netavark) differences from Docker:
# - newly created containers have State.Status == "configured"
# - ``podman network inspect`` returns lowercase ``name``, ``labels``, ``subnets[].gateway``
#   and omits ``Containers`` (attached container IPs live only in ``podman inspect <cid>``)
# - refuses Docker-only options such as ``--gpus``, ``inhibit_ipv4``, ``enable_icc``, ``volume-subpath``
FAKE_PODMAN = r'''
import hashlib, json, os, shutil, sys, time
STATE, LOG = os.environ['FAKE_PODMAN_STATE'], os.environ['FAKE_PODMAN_LOG']
args = sys.argv[1:]
with open(LOG, 'a') as f:
    f.write(json.dumps(args) + '\n')
try:
    st = json.load(open(STATE))
except FileNotFoundError:
    st = {'containers': {}, 'networks': {}, 'n': 0}

PODMAN_DEFAULT = {'name': 'podman', 'id': 'podman-default', 'labels': {}, 'internal': False,
                  'subnets': [{'subnet': '10.88.0.0/16', 'gateway': '10.88.0.1'}]}

def save():
    json.dump(st, open(STATE + '.tmp', 'w'))
    os.replace(STATE + '.tmp', STATE)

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
    for fl in filters:
        k, eq, v = fl[len('label='):].partition('=')
        if k not in labels or (eq and labels[k] != v):
            return False
    return True

def parse(rest, bools=('--read-only', '--read-only-tmpfs=false', '--internal', '--disable-dns',
                       '--ipv6=false', '-a', '-i', '-f', '-q', '--no-trunc')):
    opts, i = [], 0
    while i < len(rest) and rest[i].startswith('-'):
        if rest[i] in bools:
            opts.append((rest[i], None)); i += 1
        else:
            opts.append((rest[i], rest[i + 1])); i += 2
    return opts, rest[i:]

def find_c(ref):
    for cid, c in st['containers'].items():
        if cid == ref or c['Name'] == '/' + ref:
            return cid
    return None

def find_n(ref):
    for nid, n in st['networks'].items():
        if nid == ref or n['name'] == ref:
            return nid
    return None

cmd, rest = args[0], args[1:]
if cmd == 'unshare':
    if rest[:2] == ['rm', '-rf'] and len(rest) == 3:
        shutil.rmtree(rest[2], ignore_errors=True)
        save(); sys.exit(0)
    die('unsupported unshare')
elif cmd == 'ps':
    opts, _ = parse(rest)
    fl = [v for k, v in opts if k == '--filter']
    print('\n'.join(cid for cid, c in st['containers'].items() if match(c['Config']['Labels'], fl)))
elif cmd == 'inspect':
    out = []
    for ref in rest:
        cid = find_c(ref)
        if cid is None:
            die('no such container: ' + ref)
        out.append(st['containers'][cid])
    print(json.dumps(out))
elif cmd == 'network':
    sub, rest = rest[0], rest[1:]
    opts, pos = parse(rest)
    if sub == 'ls':
        fl = [v for k, v in opts if k == '--filter']
        print('\n'.join(n['name'] for n in st['networks'].values() if match(n['labels'], fl)))
    elif sub == 'create':
        for k, v in opts:
            if k == '-o' and ('inhibit_ipv4' in v or 'enable_icc' in v):
                die('unsupported docker bridge option: ' + v)
            if k == '--ipv6=false':
                die('unexpected --ipv6=false on podman')
        name = pos[0]
        if find_n(name) is not None:
            die('network already exists: ' + name)
        idx = len(st['networks']) + 1
        nid = new_id()
        st['networks'][nid] = {
            'name': name, 'id': nid, 'labels': labels_of(opts),
            'internal': ('--internal', None) in opts,
            'dns_enabled': ('--disable-dns', None) not in opts,
            'subnets': [{'subnet': f'10.89.{idx}.0/24', 'gateway': f'10.89.{idx}.1'}],
            'next': 2,
        }
        print(name)
    elif sub == 'inspect':
        out = []
        for ref in pos:
            if ref == 'podman':
                out.append(PODMAN_DEFAULT); continue
            nid = find_n(ref)
            if nid is None:
                die('no such network: ' + ref)
            n = dict(st['networks'][nid]); n.pop('next', None)
            out.append(n)
        print(json.dumps(out))
    elif sub == 'connect':
        nname, cref = pos[0], pos[1]
        nid, cid = find_n(nname), find_c(cref)
        if nid is None or cid is None:
            die('network connect target missing')
        net = st['networks'][nid]
        ip = net['subnets'][0]['subnet'].rsplit('.', 1)[0] + f'.{net["next"]}'
        net['next'] += 1
        st['containers'][cid]['NetworkSettings']['Networks'][net['name']] = {'IPAddress': ip}
    elif sub == 'disconnect':
        nname, cref = pos[0], pos[1]
        cid = find_c(cref)
        if cid is not None:
            st['containers'][cid]['NetworkSettings']['Networks'].pop(nname, None)
    elif sub == 'rm':
        for ref in pos:
            nid = find_n(ref)
            if nid is not None:
                st['networks'].pop(nid, None)
    else:
        die('unsupported network subcommand: ' + sub)
elif cmd == 'create':
    opts, pos = parse(rest)
    for k, v in opts:
        if k == '--gpus':
            die('podman does not accept --gpus')
        if k == '--mount' and 'volume-subpath' in v:
            die('podman does not accept volume-subpath')
    name = [v for k, v in opts if k == '--name'][0]
    if find_c(name) is not None:
        die('container exists: ' + name)
    net = [v for k, v in opts if k == '--network'][0]
    cid = new_id()
    nets = {}
    if net not in ('none', 'host') and not net.startswith('container:'):
        nid = find_n(net)
        if nid is None:
            die('missing network: ' + net)
        nobj = st['networks'][nid]
        ip = nobj['subnets'][0]['subnet'].rsplit('.', 1)[0] + f'.{nobj["next"]}'
        nobj['next'] += 1
        nets[nobj['name']] = {'IPAddress': ip}
    st['containers'][cid] = {
        'Id': cid, 'Name': '/' + name,
        'Config': {'Image': pos[0], 'Labels': labels_of(opts)},
        'HostConfig': {'NetworkMode': net},
        'State': {'Status': 'configured', 'ExitCode': 0, 'StartedAt': '0001-01-01T00:00:00Z',
                  'FinishedAt': '0001-01-01T00:00:00Z', 'Error': '', 'OOMKilled': False},
        'NetworkSettings': {'Networks': nets},
    }
    print(cid)
elif cmd == 'start':
    opts, pos = parse(rest)
    attach = ('-a', None) in opts
    cid = find_c(pos[0])
    if cid is None:
        die('no such container: ' + pos[0])
    c = st['containers'][cid]
    c['State']['StartedAt'] = now()
    kind = c['Config']['Labels'].get('caesr.kind')
    role = c['Config']['Labels'].get('caesr.role')
    if attach or kind == 'init' or role == 'oneshot':
        c['State']['Status'] = 'exited'
        c['State']['FinishedAt'] = now()
        if attach:
            sys.stdout.write('oneshot-ok\n')
    else:
        c['State']['Status'] = 'running'
elif cmd == 'kill':
    for ref in rest:
        cid = find_c(ref)
        if cid is not None:
            st['containers'][cid]['State']['Status'] = 'exited'
            st['containers'][cid]['State']['FinishedAt'] = now()
elif cmd == 'rm':
    opts, pos = parse(rest)
    for ref in pos:
        cid = find_c(ref)
        if cid is not None:
            st['containers'].pop(cid, None)
elif cmd == 'exec':
    opts, pos = parse(rest)
    # Return synthetic isolation probe output when running ISOLATION_PROBE
    if len(pos) >= 4 and pos[1] == 'python3' and pos[3] == '-c' and 'WB_ISOLATION_PROBE=' in pos[4]:
        cfg = json.loads(pos[5])
        allowed = {f'{h}:{p}': 'connected' for h, p in cfg['allowed']}
        # Simulate rootless netavark: own internal bridge gateway returns ECONNREFUSED;
        # external IPs and default bridge are blocked (timeout/unreachable).
        own_gw = os.environ.get('FAKE_PODMAN_OWN_GW', '')
        denied = {}
        for h, p in cfg['denied']:
            if own_gw and h == own_gw:
                denied[f'{h}:{p}'] = 'ConnectionRefusedError ECONNREFUSED: Connection refused'
            else:
                denied[f'{h}:{p}'] = 'TimeoutError ETIMEDOUT: timed out'
        dns = {h: 'gaierror' for h in cfg['dns']}
        peers = {h: [p for ph, p in cfg['allowed'] if ph == h] for h in cfg.get('peers', ())}
        print('WB_ISOLATION_PROBE=' + json.dumps({'allowed': allowed, 'denied': denied, 'dns': dns, 'peers': peers}))
    else:
        print('exec-ok')
else:
    die('unsupported cmd: ' + cmd)
save()
'''


def _make_fake_podman(tmp_path: Path):
    script = tmp_path / 'fake-podman'
    script.write_text(f'#!{sys.executable}\n' + FAKE_PODMAN)
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    state = tmp_path / 'state.json'
    log = tmp_path / 'calls.jsonl'
    return script, state, log


def _sample_agent_pod(name: str = 'wb-ap-podman-agent', proxy_ip: str = '10.89.1.2') -> dict:
    return podspec.build_agent_pod(
        name=name, order_id='podman-test', egress=[(proxy_ip, 3128)],
        gpu_count=1, cpu='4', memory='8Gi',
    )


def test_backend_selection_podman(monkeypatch, tmp_path):
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'podman')
    monkeypatch.setenv('CAESRBENCH_PODMAN_BIN', '/opt/podman/bin/podman')
    assert backend_sel.backend_name() == 'podman'
    assert backend_sel.is_container_backend() is True
    assert backend_sel.scheduler_present() is False
    assert backend_sel.client_binary() == '/opt/podman/bin/podman'

    b = backend_sel.get_backend(state_dir=tmp_path / 'state', start_reaper=False, gpus=['0'])
    assert isinstance(b, db.DockerBackend)
    assert b.runtime == 'podman'
    assert b.volume_root == (tmp_path / 'state' / 'volumes')
    ev = backend_sel.backend_evidence(b)
    assert ev['backend'] == 'podman'
    assert ev['scheduler'] is False


def test_translate_and_safety_podman(tmp_path):
    vroot = tmp_path / 'vols'
    pod = _sample_agent_pod()
    plan = db.translate_pod(
        pod, uid='u-1', now=1000.0, gpu_ids=['0'],
        resolve_ip=lambda ip: 'caesr-net-wb-ap-proxy',
        docker='podman', runtime='podman', volume_root=vroot,
        resource_limits=False,
    )
    # No seed container needed when volume_root is used on Podman.
    assert [c.kind for c in plan.containers] == ['init', 'main']
    assert db.check_plan(plan, runtime='podman', volume_root=vroot) == []

    main = next(c for c in plan.containers if c.kind == 'main')
    assert '--gpus' not in main.argv
    assert '--device' in main.argv
    assert main.argv[main.argv.index('--device') + 1] == 'nvidia.com/gpu=0'
    assert not any('volume-subpath' in a for a in main.argv)
    # All mounts must be bind mounts strictly under <vroot>/<pod>-<vol>
    mounts = [main.argv[i + 1] for i, a in enumerate(main.argv) if a == '--mount']
    assert mounts
    assert all(m.startswith(f'type=bind,src={vroot.resolve()}/{pod["metadata"]["name"]}-') for m in mounts)

    # Read-only root filesystem (proxy Pod) gets --read-only-tmpfs=false on Podman.
    proxy = proxy_pod.build_proxy_pod('podman-test', ['api.anthropic.com'])
    pplan = db.translate_pod(proxy, uid='u-p', now=1000.0, docker='podman', runtime='podman', volume_root=vroot)
    assert db.check_plan(pplan, runtime='podman', volume_root=vroot) == []
    pmain = next(c for c in pplan.containers if c.kind == 'main')
    assert '--read-only' in pmain.argv
    assert '--read-only-tmpfs=false' in pmain.argv


def test_podman_safety_checks_reject_escapes(tmp_path):
    vroot = tmp_path / 'vols'
    pod = _sample_agent_pod()
    plan = db.translate_pod(
        pod, uid='u-1', now=1000.0, gpu_ids=['0'],
        resolve_ip=lambda ip: 'caesr-net-wb-ap-proxy',
        docker='podman', runtime='podman', volume_root=vroot,
    )
    main = next(c for c in plan.containers if c.kind == 'main')

    # 1. Arbitrary host bind mount outside volume_root is rejected.
    bad_bind = list(main.argv)
    idx = bad_bind.index('--mount')
    bad_bind[idx + 1] = 'type=bind,src=/etc/passwd,dst=/work'
    errs = db.check_docker_args(bad_bind, role='agent', pod_name=plan.name, runtime='podman', volume_root=vroot)
    assert any('bind mounts are refused' in e for e in errs)

    # 2. Traversal via '..' is rejected.
    bad_dotdot = list(main.argv)
    bad_dotdot[idx + 1] = f'type=bind,src={vroot.resolve()}/{plan.name}-ws/../../etc,dst=/work'
    errs = db.check_docker_args(bad_dotdot, role='agent', pod_name=plan.name, runtime='podman', volume_root=vroot)
    assert any('bind mounts are refused' in e for e in errs)

    # 3. Non-CDI --device is rejected.
    bad_dev = list(main.argv)
    didx = bad_dev.index('--device')
    bad_dev[didx + 1] = '/dev/nvidia0'
    errs = db.check_docker_args(bad_dev, role='agent', pod_name=plan.name, runtime='podman', volume_root=vroot)
    assert any('--device /dev/nvidia0 not allowed' in e for e in errs)

    # 4. --gpus is rejected on Podman; --device is rejected on Docker.
    bad_gpus = list(main.argv)
    bad_gpus[didx:didx + 2] = ['--gpus', '"device=0"']
    errs = db.check_docker_args(bad_gpus, role='agent', pod_name=plan.name, runtime='podman', volume_root=vroot)
    assert any('--gpus' in e for e in errs)

    errs_docker = db.check_docker_args(main.argv, role='agent', pod_name=plan.name, runtime='docker')
    assert any('--device' in e or '--read-only-tmpfs=false' in e for e in errs_docker)

    # 5. podman.sock is rejected.
    bad_sock = list(main.argv)
    bad_sock[idx + 1] = 'type=bind,src=/run/user/1000/podman/podman.sock,dst=/work'
    errs = db.check_docker_args(bad_sock, role='agent', pod_name=plan.name, runtime='podman', volume_root=vroot)
    assert any('socket' in e for e in errs)


def test_fake_podman_lifecycle_isolation_and_cleanup(monkeypatch, tmp_path):
    fake, state, log = _make_fake_podman(tmp_path)
    monkeypatch.setenv('FAKE_PODMAN_STATE', str(state))
    monkeypatch.setenv('FAKE_PODMAN_LOG', str(log))

    clock = [1000.0]
    b = db.DockerBackend(
        docker=str(fake), state_dir=tmp_path / 'podman-state', gpus=['0'],
        clock=lambda: clock[0], start_reaper=False, runtime='podman', resource_limits=False,
    )

    # 1. Start proxy Pod (creates own internal --disable-dns network + shared egress network).
    proxy = proxy_pod.build_proxy_pod('podman-test', ['api.anthropic.com'])
    puid = b.apply(proxy)
    pview = b.wait_ready(proxy['metadata']['name'], timeout=10, interval=0.01)
    pip = pview['status']['podIP']
    assert pip.startswith('10.89.')
    assert b._network_for_ip(pip) == db.NETWORK_PREFIX + proxy['metadata']['name']

    # 2. Start agent Pod attached to proxy's network; ``configured`` state advances init -> main.
    agent = _sample_agent_pod(proxy_ip=pip)
    auid = b.apply(agent)
    aview = b.wait_ready(agent['metadata']['name'], timeout=10, interval=0.01)
    assert aview['status']['phase'] == 'Running'
    assert b.peer_addresses(agent['metadata']['name']) == [pip]

    # Verify host-dir volume & subpaths were created directly on disk and tracked as PVC.
    claim = f'{agent["metadata"]["name"]}-work'
    pvc = b.get_pvc(claim)
    assert pvc is not None
    assert b.owned_pvc_uid(claim, auid) == pvc['metadata']['uid']
    assert (b.volume_root / claim / 'work').is_dir()
    assert (b.volume_root / claim / 'logs').is_dir()

    # 3. Isolation probe: rootless netavark gateway refusal is accepted and recorded.
    own_gw = pip.rsplit('.', 1)[0] + '.1'
    monkeypatch.setenv('FAKE_PODMAN_OWN_GW', own_gw)
    verdict = b.probe_isolation(agent['metadata']['name'])
    assert verdict['ok'] is True
    assert own_gw in verdict['podman_rootless_gateway_relaxed']['addresses']
    ev = b.network_evidence(agent['metadata']['name'])
    assert ev['mode'] == 'podman-rootless-network'
    assert own_gw in ev['podman_rootless_gateway_relaxed']

    # 4. Delete agent Pod and confirm containers, volumes and GPU leases are gone.
    assert b.delete(agent['metadata']['name'], auid) is True
    assert b.confirm_gone(agent['metadata']['name'], auid, timeout=5) is True
    assert not (b.volume_root / claim).exists()
    assert b.get_pvc(claim) is None
    assert b.leases.held() == {}

    # 5. Test reaper removes expired proxy Pod (including lowercase network ``labels``).
    clock[0] = 1000.0 + db.MAX_AGE_SEC + db.REAP_GRACE_SEC + 10.0
    rep = b.reap_once()
    assert any(r['uid'] == puid for r in rep['removed_pods'])
    assert b.confirm_gone(proxy['metadata']['name'], puid, timeout=5) is True

    # Confirm ``podman unshare rm -rf`` was invoked for host-dir volume cleanup.
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert any(c[:3] == ['unshare', 'rm', '-rf'] for c in calls)


def test_podman_oneshot_userns_and_cdi(monkeypatch, tmp_path):
    fake, state, log = _make_fake_podman(tmp_path)
    monkeypatch.setenv('FAKE_PODMAN_STATE', str(state))
    monkeypatch.setenv('FAKE_PODMAN_LOG', str(log))

    ro_dir = tmp_path / 'ro'
    rw_dir = tmp_path / 'rw'
    ro_dir.mkdir(); rw_dir.mkdir()

    b = db.DockerBackend(
        docker=str(fake), state_dir=tmp_path / 'podman-state', gpus=['0'],
        start_reaper=False, runtime='podman', resource_limits=False, userns='auto',
        single_uid=False,
    )
    rec = b.run_oneshot(
        name_hint='c4-check', command=['/bin/true'],
        mounts=[db.OneShotMount(str(ro_dir), '/in', writable=False),
                db.OneShotMount(str(rw_dir), '/out', writable=True)],
        workdir='/out', timeout=10, user='1000:1000', gpus=1,
    )
    assert rec['exit_code'] == 0
    assert rec['cleanup']['confirmed_gone'] is True
    assert '--read-only-tmpfs=false' in rec['argv']
    assert '--userns' in rec['argv']
    assert rec['argv'][rec['argv'].index('--userns') + 1] == 'keep-id:uid=1000,gid=1000'
    assert '--device' in rec['argv']
    assert rec['argv'][rec['argv'].index('--device') + 1] == 'nvidia.com/gpu=0'
    assert '--gpus' not in rec['argv']
    assert b.leases.held() == {}


def test_podman_single_uid_mode(tmp_path):
    vroot = tmp_path / 'vols'
    pod = _sample_agent_pod()
    plan = db.translate_pod(
        pod, uid='u-s1', now=1000.0, gpu_ids=['0'],
        resolve_ip=lambda ip: 'caesr-net-wb-ap-proxy',
        docker='podman-wrapper', runtime='podman', volume_root=vroot,
        resource_limits=False, single_uid=True,
    )
    assert db.check_plan(plan, runtime='podman', volume_root=vroot, single_uid=True) == []
    # Without single_uid=True, running agent as 0:0 is still refused!
    assert db.check_plan(plan, runtime='podman', volume_root=vroot, single_uid=False) != []
    prep = next(c for c in plan.containers if c.role == 'prep')
    assert not any('chown 1000:1000' in a for a in prep.argv)
    assert any('chown 0:0' in a for a in prep.argv)
    main = next(c for c in plan.containers if c.kind == 'main')
    assert main.argv[main.argv.index('--user') + 1] == '0:0'
    assert '--cap-drop' in main.argv and main.argv[main.argv.index('--cap-drop') + 1] == 'ALL'


def test_expected_agent_uid_and_conformance_single_uid(tmp_path):
    from types import SimpleNamespace
    from caesrbench.agentpod import backend, conformance

    assert backend.expected_agent_uid(SimpleNamespace(runtime='podman', single_uid=True)) == 0
    assert backend.expected_agent_uid(SimpleNamespace(runtime='podman', single_uid=False)) == 1000
    assert backend.expected_agent_uid(SimpleNamespace(runtime='docker', single_uid=True)) == 1000
    assert backend.expected_agent_uid(None) == 1000

    # Conformance accepts uid=0 only when single_uid=True is recorded and manifest still requests 1000.
    rdir = tmp_path / 'run'
    rdir.mkdir()
    (rdir / 'agent_pod.json').write_text(json.dumps({
        'spec': {'containers': [{'name': 'agent', 'securityContext': {'runAsUser': 1000}}]},
    }))
    (rdir / 'cli_version.json').write_text(json.dumps({'rc': 0, 'uid': '0', 'single_uid': True}))
    run_obj = SimpleNamespace(dir=rdir)
    status, msg = conformance.uid_1000(run_obj)
    assert status == conformance.PASS
    assert 'single-UID' in msg

    (rdir / 'cli_version.json').write_text(json.dumps({'rc': 0, 'uid': '0'}))
    status2, _ = conformance.uid_1000(run_obj)
    assert status2 == conformance.FAIL


def test_podman_egress_network_disables_dns(monkeypatch, tmp_path):
    fake, state, log = _make_fake_podman(tmp_path)
    monkeypatch.setenv('FAKE_PODMAN_STATE', str(state))
    monkeypatch.setenv('FAKE_PODMAN_LOG', str(log))

    b = db.DockerBackend(
        docker=str(fake), state_dir=tmp_path / 'podman-state', gpus=['0'],
        start_reaper=False, runtime='podman', resource_limits=False, single_uid=True,
    )
    b._ensure_egress_network()
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    create_calls = [c for c in calls if c[:2] == ['network', 'create'] and db.EGRESS_NETWORK in c]
    assert create_calls, 'expected network create for caesr-egress'
    assert '--disable-dns' in create_calls[0]

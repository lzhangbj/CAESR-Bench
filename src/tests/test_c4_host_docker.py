"""C4 release calls on the Docker backend: ``c4_host.run_entry`` in a one-shot container
(``DockerBackend.run_oneshot``) against a recording fake ``docker``. No Docker daemon, no release
interpreter: the fake runs a test-supplied script in place of the container, seeing only what
the bind mounts give it (read-only binds are enforced)."""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from caesrbench.agentpod import docker_backend as db
from caesrbench.agentpod.tasks import c4_host
from caesrbench.agentpod.tasks.c4_release import Release

RECORDED = '/workspace/rec/releases/D10.5'

FAKE_DOCKER = r'''
import json, os, sys, time, hashlib
STATE, LOG = os.environ['FAKE_DOCKER_STATE'], os.environ['FAKE_DOCKER_LOG']
args = sys.argv[1:]
with open(LOG, 'a') as f:
    f.write(json.dumps(args) + '\n')
def load():
    try:
        return json.load(open(STATE))
    except FileNotFoundError:
        return {'containers': {}, 'n': 0}
st = load()
def save():
    json.dump(st, open(STATE + '.tmp', 'w')); os.replace(STATE + '.tmp', STATE)
def die(msg, rc=1):
    sys.stderr.write(msg + '\n'); save(); sys.exit(rc)
def parse(rest, bools=('--read-only', '-a', '-f', '-q', '--no-trunc')):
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
def labels_of(opts):
    return dict(v.split('=', 1) for k, v in opts if k == '--label')
cmd, rest = args[0], args[1:]
if cmd == 'create':
    opts, pos = parse(rest)
    if st.get('create_fail'):
        die('Error response from daemon: ' + st['create_fail'])
    st['n'] += 1
    cid = hashlib.sha256(str(st['n']).encode()).hexdigest()
    mounts = []
    for k, v in opts:
        if k == '--mount':
            f = dict(p.partition('=')[::2] for p in v.split(','))
            mounts.append({'src': f['src'], 'dst': f['dst'], 'ro': 'readonly' in f})
            if not os.path.exists(f['src']):
                die('Error response from daemon: invalid mount config: bind source path does not exist: ' + f['src'])
    st['containers'][cid] = {'Id': cid, 'Name': '/' + dict(opts)['--name'], 'argv': rest, 'mounts': mounts,
                             'user': dict(opts).get('--user'), 'workdir': dict(opts).get('--workdir'),
                             'Config': {'Labels': labels_of(opts)}, 'command': pos[1:],
                             'State': {'Status': 'created', 'ExitCode': 0, 'OOMKilled': False}}
    print(cid)
elif cmd == 'start':
    opts, pos = parse(rest)
    cid = find(pos[0])
    c = st['containers'][cid]
    c['State']['Status'] = 'running'
    save()
    mounts = sorted(c['mounts'], key=lambda m: len(m['dst']), reverse=True)
    def host(path, write=False):
        for m in mounts:
            if path == m['dst'] or path.startswith(m['dst'].rstrip('/') + '/'):
                if write and m['ro']:
                    raise PermissionError('read-only bind: ' + path)
                return m['src'] + path[len(m['dst']):]
        raise FileNotFoundError('not mounted in the container: ' + path)
    def killed():
        return load()['containers'][cid]['State']['Status'] == 'exited'
    command = c['command']
    py = command[5:]                       # after (/bin/sh) -c WRAPPER c4-entry <python> <call>
    open(host(command[4] + '/interpreter_version.txt', True), 'w').write('Python 3.12.14\n')
    env = {'host': host, 'killed': killed, 'argv': py, 'container': c, 'code': 0, 'json': json, 'os': os,
           'time': time}
    exec(open(os.environ['FAKE_DOCKER_SCRIPT']).read(), env)
    st = load()
    c = st['containers'][cid]
    if c['State']['Status'] != 'exited':
        c['State'].update(Status='exited', ExitCode=env['code'])
    save()
    sys.exit(c['State']['ExitCode'])
elif cmd == 'kill':
    for ref in rest:
        st['containers'][find(ref)]['State'].update(Status='exited', ExitCode=137)
elif cmd == 'rm':
    opts, pos = parse(rest)
    for ref in pos:
        cid = find(ref)
        if cid:
            del st['containers'][cid]
elif cmd == 'ps':
    opts, _ = parse(rest)
    fl = [v[len('label='):] for k, v in opts if k == '--filter']
    def ok(c):
        lab = c['Config']['Labels']
        return all(f.partition('=')[0] in lab and (not f.partition('=')[1] or lab[f.partition('=')[0]] == f.partition('=')[2])
                   for f in fl)
    print('\n'.join(cid for cid, c in st['containers'].items() if ok(c)))
elif cmd == 'inspect':
    out = []
    for ref in rest:
        cid = find(ref)
        if cid is None:
            die('Error: No such object: ' + ref)
        out.append(st['containers'][cid])
    print(json.dumps(out))
else:
    die('fake docker: unsupported ' + cmd, 2)
save()
'''

# The script reads the request at the container's paths and writes the results there.
ENTRY_OK = r'''
req = json.load(open(host(argv[5])))
out = {'ok': True, 'seen_release': req['release'].replace('/', '|'), 'worker': req['release'] + '/controller/worker.py',
       'cwd': container['workdir']}
for key in ('file',):
    if key in req:
        out['file_bytes'] = open(host(req[key])).read()
        try:
            open(host(req[key], True), 'a')
        except PermissionError:
            out['file_read_only'] = True
json.dump(out, open(host(argv[6], True), 'w'))
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    exe = bindir / 'docker'
    exe.write_text(f'#!{sys.executable} -B\n' + FAKE_DOCKER)
    exe.chmod(0o755)
    monkeypatch.setenv('FAKE_DOCKER_STATE', str(tmp_path / 'state.json'))
    monkeypatch.setenv('FAKE_DOCKER_LOG', str(tmp_path / 'calls.jsonl'))
    monkeypatch.setenv('FAKE_DOCKER_SCRIPT', str(tmp_path / 'script.py'))
    real = shutil.which('docker')
    if real:
        monkeypatch.setenv(db.NO_DOCKER_ENV, os.path.realpath(real))

    class F:
        path = str(exe)
        root = tmp_path

        @staticmethod
        def script(text):
            (tmp_path / 'script.py').write_text(text)

        @staticmethod
        def state():
            return json.loads((tmp_path / 'state.json').read_text())

        @staticmethod
        def set(**kw):
            p = tmp_path / 'state.json'
            s = json.loads(p.read_text()) if p.exists() else {'containers': {}, 'n': 0}
            s.update(kw)
            p.write_text(json.dumps(s))

        @staticmethod
        def calls():
            p = tmp_path / 'calls.jsonl'
            return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

        @staticmethod
        def create_argv():
            return ['docker'] + next(c for c in F.calls() if c[0] == 'create')

        @staticmethod
        def backend(**kw):
            kw.setdefault('gpus', ['0', '1'])
            kw.setdefault('gpu_wait_sec', 0)
            return db.DockerBackend(docker=str(exe), state_dir=tmp_path / 'dstate', start_reaper=False, **kw)

    F.script(ENTRY_OK)
    return F


def make_release(root: Path) -> Release:
    site = root / 'site' / 'D10.5'
    (site / 'runtime/python/bin').mkdir(parents=True)
    (site / 'runtime/python/bin/python3.12').write_text('#!/bin/false\n')
    (site / 'controller').mkdir()
    (site / 'controller/worker.py').write_text('# worker\n')
    (site / 'release.json').write_text(json.dumps({'root': RECORDED, 'task_id': 'D10.5'}))
    sha = hashlib.sha256((site / 'release.json').read_bytes()).hexdigest()
    return Release(task_id='D10.5', root=site, public=site / 'public', python_tree=site / 'runtime/python',
                   python=site / 'runtime/python/bin/python3.12', cuda=site / 'cuda',
                   private_cases=site / 'private/D10.5.json', static_config={}, release_sha256=sha,
                   verified_sha256='0' * 64)


def opts(argv):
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
    return [v for k, v in opts(argv)[0] if k == name]


def mounts_of(argv):
    res = {}
    for m in flag(argv, '--mount'):
        f = dict(p.partition('=')[::2] for p in m.split(','))
        res[f['dst']] = (f['src'], 'ro' if 'readonly' in f else 'rw', f['type'])
    return res


def test_validate_plan_mounts_user_network_and_release_path(fake, tmp_path):
    rel = make_release(tmp_path)
    sub = tmp_path / 'run' / 'sub'
    sub.mkdir(parents=True)
    (sub / 'diagnosis.json').write_text('{"x": 1}')
    call = tmp_path / 'run' / 'sub.validate' / 'call'
    out = c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': 'D10.5',
                                              'file': str(sub / 'diagnosis.json')}, call, backend=fake.backend())
    argv = fake.create_argv()
    assert db.check_oneshot_args(argv, name=flag(argv, '--name')[0]) == []
    assert flag(argv, '--network') == ['none']
    assert flag(argv, '--cap-drop') == ['ALL'] and not flag(argv, '--cap-add')
    assert flag(argv, '--security-opt') == ['no-new-privileges=true']
    assert ('--read-only', None) in opts(argv)[0]
    assert flag(argv, '--user') == (['1000:1000'] if os.geteuid() == 0 else [f'{os.geteuid()}:{os.getegid()}'])
    assert flag(argv, '--tmpfs') and flag(argv, '--tmpfs')[0].startswith('/tmp:')
    assert not flag(argv, '--gpus') and not flag(argv, '--env')
    assert flag(argv, '--workdir') == [str(call)]
    m = mounts_of(argv)
    assert all(t == 'bind' for _, _, t in m.values())
    assert m[RECORDED] == (str(rel.root), 'ro', 'bind')                # the release at its recorded directory
    assert m[c4_host.ENTRY_MOUNT][1] == 'ro'
    assert m[str(sub / 'diagnosis.json')][1] == 'ro'                     # staged input at its own path
    assert m[str(sub / 'diagnosis.json')][0] != str(sub / 'diagnosis.json')
    assert [d for d, (_, mode, _) in m.items() if mode == 'rw'] == [str(call)]
    # the release interpreter at its recorded path runs the staged entry
    _, pos = opts(argv)
    assert pos[0] == 'caesr-base' or pos[0] == db.default_image_for('oneshot')
    assert pos[1:4] == ['-c', c4_host.WRAPPER, 'c4-entry'] and flag(argv, '--entrypoint') == ['/bin/sh']
    assert pos[4:] == [RECORDED + '/runtime/python/bin/python3.12', str(call), RECORDED + '/runtime/python/bin/python3.12',
                       '-I', '-B', c4_host.ENTRY_MOUNT + '/c4_entry.py', 'validate', f'{call}/in.json',
                       f'{call}/out.json']
    # the container saw the recorded release path; results below it map back to this site
    assert out['seen_release'] == RECORDED.replace('/', '|')
    assert out['worker'] == str(rel.root / 'controller/worker.py')
    assert out['file_bytes'] == '{"x": 1}' and out['file_read_only'] is True
    rec = out['host_call']
    assert rec['route'] == 'docker-oneshot' and rec['interpreter_version'] == 'Python 3.12.14'
    assert rec['container']['cleanup'] == {'removed': True, 'confirmed_gone': True}
    assert fake.state()['containers'] == {}
    assert not (call / '.oneshot').exists()
    assert json.loads((call / 'in.json').read_text())['release'] == str(rel.root)    # host record unchanged
    assert json.loads((call / 'host_call.json').read_text())['exit_code'] == 0
    assert json.loads((call / 'out.json').read_text())['ok'] is True


JUDGE = r'''
req = json.load(open(host(argv[5])))
work = req['work_dir']
os.makedirs(host(work + '/development', True))
open(host(work + '/report.json', True), 'w').write('{"score": 7}')
fd = os.open(host(work + '/development/private.json', True), os.O_WRONLY | os.O_CREAT, 0o600)
os.write(fd, open(host(req['case_table']['path'])).read().encode()); os.close(fd)
json.dump({'ok': True, 'status': 'completed', 'score': 7.0, 'report': work + '/report.json'},
          open(host(argv[6], True), 'w'))
'''


def judge_inputs(tmp_path):
    run = tmp_path / 'run'
    (run / 'submission').mkdir(parents=True)
    (run / 'submission' / 'diagnosis.json').write_text('{}')
    priv = tmp_path / 'private'
    priv.mkdir()
    (priv / 'table.json').write_text('{"truth": 1}')
    (priv / 'table.json').chmod(0o600)
    return run, {'release': None, 'task_id': 'D10.5', 'file': str(run / 'submission/diagnosis.json'),
                 'work_dir': str(run / 'judge'), 'case_table': {'path': str(priv / 'table.json'), 'sha256': 'x'}}


def test_judge_output_copied_back_and_inputs_read_only(fake, tmp_path):
    rel = make_release(tmp_path)
    run, payload = judge_inputs(tmp_path)
    payload['release'] = str(rel.root)
    fake.script(JUDGE)
    out = c4_host.run_entry(rel, 'judge', payload, run / 'judge_call', backend=fake.backend())
    assert out['score'] == 7.0 and out['report'] == str(run / 'judge/report.json')
    assert (run / 'judge/report.json').read_text() == '{"score": 7}'
    p = run / 'judge/development/private.json'
    assert p.read_text() == '{"truth": 1}' and oct(p.stat().st_mode & 0o777) == '0o600'
    m = mounts_of(fake.create_argv())
    assert [d for d, (_, mode, _) in m.items() if mode == 'rw'] == [str(run)]       # deepest common directory
    for path in (payload['file'], payload['case_table']['path']):
        assert m[path][1] == 'ro'
    assert not (run / 'judge_call/.oneshot').exists()
    assert out['host_call']['inputs'] == {payload['file']: 'staged', payload['case_table']['path']: 'staged'}


def test_output_link_is_refused(fake, tmp_path):
    rel = make_release(tmp_path)
    run, payload = judge_inputs(tmp_path)
    payload['release'] = str(rel.root)
    fake.script(r'''
req = json.load(open(host(argv[5])))
os.makedirs(host(req['work_dir'], True))
os.symlink('/etc/passwd', host(req['work_dir'] + '/report.json', True))
json.dump({'ok': True, 'status': 'completed', 'score': 1.0}, open(host(argv[6], True), 'w'))
''')
    with pytest.raises(c4_host.C4HostError, match='is a link'):
        c4_host.run_entry(rel, 'judge', payload, run / 'judge_call', backend=fake.backend())
    assert not (run / 'judge/report.json').exists()
    assert fake.state()['containers'] == {}
    assert not (run / 'judge_call/.oneshot').exists()


def test_oversize_and_linked_out_json_are_refused(fake, tmp_path, monkeypatch):
    rel = make_release(tmp_path)
    monkeypatch.setattr(c4_host, 'OUT_JSON_MAX', 64)
    fake.script(r'''
json.dump({'ok': True, 'pad': 'x' * 1000}, open(host(argv[6], True), 'w'))
''')
    with pytest.raises(c4_host.C4HostError, match='more than 64 bytes'):
        c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': 'D12.1'}, tmp_path / 'c1',
                          timeout=30, backend=fake.backend())
    fake.script(r'''
os.symlink('/etc/hostname', host(argv[6], True))
''')
    with pytest.raises(c4_host.C4HostError, match='linked'):
        c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': 'D12.1'}, tmp_path / 'c2',
                          timeout=30, backend=fake.backend())
    fake.script(r'''
open(host(argv[6], True), 'w').write('[1, 2]')
''')
    with pytest.raises(c4_host.C4HostError, match='not a JSON object'):
        c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': 'D12.1'}, tmp_path / 'c3',
                          timeout=30, backend=fake.backend())
    assert fake.state()['containers'] == {}


def test_output_bound(fake, tmp_path, monkeypatch):
    rel = make_release(tmp_path)
    run, payload = judge_inputs(tmp_path)
    payload['release'] = str(rel.root)
    fake.script(JUDGE)
    monkeypatch.setattr(c4_host, 'OUTPUT_MAX_BYTES', 5)
    with pytest.raises(c4_host.C4HostError, match='container output exceeds its bound'):
        c4_host.run_entry(rel, 'judge', payload, run / 'judge_call', backend=fake.backend())


def test_entry_error_and_timeout_clean_up(fake, tmp_path):
    rel = make_release(tmp_path)
    fake.script(r'''
json.dump({'ok': False, 'error_kind': 'internal', 'error': 'ValueError: boom'}, open(host(argv[6], True), 'w'))
code = 2
''')
    with pytest.raises(c4_host.C4HostError, match='exit 2: ValueError: boom'):
        c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': 'D12.1'}, tmp_path / 'e1',
                          timeout=30, backend=fake.backend())
    assert json.loads((tmp_path / 'e1/out.json').read_text())['error'] == 'ValueError: boom'
    fake.script(r'''
t = time.monotonic()
while not killed() and time.monotonic() - t < 60:
    time.sleep(0.2)
''')
    with pytest.raises(c4_host.C4HostError, match='timed out after 2 s'):
        c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': 'D12.1'}, tmp_path / 'e2',
                          timeout=2, backend=fake.backend())
    calls = fake.calls()
    assert any(c[0] == 'kill' for c in calls) and calls[-2][0] == 'rm' and calls[-1][0] == 'ps'
    rec = json.loads((tmp_path / 'e2/host_call.json').read_text())
    assert rec['timed_out'] is True and rec['container']['cleanup']['confirmed_gone'] is True
    assert fake.state()['containers'] == {} and not (tmp_path / 'e2/.oneshot').exists()


def test_create_failure_is_a_host_error(fake, tmp_path):
    rel = make_release(tmp_path)
    fake.set(create_fail='no such image: caesr-base')
    with pytest.raises(c4_host.C4HostError, match='one-shot container failed.*no such image'):
        c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': 'D12.1'}, tmp_path / 'f1',
                          timeout=30, backend=fake.backend())
    assert not (tmp_path / 'f1/.oneshot').exists()


def test_inout_case_dir_and_fact_inputs(fake, tmp_path):
    rel = make_release(tmp_path)
    run = tmp_path / 'run'
    case = run / 'cases' / 'case_0'
    (case / 'session').mkdir(parents=True)
    (case / 'frozen_result.json').write_text('old')
    (case / 'session' / 'private_target.json').write_text('{"p": 1}')
    (case / 'session' / 'private_target.json').chmod(0o600)
    pods = run / 'pods' / 'case_0_a1'
    (pods / 'files').mkdir(parents=True)
    (pods / 'files' / 'ledger.json').write_text('{"cost": 3}')
    facts = {'result_file': None, 'target': {'ledger': str(pods / 'files/ledger.json'),
                                             'failure': str(pods / 'files/missing.json')}}
    fake.script(r'''
req = json.load(open(host(argv[5])))
case = req['case_dir']
os.unlink(host(case + '/frozen_result.json', True))
ledger = open(host(req['facts']['target']['ledger'])).read()
open(host(case + '/session/private_cost.json', True), 'w').write(ledger)
open(host(case + '/report.json', True), 'w').write(open(host(case + '/session/private_target.json')).read())
json.dump({'ok': True, 'row': {'status': 'ok'}, 'row_file': case + '/report.json'}, open(host(argv[6], True), 'w'))
''')
    out = c4_host.run_entry(rel, 'd12_case_row', {'release': str(rel.root), 'task_id': 'D12.1', 'facts': facts,
                                                  'case_dir': str(case)}, pods / 'row_call', backend=fake.backend())
    assert out['row'] == {'status': 'ok'}
    assert not (case / 'frozen_result.json').exists()
    assert (case / 'session/private_cost.json').read_text() == '{"cost": 3}'
    assert (case / 'report.json').read_text() == '{"p": 1}'
    assert sorted(p.name for p in case.parent.iterdir()) == ['case_0']        # no leftover swap directories
    assert out['host_call']['inputs'] == {str(pods / 'files/ledger.json'): 'staged',
                                          str(pods / 'files/missing.json'): 'missing'}
    m = mounts_of(fake.create_argv())
    assert m[str(pods / 'files/ledger.json')][1] == 'ro' and m[str(run)][1] == 'rw'


def test_submission_links_stay_links_inside_the_container(fake, tmp_path):
    rel = make_release(tmp_path)
    sub = tmp_path / 'subcopy'
    (sub / 'pkg').mkdir(parents=True)
    (sub / 'pkg' / 'a.py').write_text('x = 1\n')
    os.symlink('/etc/passwd', sub / 'pkg' / 'evil')
    os.mkfifo(sub / 'pkg' / 'pipe')
    fake.script(r'''
req = json.load(open(host(argv[5])))
d = host(req['dir'] + '/pkg')
out = {'ok': True, 'link': os.readlink(d + '/evil'), 'pipe_is_fifo': __import__('stat').S_ISFIFO(os.lstat(d + '/pipe').st_mode),
       'a': open(d + '/a.py').read()}
json.dump(out, open(host(argv[6], True), 'w'))
''')
    out = c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': 'D12.1', 'dir': str(sub)},
                            tmp_path / 'v' / 'call', backend=fake.backend())
    assert out['link'] == '/etc/passwd' and out['pipe_is_fifo'] is True and out['a'] == 'x = 1\n'


def test_refusals_before_any_container(fake, tmp_path):
    rel = make_release(tmp_path)
    run, payload = judge_inputs(tmp_path)
    payload['release'] = str(rel.root)
    (run / 'judge').mkdir()
    with pytest.raises(c4_host.C4HostError, match='exists already'):
        c4_host.run_entry(rel, 'judge', payload, run / 'judge_call', backend=fake.backend())
    with pytest.raises(c4_host.C4HostError, match='no container plan'):
        c4_host.run_entry(rel, 'something', {'release': str(rel.root)}, tmp_path / 'x1', timeout=5,
                          backend=fake.backend())
    with pytest.raises(c4_host.C4HostError, match='normalized absolute path'):
        c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'file': 'relative.json'}, tmp_path / 'x2',
                          backend=fake.backend())
    root_payload = dict(payload, work_dir='/judge-out')        # common directory '/': refused
    with pytest.raises(c4_host.C4HostError, match='writable root'):
        c4_host.run_entry(rel, 'judge', root_payload, run / 'judge_call2', backend=fake.backend())
    inside = dict(payload, file=str(run / 'judge_call3' / 'x' / 'in.json'))
    with pytest.raises(c4_host.C4HostError, match='lies in an output path'):
        c4_host.run_entry(rel, 'judge', dict(inside, work_dir=str(run / 'judge_call3' / 'x')), run / 'judge_call4',
                          backend=fake.backend())
    assert fake.calls() == []
    (rel.root / 'release.json').write_text('{"root": "/elsewhere/D10.5"}')
    with pytest.raises(c4_host.C4HostError, match='changed since'):
        c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root)}, tmp_path / 'x3', timeout=5,
                          backend=fake.backend())


def test_non_root_controller_runs_as_its_own_user(fake, tmp_path, monkeypatch):
    rel = make_release(tmp_path)
    monkeypatch.setattr(c4_host.os, 'geteuid', lambda: 4321)
    monkeypatch.setattr(c4_host.os, 'getegid', lambda: 4322)
    c4_host.run_entry(rel, 'd12_info', {'release': str(rel.root), 'task_id': 'D12.1'}, tmp_path / 'n1',
                      timeout=30, backend=fake.backend())
    assert flag(fake.create_argv(), '--user') == ['4321:4322']


def test_backend_selection_keeps_the_host_route_for_kube(monkeypatch):
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'docker')
    assert c4_host._docker_selected() is True
    from caesrbench.agentpod import backend as sel
    if sel.kube_available():
        monkeypatch.setenv('CAESRBENCH_BACKEND', 'kube')
        assert c4_host._docker_selected() is False


def test_run_oneshot_gpu_lease_and_release(fake, tmp_path):
    fake.script('')
    b = fake.backend()
    src = tmp_path / 'out'
    src.mkdir()
    run = b.run_oneshot(name_hint='gpu test', command=['/bin/true', 'x', 'y', 'z', 'w', str(src)],
                        mounts=[db.OneShotMount(str(src), str(src), writable=True)], workdir=str(src), timeout=30,
                        user='1000:1000', gpus=1)
    assert run['gpus'] == ['0'] and run['exit_code'] == 0
    argv = fake.create_argv()
    assert flag(argv, '--gpus') == ['"device=0"']
    assert b.leases.held() == {}
    assert run['name'].startswith(db.NAME_PREFIX + 'gpu-test-')


@pytest.mark.parametrize('change,needle', [
    (lambda a: a + ['--mount', 'type=bind,src=/srv/x,dst=/x'], 'exactly one writable mount'),
    (lambda a: a + ['--mount', 'type=bind,src=/var/run/docker.sock,dst=/s,readonly'], 'socket'),
    (lambda a: a + ['--mount', 'type=volume,src=v,dst=/v,readonly'], 'bind only'),
    (lambda a: a + ['--mount', 'type=bind,src=/etc,dst=/e,readonly'], 'system directory'),
    (lambda a: a + ['--mount', 'type=bind,src=/proc/1,dst=/p,readonly'], 'below a system directory'),
    (lambda a: a + ['--mount', 'type=bind,src=/data/a,dst=/,readonly'], 'system directory'),
    (lambda a: a + ['--cap-add', 'SYS_ADMIN'], 'no capability'),
    (lambda a: a + ['--privileged'], 'not allowed'),
    (lambda a: [x if x != 'none' else 'bridge' for x in a], '--network none'),
    (lambda a: [x if x != '1000:1000' else '0:0' for x in a], 'non-root'),
    (lambda a: [x for x in a if x != '--read-only'], '--read-only'),
    (lambda a: a + ['--env', 'API_KEY=x'], '--env'),
    (lambda a: a + ['--tmpfs', '/work:rw'], 'tmpfs target'),
])
def test_oneshot_safety_refusals(change, needle):
    good = db.oneshot_argv(docker='docker', name='wb-ap-c4-x-1', uid='u', image='caesr-base', user='1000:1000',
                           command=['/bin/sh', '-c', 'true'], workdir='/data/out', now=0.0, deadline=10.0,
                           mounts=[db.OneShotMount('/data/stage', '/data/out', writable=True),
                                   db.OneShotMount('/data/rel', '/workspace/rel')])
    assert db.check_oneshot_args(good, name='wb-ap-c4-x-1') == []
    opts_end = good.index('--entrypoint')
    bad = change(good[:opts_end]) + good[opts_end:]
    errs = db.check_oneshot_args(bad, name='wb-ap-c4-x-1')
    assert any(needle in e for e in errs), errs

"""Trusted paired-Pod session and persistent TLS/file proxy.

The agent sees only a public file mailbox. TLS keys and simulator code are
outside its gVisor root. Private simulator assets are uploaded only to its Pod.
"""
import argparse
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import ssl
import stat
import subprocess
import tempfile
import threading
import time
import uuid

from .transport import encode, decode, receive, send, MAX_FRAME


def profile_capability(profile, name):
    from . import wave1_profiles
    return (profile in wave1_profiles.PROFILES
            and bool(getattr(wave1_profiles.task_module(profile),name,False)))


def startup_stack_watchdog(interval=60.):
    """Collect startup Python stacks while holding the GIL, until cancelled.

    The pinned CPython 3.12.7 crashes when faulthandler's native watchdog
    inspects a transient trampoline frame (CPython gh-123967).
    """
    import sys
    import traceback
    stopped=threading.Event()
    owner=threading.get_ident()
    def watch():
        while not stopped.wait(interval):
            frame=sys._current_frames().get(owner)
            if frame is not None:
                print('Startup still pending; Python stack:',file=sys.stderr,flush=True)
                traceback.print_stack(frame,file=sys.stderr)
                del frame
    threading.Thread(target=watch,name='startup-stack-watchdog',daemon=True).start()
    return stopped.set


class TLSClient:
    def __init__(self, config):
        self.config, self.stream = config, None
        self.timing={'requests':0,'roundtrip_s':0.,'service_s':0.,'transport_serialization_wait_s':0.}
        tls = Path(config['tls_dir'])
        self.context = ssl.create_default_context(cafile=str(tls/'ca.crt'))
        self.context.load_cert_chain(tls/'client.crt', tls/'client.key')

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None

    def call(self, request):
        began=time.perf_counter()
        request = {**request, 'session_id':self.config['session_id']}
        # Gateway request IDs make reconnect retries idempotent. Never invent
        # a fresh ID after an ambiguous response loss.
        for attempt in range(3):
            phase='connect'; attempt_started=time.perf_counter()
            try:
                if self.stream is None:
                    raw = socket.create_connection((self.config['host'], self.config.get('port',9443)), timeout=30)
                    raw.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                    phase='tls_handshake'
                    self.stream = self.context.wrap_socket(raw, server_hostname='caesrbench-sim')
                    # Connection establishment and rendered observations have
                    # different latency bounds. A cold EEVEE observation can
                    # exceed 30 s; keep the public SDK's 120 s response bound.
                    # The gateway/runner still enforce the active deadline.
                    self.stream.settimeout(120)
                phase='send'
                send(self.stream, request)
                phase='receive'
                result=receive(self.stream)
                elapsed=time.perf_counter()-began
                service=result.pop('_service_seconds',None)
                self.timing['requests']+=1;self.timing['roundtrip_s']+=elapsed
                if service is not None:
                    self.timing['service_s']+=service
                    self.timing['transport_serialization_wait_s']+=max(0.,elapsed-service)
                return result
            except (OSError, EOFError) as exc:
                # Trusted fixed-path diagnostics; never serialize request arguments or credentials.
                try:
                    with (Path(self.config['tls_dir']).parent/'rpc-attempts.jsonl').open('a') as log:
                        log.write(json.dumps(dict(op=request.get('op'), request_id=request.get('request_id'),
                            attempt=attempt+1, phase=phase, elapsed_s=time.perf_counter()-attempt_started,
                            error_type=type(exc).__name__, error=str(exc)))+'\n')
                except OSError:
                    pass
                self.close()
                if attempt == 2:
                    raise


def _read_file(directory_fd, name, limit):
    fd = os.open(name, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK, dir_fd=directory_fd)
    with os.fdopen(fd,'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError('mailbox file bound/type')
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('mailbox grew beyond bound')
        return data


def _write_file(directory_fd, name, payload):
    if len(payload) > MAX_FRAME:
        raise ValueError('mailbox response bound')
    temporary = '.trusted-' + uuid.uuid4().hex
    fd = os.open(temporary, os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,
                 0o644, dir_fd=directory_fd)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(payload)
        os.replace(temporary,name,src_dir_fd=directory_fd,dst_dir_fd=directory_fd)
    finally:
        try:os.unlink(temporary,dir_fd=directory_fd)
        except FileNotFoundError:pass


def proxy(config):
    bridge=None
    if 'harbor' in config:
        from .harbor_bridge import NativeServiceBridge
        bridge=NativeServiceBridge(config['harbor'],role='agent',clock=time.monotonic)
        if config.get('session_id')!=bridge.config['session_id'] or config.get('seconds')!=bridge.active_seconds:
            raise ValueError('Harbor proxy outer identity/budget mismatch')
    root = Path(config['rpc_dir'])
    root.mkdir(mode=0o777, exist_ok=True)
    if root.is_symlink():
        raise ValueError('linked mailbox')
    root.chmod(0o777)
    descriptor = os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    client = TLSClient(config)
    request_max_bytes = min(1024*1024, max(65536, int(config.get('request_max_bytes',65536))))
    timing_path=Path(config['report']).with_name('rpc-timing-'+uuid.uuid4().hex+'.json')
    rows = []
    try:
        # Control-plane grace does not extend the authoritative gateway/guest
        # clocks; it permits timeout finalization without a false service loss.
        if bridge is not None:
            sample=bridge.prepare()
            ready=Path(config['report']).with_name('harbor-ready.json')
            ready_parent=os.open(ready.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:_write_file(ready_parent,ready.name,json.dumps(sample).encode())
            finally:os.close(ready_parent)
            activation_path=Path(config['report']).with_name('harbor-activate.json')
            wait_end=time.monotonic()+bridge.config['setup_seconds']
            while not activation_path.exists():
                if time.monotonic()>=wait_end:raise TimeoutError('Harbor proxy activation wait expired')
                time.sleep(.01)
            descriptor_parent=os.open(activation_path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:activation=json.loads(_read_file(descriptor_parent,activation_path.name,65536))
            finally:os.close(descriptor_parent)
            if not bridge.identity_matches(activation):raise ValueError('Proxy activation identity mismatch')
            activated=bridge.activate(activation['harbor_activation'])
            activated_parent=os.open(activation_path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:_write_file(activated_parent,'harbor-activated.json',json.dumps(activated).encode())
            finally:os.close(activated_parent)
            deadline=bridge.deadline+60
        else:deadline = time.monotonic() + config['seconds'] + 60
        while time.monotonic() < deadline:
            # A recovering caller may resend while the first response is still
            # present. Never overwrite an unread response with a retry response;
            # the client drains mismatched ids before accepting its own reply.
            if os.path.lexists(root/'response.bin'):
                time.sleep(.001)
                continue
            try:raw = _read_file(descriptor,'request.json',request_max_bytes)
            except FileNotFoundError:
                time.sleep(.001)
                continue
            except (OSError,ValueError):
                # Remove only the directory entry, never follow a candidate
                # symlink/FIFO. Invalid mailbox requests cannot stop service.
                try:os.unlink('request.json',dir_fd=descriptor)
                except FileNotFoundError:pass
                _write_file(descriptor,'response.bin',encode({'request_id':'','response':{'ok':False,'error':{'code':'request_format','message':'Regular bounded request file required'}}}))
                continue
            os.unlink('request.json',dir_fd=descriptor)
            began = time.perf_counter()
            try:request = json.loads(raw)
            except (ValueError,UnicodeError,RecursionError):request=None
            if type(request) is not dict or type(request.get('request_id')) is not str or len(request['request_id']) > 128:
                # A malformed candidate file is a public protocol error, never
                # an instruction to restart or reset the private service.
                response={'ok':False,'error':{'code':'request_format','message':'Bounded request ID required'}}
                request={'request_id':''}
            elif 'session_id' in request or 'harbor_activation' in request or str(request.get('op','')).startswith('__'):
                response={'ok':False,'error':{'code':'forbidden','message':'Private control operation'}}
            else:
                response = client.call(request)
            if config.get('shared_d9'):
                from .d9_feedback import visible
                response=visible(response,config['feedback_config'])
            payload = encode({'request_id':request['request_id'], 'response':response})
            _write_file(descriptor,'response.bin',payload)
            rows.append({'op':request.get('op'),'ms':(time.perf_counter()-began)*1000,'bytes':len(payload)})
            temporary=timing_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(client.timing));temporary.replace(timing_path)
        return rows
    finally:
        client.close()
        os.close(descriptor)
        Path(config['report']).write_text(json.dumps({'requests':rows,'ended':True}))


def server(config):
    bridge=None
    if 'harbor' in config:
        from .harbor_bridge import NativeServiceBridge
        bridge=NativeServiceBridge(config['harbor'],role='simulator',clock=time.monotonic)
        if (config.get('session_id')!=bridge.config['session_id'] or config.get('seconds')!=bridge.active_seconds
                or config.get('profile')!=bridge.config['profile'] or config.get('stage','development')!=bridge.stage):
            raise ValueError('Harbor server outer identity/budget mismatch')
    from .startup_contract import configure_startup
    config = configure_startup(config)
    startup = config.get('startup')
    journal = None
    if startup:
        from .startup_contract import StartupSpec, StartupJournal
        journal = StartupJournal(Path(config['report']).with_name('startup.json'), StartupSpec(**startup))
        journal.finish(renderer=config.get('renderer', 'native'))
        journal.begin('scene')
    profile=config.get('profile')
    from . import wave1_profiles
    if profile in wave1_profiles.PROFILES:
        # Wave-1 (.1–.5) tasks build their scene from the task module, render through the Blender bridge
        # and use the task-generic sub-goal gateway; config['scene'] is unused for them.
        blender_env = None
        if config.get('blender'):
            # The provisioned runtime keeps its external system libraries beside it; the version check and the
            # bridge process both need them. Blender ships its own Python, so the simulator's PYTHONHOME/PYTHONPATH must not leak.
            os.environ['LD_LIBRARY_PATH'] = ':'.join(p for p in (config.get('blender_lib'), os.environ.get('LD_LIBRARY_PATH')) if p)
            blender_env = dict(os.environ)
            blender_env.pop('PYTHONHOME', None)
            blender_env.pop('PYTHONPATH', None)
        world = wave1_profiles.build_world(profile, renderer=config.get('renderer', 'blender'), blender=config.get('blender'), blender_env=blender_env,
            **({'defer_startup': True} if startup and startup['adapter'] in ('d75', 'd7_wrapped') else {}),
            **({'case': startup['representative_case']} if startup and startup['representative_case'] != 'initial' else {}))
        from .timing import instrument_world
        timing=instrument_world(world)
        gateway = wave1_profiles.build_gateway(profile, world, session_id=config['session_id'], stage_seconds=config['seconds'],
                                              stage=config.get('stage', 'development'),feedback_config=config.get('feedback_config'),
                                              **({'context':bridge.native_context} if bridge is not None else {}))
    else:
        raise ValueError('Retired or unknown task profile: '+str(profile))
    if startup:
        journal.report['effective_render_settings'] = dict(
            backend=getattr(world, 'renderer_kind', 'native-mujoco'),
            eevee_samples=getattr(world, 'eevee_samples', None),
            style=str(getattr(world, 'style', None)),
            configuration_identity='session.json input_identity and simulator_service_sources')
        journal.report['content_version'] = (
            getattr(wave1_profiles.task_module(profile), 'CONTENT_VERSION', profile)
            if profile in wave1_profiles.PROFILES else profile)
        # Startup is outside the active budget, including gateway observation reads.
        gateway.budget.clock = lambda: 0.
        gateway.budget.start = 0.
    if bridge is not None:bridge.freeze_gateway(gateway)
    root = Path(config['tls_dir'])
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(root/'server.crt',root/'server.key')
    ctx.load_verify_locations(root/'ca.crt')
    ctx.verify_mode = ssl.CERT_REQUIRED
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    listener.bind(('0.0.0.0',config.get('port',9443)))
    listener.listen(4)
    listener.settimeout(1)
    if profile_capability(profile,'STARTUP_STACK_DIAGNOSTICS'):
        import faulthandler
        faulthandler.enable()
        stop_startup_stack_watchdog=startup_stack_watchdog()
    task_preflight=profile in wave1_profiles.PROFILES and getattr(wave1_profiles.task_module(profile),'RENDER_PREFLIGHT',False)
    if not startup and task_preflight:
        # CUDA availability does not establish that EEVEE can render on the
        # newly allocated device. Warm this exact worker before any model call.
        check_renderer=wave1_profiles.task_module(profile).renderer_preflight
        preflight_path = Path(config['report']).with_name('renderer-preflight.json')
        preflight_temporary = preflight_path.with_suffix('.tmp')
        try:
            preflight_temporary.write_text(json.dumps(check_renderer(world)))
            preflight_temporary.replace(preflight_path)
        except BaseException as exc:
            preflight_temporary.write_text(json.dumps({'status': 'failed', 'error': str(exc), 'before_active_budget': True}))
            preflight_temporary.replace(preflight_path)
            world.close()
            listener.close()
            raise
    if profile_capability(profile,'STARTUP_STACK_DIAGNOSTICS'):
        stop_startup_stack_watchdog()
    initial_observation = None
    if startup:
        from .startup_checks import check_world, fingerprint
        try:
            check_world(world, journal.spec, journal)
            journal.begin('initial_observation')
            before = fingerprint(world)
            initial_observation = gateway.observation()
            if wave1_profiles.shared_d8(profile):
                from .d8_feedback import visible
                initial_observation = visible(initial_observation, config.get('feedback_config'),
                    instruments=[f.name for f in world.spec.instruments])
            elif wave1_profiles.shared_d9(profile):
                from .d9_feedback import visible
                initial_observation = visible(initial_observation, config.get('feedback_config'))

            if fingerprint(world) != before:
                from .startup_contract import StartupError
                raise StartupError('Gateway initial observation changed world state')
            journal.finish(formal_gateway_observation=True)
            journal.report['status'] = 'passed'
            from .startup_contract import write_report
            write_report(journal.path, journal.report)
        except BaseException as exc:
            journal.fail(exc)
            raise
    Path(config['ready']).write_text('ready')
    deadline = time.monotonic()+(bridge.config['setup_seconds'] if bridge is not None else config['seconds']+300)
    activated=False
    transport_verified=False
    def save():
        Path(config['report']).with_name('world-timing.json').write_text(json.dumps(timing))
        if profile in wave1_profiles.PROFILES:
            Path(config['report']).with_name('world-diagnostics.json').write_text(json.dumps(world.result(),allow_nan=False))
        report_path=Path(config['report'])
        report_tmp=report_path.with_suffix('.tmp')
        report_tmp.write_text(json.dumps(gateway.result(),allow_nan=False))
        report_tmp.replace(report_path)
        Path(config['report']).with_name('world-audit.json').write_text(json.dumps({'actions':gateway.actions,'audit':gateway.audit,'history':gateway.history},allow_nan=False))
    try:
        while time.monotonic()<deadline:
            try:raw,_ = listener.accept()
            except TimeoutError:continue
            raw.settimeout(120)
            try:
                with ctx.wrap_socket(raw,server_side=True) as channel:
                    while time.monotonic()<deadline:
                        request = receive(channel)
                        began=time.perf_counter()
                        if bridge is not None and not bridge.identity_matches(request):
                            response={'ok':False,'error':{'code':'contract_mismatch','message':'Explicit Harbor service identity required'}}
                        elif bridge is not None and request.get('op')=='__harbor_prepare':
                            response={'ok':True,'sample':bridge.prepare()}
                        elif bridge is not None and request.get('op')=='__activate' and activated:
                            response={'ok':False,'error':{'code':'already_started','message':'Original clock cannot be renewed'}}
                        elif (request.get('session_id')==config['session_id'] and request.get('op')=='__activate'
                                and startup and not transport_verified):
                            response={'ok':False,'error':{'code':'startup_incomplete','message':'Initial observation transport not verified'}}
                        elif request.get('session_id')==config['session_id'] and request.get('op')=='__activate' and not activated:
                            if startup:
                                journal.report['preactivation_timing'] = dict(timing)
                                journal.report['preactivation_render_log'] = list(getattr(world, 'render_log', []))
                                from .startup_contract import write_report
                                write_report(journal.path, journal.report)
                                for key, value in timing.items():
                                    if value is not None:timing[key] = 0
                                if hasattr(world, 'render_log'):world.render_log.clear()
                                if bridge is None:gateway.budget.clock=time.monotonic
                            if bridge is not None:
                                try:
                                    response=bridge.activate(request.get('harbor_activation'),gateway=gateway)
                                except (ValueError,TypeError,KeyError):
                                    response={'ok':False,'error':{'code':'activation_invalid','message':'Original activation identity/deadline refused'}}
                                if response.get('ok'):
                                    activated=True;deadline=bridge.deadline+60
                            else:
                                gateway.budget.start=time.monotonic()
                                activated=True
                                deadline=time.monotonic()+config['seconds']+60
                                response={'ok':True}
                        elif request.get('session_id')==config['session_id'] and request.get('op')=='__terminate':
                            response={'ok':True,'terminal':gateway.terminate(request.get('reason','agent_fault'))}
                            save()
                        elif (not activated and startup and request.get('session_id') == config['session_id']
                              and request.get('op') == 'observe'
                              and request.get('request_id') == config.get('startup_probe_id')):
                            transport_verified = True
                            response = {'ok': True, 'observation': initial_observation}
                        elif not activated:
                            response={'ok':False,'error':{'code':'not_started','message':'Session not active'}}
                        else:
                            try:response = gateway.handle(request)
                            except (RuntimeError,FloatingPointError) as exc:
                                response={'ok':False,'error':{'code':'simulator_failure','message':str(exc)}}
                        elapsed=time.perf_counter()-began
                        timing['gateway_s']+=elapsed;timing['requests']+=1
                        checkpoint_terminal = wave1_profiles.automatic_online_end(profile) and response.get('terminal') is not None
                        if checkpoint_terminal:save()  # Commit status before the public receipt can complete.
                        send(channel,{**response,'_service_seconds':elapsed})
                        if response.get('terminal') is not None and not checkpoint_terminal:save()
            except (OSError,EOFError,ValueError):
                raw.close()
    finally:
        listener.close()
        save()
        if hasattr(world,'close'):world.close()


def _certificates(path):
    path.mkdir(mode=0o700)
    def run(args):
        subprocess.run(['openssl',*args],cwd=path,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    run(['req','-x509','-newkey','rsa:2048','-nodes','-keyout','ca.key','-out','ca.crt','-days','1','-subj','/CN=c3-session-ca'])
    for role in ('server','client'):
        run(['req','-newkey','rsa:2048','-nodes','-keyout',role+'.key','-out',role+'.csr','-subj','/CN=caesrbench-sim' if role=='server' else '/CN=c3-client'])
        (path/(role+'.ext')).write_text('subjectAltName=DNS:caesrbench-sim\nextendedKeyUsage='+('serverAuth' if role=='server' else 'clientAuth')+'\n')
        run(['x509','-req','-in',role+'.csr','-CA','ca.crt','-CAkey','ca.key','-CAcreateserial','-out',role+'.crt','-days','1','-extfile',role+'.ext'])
    for p in path.iterdir():p.chmod(0o600)


START = r'''
import json,os,pathlib,subprocess,sys
c=json.loads(sys.argv[1]);root=pathlib.Path('/workspace/session/c3-private')
(root/'tmp').mkdir(exist_ok=True)
env=dict(os.environ,TMPDIR=str(root/'tmp'),PYTHONHOME='/runtime/opt/python',PYTHONPATH=str(root/'src')+':'+str(root/'site-packages'),LD_LIBRARY_PATH='/runtime/opt/lib:/usr/lib/x86_64-linux-gnu',MUJOCO_GL='egl',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
log=open(root/(c['label']+'.log'),'ab',buffering=0)
p=subprocess.Popen(['/runtime/opt/python/bin/python','-m',c['module'],*c['args']],env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
print(json.dumps({'pid':p.pid}))
'''


def agent_service_files(profile):
    """Minimal trusted agent-side sources; never task physics or private cases."""
    from . import wave1_profiles
    names=['__init__.py','transport.py','session.py']
    from .startup_contract import PROFILE_TASKS, startup_required
    task_id = PROFILE_TASKS.get(profile) or wave1_profiles.PROFILES.get(profile, {}).get('task_id')
    if startup_required(task_id) or profile == 'c3-drawer-pilot-v1':
        names.extend(['startup_checks.py','startup_contract.py'])
    if profile in wave1_profiles.PROFILES and wave1_profiles.mode(profile)=='policy':
        names.extend(['wave1_policy_outer.py','d9_feedback.py','scoring_disclosure.py'])
    return tuple(names)


def wave1_simulator_sources(common, profile):
    """Add the wave-1 private simulator sources beside a staged copy of c3_common (`common` is the staged
    .../caesrbench/tasks/c3_common directory). The world of a wave-1 task is built from its task module
    (scene, task, interface, Blender style, family, submission and policy-evaluation authorities); the
    maintainer-only solvers, witnesses, mechanism checks and tests never leave the controller. The same tree
    serves the paired development session, the fresh D8 replay Pod and the D9 evaluation Pods."""
    from . import wave1_profiles
    common=Path(common)
    source=Path(__file__).resolve().parents[3]
    module_dir=Path(wave1_profiles.task_module(profile).__file__).resolve().parent
    dest=common.parent/module_dir.name;dest.mkdir(exist_ok=True)
    allowed=getattr(wave1_profiles.task_module(profile),'SIMULATOR_SOURCE_FILES',None)
    for path in sorted(module_dir.glob('*.py')):
        if allowed is not None and path.name not in allowed:continue
        if path.name.startswith('test_') or path.stem in ('witness','sensor_solver','sensor_policy','mechanism_checks'):continue
        (dest/path.name).write_bytes(path.read_bytes())
    asset_files=getattr(wave1_profiles.task_module(profile),'SIMULATOR_ASSET_FILES',{})
    if asset_files:
        (dest/'assets').mkdir(exist_ok=True)
        for name,source_path in asset_files.items():
            if Path(name).is_absolute() or '..' in Path(name).parts or not Path(source_path).is_file():
                raise ValueError('Invalid or missing simulator asset: '+str(name))
            (dest/'assets'/name).parent.mkdir(parents=True,exist_ok=True)
            (dest/'assets'/name).write_bytes(Path(source_path).read_bytes())
    runtime_pkg=common.parent.parent/'runtime';runtime_pkg.mkdir(exist_ok=True)
    (runtime_pkg/'__init__.py').write_text('')
    (runtime_pkg/'probes').mkdir(exist_ok=True);(runtime_pkg/'probes'/'__init__.py').write_text('')
    for name in ('blender_version.py', 'artifact_transport.py', 'c2_c3_instructions.py'):
        (runtime_pkg/name).write_bytes((source/'caesrbench/runtime'/name).read_bytes())
    (runtime_pkg/'probes'/'blender_runtime.py').write_bytes((source/'caesrbench/runtime/probes/blender_runtime.py').read_bytes())
    d1=common.parent/'d1_common';d1.mkdir(exist_ok=True);(d1/'__init__.py').write_text('')
    (d1/'oracle_scene.py').write_bytes((source/'caesrbench/tasks/d1_common/oracle_scene.py').read_bytes())
    return dest


def wave1_simulator_tree(temp, profile):
    """Build the complete private source tree for a wave-1 simulator Pod under temp/src (c3_common, the task
    module and the runtime probes) and return (temp/src, sha256 inventory)."""
    src=Path(temp)/'src'
    common=src/'caesrbench/tasks/c3_common'
    common.mkdir(parents=True)
    for parent in (common.parent,common.parent.parent,common.parent.parent.parent):
        (parent/'__init__.py').write_text('')
    for path in Path(__file__).parent.glob('*.py'):
        (common/path.name).write_bytes(path.read_bytes())
    wave1_simulator_sources(common,profile)
    inventory={str(p.relative_to(src)):hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sorted(src.rglob('*')) if p.is_file() and '__pycache__' not in p.parts}
    return src,inventory


async def provision_blender(sandbox):
    """Install the pinned Blender 4.5.3 runtime in a trusted simulator Pod (C3 Section 3.6). The archive is
    uploaded from the maintainer cache when present (hash rechecked), otherwise downloaded in the Pod.
    Returns (server config fields, provisioning record)."""
    from caesrbench.runtime.probes import blender_runtime
    repo=Path(__file__).resolve().parents[4]        # the checkout root (src/caesrbench/tasks/c3_common/session.py)
    base='/workspace/session/c3-private/blender';root=base+'/root'
    began=time.monotonic()
    await sandbox.trusted_exec(['/usr/bin/python3','-c',"import pathlib,sys;pathlib.Path(sys.argv[1]).mkdir(parents=True,exist_ok=True);print('ok')",base])
    await sandbox.put_file(Path(blender_runtime.__file__),base+'/blender_runtime.py',max_bytes=1024**2)
    archive=Path(os.environ.get('CAESRBENCH_BLENDER_ARCHIVE') or repo/'.cache/c05v-blender/blender.tar.xz')
    archive_remote=None
    if archive.is_file():
        h=hashlib.sha256()
        with archive.open('rb') as stream:
            while block:=stream.read(8*1024**2):h.update(block)
        if h.hexdigest()!=blender_runtime.ARCHIVE_SHA256:raise ValueError('Pinned Blender archive mismatch')
        archive_remote=base+'/blender.tar.xz'
        await sandbox.put_file(archive,archive_remote,max_bytes=500*1024**2)
    install=('import sys,json,pathlib;sys.path.insert(0,'+repr(base)+');import blender_runtime;'
             'r=blender_runtime.install('+repr(base)+','+repr(root)+',archive_path='+repr(archive_remote)+');'
             +('pathlib.Path('+repr(archive_remote)+').unlink();' if archive_remote else '')+'print(json.dumps(r))')
    receipt=json.loads(await sandbox.trusted_exec(['/usr/bin/python3','-c',install],timeout=1500,output_limit=8*1024**2))
    record={'version':blender_runtime.VERSION,'archive_sha256':blender_runtime.ARCHIVE_SHA256,
            'archive_source':'maintainer cache' if archive_remote else 'download in Pod','receipt':receipt,
            'provisioning_s':round(time.monotonic()-began,1)}
    return {'blender':root+'/opt/blender/blender','blender_lib':root+'/usr/lib/x86_64-linux-gnu'},record


class PairedSession:
    def __init__(self,directory,*,task_id,runtime,public,private,agent_node='auto',simulator_node='auto',seconds=6000,queue_seconds=86400,stage='development',simulator_candidates=None,strict_simulator_node=False):
        if stage not in ('development','evaluation'):raise ValueError('Unknown stage')
        self.stage=stage
        from .cluster import C3ClusterSandbox
        if agent_node == simulator_node and agent_node != 'auto':
            raise ValueError('C3 requires different worker nodes')
        self.directory=Path(directory)
        self.directory.mkdir(parents=True,exist_ok=False)
        self.task_id,self.runtime,self.public,self.private=task_id,Path(runtime),Path(public),Path(private)
        self.seconds=seconds
        self.profile=json.loads((self.public/'task.json').read_text()).get('profile')
        from . import wave1_profiles
        self.wave1=self.profile in wave1_profiles.PROFILES
        if self.wave1 and wave1_profiles.PROFILES[self.profile]['task_id']!=task_id:raise ValueError('Wrong task/profile')
        if not self.wave1 and self.profile not in ('c3-drawer-pilot-v1','d7-drawer-online-v2','d8-drawer-offline-v2','d9-drawer-policy-v2','d9-drawer-policy-v3','d9-drawer-policy-v4','d9-drawer-policy-v5'):raise ValueError('Unknown task profile')
        if self.profile=='d7-drawer-online-v2' and task_id!='D7.0':raise ValueError('Wrong task/profile')
        if self.profile=='d8-drawer-offline-v2' and task_id!='D8.0':raise ValueError('Wrong task/profile')
        if self.profile in ('d9-drawer-policy-v2','d9-drawer-policy-v3','d9-drawer-policy-v4','d9-drawer-policy-v5') and task_id!='D9.0':raise ValueError('Wrong task/profile')
        self.session_id=uuid.uuid4().hex
        self.agent=C3ClusterSandbox(self.directory/'agent',role='development',node=agent_node,phase_seconds=seconds,queue_seconds=queue_seconds)
        self.simulator=C3ClusterSandbox(self.directory/'simulator',role='simulator',node=simulator_node,phase_seconds=seconds,queue_seconds=queue_seconds)
        self.startup_diagnostic_directory=self.directory
        self._startup_nodes=(agent_node,simulator_node)
        self._startup_queue_seconds=queue_seconds
        self.failed_startup_gpus=set()
        self.render_startup_attempts=getattr(wave1_profiles.task_module(self.profile),'RENDER_STARTUP_ATTEMPTS',1) if self.wave1 else 1
        from .startup_contract import startup_spec, startup_required
        self.startup_spec = startup_spec(self.profile, task_id) if startup_required(task_id) else None
        self.startup_id = uuid.uuid4().hex
        self.failed_startup_nodes, self.failed_startup_systems = set(), set()
        self.simulator_candidates = None if simulator_candidates is None else tuple(simulator_candidates)
        if self.simulator_candidates is not None and simulator_node != 'auto' and simulator_node not in self.simulator_candidates:
            raise ValueError('Preferred simulator node must belong to the allowed candidates')
        self.strict_simulator_node = strict_simulator_node
        self.activation_attempted = False
        if self.startup_spec:
            self.render_startup_attempts = 1 if strict_simulator_node else self.startup_spec.max_attempts
            self.agent.startup_seconds = self.simulator.startup_seconds = self.startup_spec.attempt_seconds
            self.simulator.prefer_node = not strict_simulator_node
            self.simulator.candidate_nodes = self.simulator_candidates or ()
            self.simulator.excluded_nodes = () if agent_node == 'auto' else (agent_node,)
        if agent_node == 'auto' and simulator_node not in (None, 'auto'):
            self.agent.excluded_nodes = (simulator_node,)
        self.processes=[]
        self.report={'status':'provisioning','task_id':task_id,'model_calls':0}
        self.feedback_config=None
        if self.wave1 and (wave1_profiles.shared_d9(self.profile) or wave1_profiles.shared_d8(self.profile) or wave1_profiles.online_checkpoints(self.profile)):
            if wave1_profiles.online_checkpoints(self.profile):FeedbackConfig=wave1_profiles.task_module(self.profile).FeedbackConfig
            else:
                from .d9_feedback import FeedbackConfig
            self.feedback_config=FeedbackConfig.parse(json.loads((self.public/'feedback.json').read_text())).to_dict()
            self.report['feedback_config']=self.feedback_config

    def _replace_startup_allocation(self,attempt):
        from .cluster import C3ClusterSandbox
        root=self.directory/('startup-attempt-%02d'%attempt)
        root.mkdir(parents=True,exist_ok=True)
        self.startup_diagnostic_directory=root
        agent_node,simulator_node=self._startup_nodes
        self.agent=C3ClusterSandbox(root/'agent',role='development',node=agent_node,phase_seconds=self.seconds,queue_seconds=self._startup_queue_seconds)
        retry_options = {}
        if getattr(self, 'startup_spec', None):
            retry_options = dict(candidate_nodes=getattr(self, '_startup_candidate_nodes', ()),
                                 excluded_nodes=tuple(self.failed_startup_nodes | ({agent_node} if agent_node != 'auto' else set())))
        self.simulator=C3ClusterSandbox(root/'simulator',role='simulator',node=simulator_node,phase_seconds=self.seconds,queue_seconds=self._startup_queue_seconds, **retry_options)
        if agent_node == 'auto' and simulator_node not in (None, 'auto'):
            self.agent.excluded_nodes = (simulator_node,)
        if getattr(self, 'startup_spec', None):
            self.agent.startup_seconds = self.simulator.startup_seconds = self.startup_spec.attempt_seconds
        self.session_id=uuid.uuid4().hex
        self.processes=[]
        self.report={'status':'provisioning','task_id':self.task_id,'model_calls':0}
        if self.feedback_config is not None:self.report['feedback_config']=self.feedback_config

    async def prepare(self,*,start_proxy=True):
        if self.startup_spec:
            from .startup_recovery import prepare_startup
            return await prepare_startup(self, start_proxy=start_proxy)
        if self.render_startup_attempts==1:
            return await self._prepare_once(start_proxy=start_proxy)
        from .startup_recovery import prepare_with_retries
        return await prepare_with_retries(self,attempts=self.render_startup_attempts,start_proxy=start_proxy)

    async def _prepare_allocations(self):
        """Resolve an automatic agent host before scheduling the simulator.

        Runtime transfers still overlap. The actual assigned host, rather than
        a guessed preferred node, enforces the different-worker boundary.
        """
        if self._startup_nodes[0] != 'auto':
            return await asyncio.gather(self.agent.prepare_cluster(self.runtime,self.public),
                self.simulator.prepare_cluster(self.runtime,self.public),return_exceptions=True)
        allocated = asyncio.Event()
        identity = None
        def ready(value):
            nonlocal identity
            identity = value
            self.simulator.excluded_nodes = tuple(sorted(set(self.simulator.excluded_nodes) | {value['node']}))
            allocated.set()
        self.agent.allocation_callback = ready
        async def agent():
            try:
                return await self.agent.prepare_cluster(self.runtime,self.public)
            finally:
                allocated.set()
        async def simulator():
            await allocated.wait()
            if identity is None:
                raise RuntimeError('Agent allocation failed before simulator placement')
            return await self.simulator.prepare_cluster(self.runtime,self.public)
        return await asyncio.gather(agent(),simulator(),return_exceptions=True)

    async def _prepare_once(self,*,start_proxy=True):
        from .cluster import verify_pair
        from . import wave1_profiles
        def hashes(root):
            return {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in sorted(Path(root).rglob('*')) if p.is_file() and '__pycache__' not in p.parts}
        self.report['input_identity']={'public':await asyncio.to_thread(hashes,self.public),'private':await asyncio.to_thread(hashes,self.private),
            'runtime_manifest_sha256':hashlib.sha256((self.runtime/'runtime_manifest.json').read_bytes()).hexdigest()}
        try:
            # Separate allocations can provision concurrently; immutable source
            # transfers and each role's own supervisor remain isolated.
            values=await self._prepare_allocations()
            for role, value in zip(('agent', 'simulator'), values):
                if isinstance(value,BaseException):
                    self.report['provisioning_failure_role'] = role
                    raise value
            self.report['allocations']=verify_pair(values[0]['allocation'],values[1]['allocation'])
            if self.startup_spec:
                identity = self.report['allocations']['simulator']
                if identity['node'] in self.failed_startup_nodes or identity['system_uuid'] in self.failed_startup_systems:
                    from .startup_contract import StartupError
                    raise StartupError('Allocation used an excluded physical node', category='scheduling')
                self.report.update(startup_id=self.startup_id, startup_config=self.startup_spec.to_dict())

            if self.render_startup_attempts>1:
                from .startup_recovery import reject_failed_gpu
                reject_failed_gpu(self)
            with tempfile.TemporaryDirectory(prefix='c3-session-') as temporary:
                temp=Path(temporary)
                certs=temp/'tls'
                _certificates(certs)
                for sandbox,role in ((self.agent,'client'),(self.simulator,'server')):
                    dest=temp/role
                    dest.mkdir()
                    names=['ca.crt',role+'.crt',role+'.key']
                    # Trusted simulator-local terminal control survives an
                    # agent resource violation which deletes its entire Pod.
                    if role=='server':names.extend(['client.crt','client.key'])
                    for name in names:
                        (dest/name).write_bytes((certs/name).read_bytes())
                    await sandbox.put_directory(dest,'/workspace/session/c3-private/tls',max_bytes=65536)
                    await sandbox.trusted_exec(['/usr/bin/python3','-c',"import pathlib;p=pathlib.Path('/workspace/session/c3-private/tls');p.chmod(0o700);[f.chmod(0o600) for f in p.iterdir()];print('restricted')"])
                # All private modules only enter the simulator outer namespace.
                common=temp/'src/caesrbench/tasks/c3_common'
                common.mkdir(parents=True)
                for parent in (common.parent,common.parent.parent,common.parent.parent.parent):
                    (parent/'__init__.py').write_text('')
                agent_bundle=agent_service_files(self.profile)
                for name in agent_bundle:
                    (common/name).write_bytes((Path(__file__).parent/name).read_bytes())
                self.report['agent_service_sources']=await asyncio.to_thread(hashes,temp/'src')
                await self.agent.put_directory(temp/'src','/workspace/session/c3-private/src',max_bytes=4*1024**2)
                for path in Path(__file__).parent.glob('*.py'):
                    (common/path.name).write_bytes(path.read_bytes())
                if self.wave1:
                    # Wave-1 worlds are built from their task module (scene, task, interface, Blender style, family).
                    wave1_simulator_sources(common,self.profile)
                self.report['simulator_service_sources']=await asyncio.to_thread(hashes,temp/'src')
                source_limit = (getattr(wave1_profiles.task_module(self.profile), 'SIMULATOR_SOURCE_MAX_BYTES', 8*1024**2)
                                if self.wave1 else 8*1024**2)
                self.report['simulator_source_byte_limit'] = source_limit
                await self.simulator.put_directory(temp/'src','/workspace/session/c3-private/src',max_bytes=source_limit)
                # MuJoCo is trusted simulator-only; public agent runtime retains
                # the pinned general Python/numerical toolchain.
                from . import runtime as simulator_runtime
                packages=(simulator_runtime.wave1_packages(self.profile) if self.wave1
                          else simulator_runtime.simulator_packages())
                self.report['simulator_dependency_sources']={}
                for name,package in packages:
                    self.report['simulator_dependency_sources'][name]=await asyncio.to_thread(hashes,package)
                    await self.simulator.put_directory(package,'/workspace/session/c3-private/site-packages/'+name,max_bytes=256*1024**2,exclude_python_cache=True)
            await self.simulator.put_directory(self.private,'/workspace/session/c3-private/world',max_bytes=512*1024**2)
            base='/workspace/session/c3-private'
            config=dict(scene=base+'/world/scene.xml',profile=self.profile if self.profile!='c3-drawer-pilot-v1' else None,task_id=self.task_id,session_id=self.session_id,seconds=self.seconds,stage=self.stage,
                        tls_dir=base+'/tls',ready=base+'/ready',report=base+'/world-result.json')
            if self.feedback_config is not None:config['feedback_config']=self.feedback_config
            if self.startup_spec:
                config['startup'] = self.startup_spec.to_dict()
                config['startup_probe_id'] = uuid.uuid4().hex

            if self.wave1:
                config.update(renderer='blender',**await self._provision_blender())
            await self._config(self.simulator,config,base+'/server.json')
            await self._config(self.simulator,dict(host='127.0.0.1',port=9443,tls_dir=base+'/tls',session_id=self.session_id),base+'/proxy.json')
            await self.start_trusted(self.simulator,'caesrbench.tasks.c3_common.session',['server','--config',base+'/server.json'],'server')
            if self.startup_spec:
                from .startup_controller import await_ready
                await await_ready(self)
            else:
                # Startup-only RPC, never on the control-step path.
                task_preflight=self.wave1 and getattr(wave1_profiles.task_module(self.profile),'RENDER_PREFLIGHT',False)
                render_preflight = self.profile == 'd83-deadstick-offline-dev-v4' or task_preflight
                startup_seconds = getattr(wave1_profiles.task_module(self.profile),'RENDER_PREFLIGHT_SECONDS',180) if task_preflight else (180 if render_preflight else 60)
                check="import json,pathlib,time; p=pathlib.Path('/workspace/session/c3-private/ready'); f=p.with_name('renderer-preflight.json'); end=time.monotonic()+"+str(startup_seconds)+"\nwhile not p.exists() and time.monotonic()<end:\n if f.exists():\n  r=json.loads(f.read_text())\n  if r['status']!='passed':raise RuntimeError('Renderer preflight failed: '+r.get('error','unknown'))\n time.sleep(.1)\nassert p.exists(),'world service failed to start'\nprint(f.read_text() if f.exists() else '{}')"
                try:
                    readiness = await self.simulator.trusted_exec(['/usr/bin/python3','-c',check],timeout=startup_seconds+5)
                except Exception as exc:
                    if render_preflight and self.render_startup_attempts>1:
                        from .startup_recovery import RendererStartupError
                        self.report['renderer_startup_error']=dict(type=type(exc).__name__,message=str(exc))
                        raise RendererStartupError('Renderer readiness failed before activation') from exc
                    raise
                if render_preflight:self.report['renderer_preflight']=json.loads(readiness)
            self.proxy_config=dict(host=self.report['allocations']['simulator']['pod_ip'],port=9443,tls_dir=base+'/tls',
                session_id=self.session_id,rpc_dir='/workspace/session/work/c3_rpc',seconds=self.seconds,report=base+'/proxy-result.json')
            if self.feedback_config is not None:
                self.proxy_config.update(shared_d9=wave1_profiles.shared_d9(self.profile),feedback_config=self.feedback_config)
            if self.wave1:
                public_spec=json.loads((self.public/'interface.json').read_text())
                self.proxy_config['request_max_bytes']=min(1024*1024,max(65536,int(public_spec.get('batch_max_actions',20))*2048))
            if self.startup_spec:
                self.proxy_config.update(startup_probe_id=config['startup_probe_id'],
                    startup_cameras=self.report['startup_checks']['cameras'],
                    startup_rendered=self.report['startup_checks']['rendered'])
            await self._config(self.agent,self.proxy_config,base+'/proxy.json')
            if start_proxy:await self.start_proxy()
            if self.startup_spec:
                from .startup_controller import check_transport
                await check_transport(self, start_proxy=start_proxy)
                # The fresh idle proxy has no TLS channel until its first request.
                # Start it before activation so setup does not consume active time.
                if start_proxy:await self.start_proxy()

            if self.report['input_identity']['public']!=await asyncio.to_thread(hashes,self.public) or self.report['input_identity']['private']!=await asyncio.to_thread(hashes,self.private):
                raise RuntimeError('C3 input package changed during provisioning')
            if self.task_id == 'D7.3':await self.agent.prepare_process_session()
            self.deadline_monotonic=time.monotonic()+self.seconds
            if self.task_id == 'D7.3':self.agent.enable_process_session(self.deadline_monotonic)
            self.activation_attempted = True
            if self.startup_spec:
                self.report.update(startup_stage='ready_to_activate', activation={'status':'requested'})
                self._record()
            activated = await self._control('__activate')
            if self.startup_spec and not activated.get('ok'):
                from .startup_contract import StartupError
                raise StartupError('Activation was not acknowledged', category='activation_uncertain')
            if self.startup_spec:
                self.report.update(startup_stage='active', activation={'status':'acknowledged'})
            self.report['active_budget_seconds']=self.seconds
            self.report['status']='prepared'
            self._record()
            return self.report
        except BaseException as startup_failure:
            classified_failure = startup_failure
            if self.startup_spec:
                from .startup_recovery import classify_setup_gpu_failure
                try:
                    classified_failure = await asyncio.wait_for(classify_setup_gpu_failure(self, startup_failure), timeout=10)
                except Exception as diagnostic_error:
                    self.report['allocation_diagnostic_error'] = type(diagnostic_error).__name__
            failures={}
            for sandbox in (self.agent,self.simulator):
                if not sandbox.closed and sandbox.uid:
                    try:
                        code="import json,pathlib;r=pathlib.Path('/workspace/session/c3-private');print(json.dumps({p.name:p.read_text(errors='replace')[-12000:] for p in r.glob('*.log')}))"
                        failures[sandbox.c3_role]=json.loads(await sandbox.trusted_exec(['/usr/bin/python3','-c',code],timeout=10))
                    except Exception as exc:failures[sandbox.c3_role]={'diagnostic_error':type(exc).__name__}
            self.report['failure_logs']=failures
            if self.startup_spec:
                await asyncio.wait_for(self.close(), timeout=90)
            else:
                await self.close()
            if classified_failure is not startup_failure:
                raise classified_failure from startup_failure
            raise

    async def _provision_blender(self):
        config,record=await provision_blender(self.simulator)
        self.report['blender_runtime']=record
        return config

    async def _config(self,sandbox,value,remote):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'config.json'
            path.write_text(json.dumps(value))
            temporary=remote+'.'+uuid.uuid4().hex+'.tmp'
            await sandbox.put_file(path,temporary,max_bytes=65536)
            replace="import os,pathlib,sys;p=pathlib.Path(sys.argv[2]);assert not any(a.is_symlink() for a in p.parents);os.replace(sys.argv[1],sys.argv[2]);p.chmod(0o600);print('configured')"
            await sandbox.trusted_exec(['/usr/bin/python3','-c',replace,temporary,remote])

    async def start_trusted(self,sandbox,module,args,label):
        value=json.loads(await sandbox.trusted_exec(['/usr/bin/python3','-c',START,json.dumps(dict(module=module,args=args,label=label))]))
        self.processes.append((sandbox,value['pid']))
        return value

    async def start_proxy(self,module='caesrbench.tasks.c3_common.session',extra_args=()):
        args=['proxy','--config','/workspace/session/c3-private/proxy.json'] if module.endswith('.session') else ['--config','/workspace/session/c3-private/proxy.json']
        process=await self.start_trusted(self.agent,module,[*args,*extra_args],'proxy')
        if module.endswith('.session'):self.agent.c3_required_service_pid=process['pid']
        return process

    async def stop_proxy(self):
        self.agent.c3_required_service_pid=None
        for sandbox,pid in list(self.processes):
            if sandbox is self.agent:
                stop="import os,signal,sys\ntry:os.killpg(int(sys.argv[1]),signal.SIGTERM)\nexcept ProcessLookupError:pass\nprint('stopped')"
                if not sandbox.closed:
                    await sandbox.trusted_exec(['/usr/bin/python3','-c',stop,str(pid)])
                self.processes.remove((sandbox,pid))

    async def execute(self,argv,seconds=None):
        remaining=max(0.,self.deadline_monotonic-time.monotonic())
        if remaining<=0:raise TimeoutError('C3 active stage deadline reached')
        return await self.agent.execute(argv,min(seconds or self.seconds,remaining))

    async def _control(self,op,**fields):
        request=dict(op=op,request_id=uuid.uuid4().hex,**fields)
        code="import base64,json,sys;from caesrbench.tasks.c3_common.session import TLSClient;from caesrbench.tasks.c3_common.transport import encode;c=TLSClient(json.load(open('/workspace/session/c3-private/proxy.json')));print(base64.b64encode(encode(c.call(json.loads(sys.argv[1])))).decode());c.close()"
        command=['/runtime/opt/python/bin/python','-c',code,json.dumps(request)]
        wrapper="import os,subprocess,sys;env=dict(os.environ,PYTHONHOME='/runtime/opt/python',PYTHONPATH='/workspace/session/c3-private/src',LD_LIBRARY_PATH='/runtime/opt/lib');r=subprocess.run(sys.argv[1:],env=env,capture_output=True);sys.stdout.buffer.write(r.stdout);sys.stderr.buffer.write(r.stderr);raise SystemExit(r.returncode)"
        sandbox=self.simulator if self.agent.closed else self.agent
        raw=await sandbox.trusted_exec(['/usr/bin/python3','-c',wrapper,*command],timeout=60,output_limit=32*1024**2)
        return decode(base64.b64decode(raw,validate=False))

    async def finalize(self,reason='finish'):
        # Quiesce all guest jobs before terminal scoring and private collection.
        await self.agent.stop_process_session()
        # Close the persistent public channel before trusted terminal control.
        await self.stop_proxy()
        return await self._control('__terminate',reason=reason)

    async def online_status(self):
        """Trusted status-file read; never opens a competing simulator channel."""
        code="import json,pathlib;p=pathlib.Path('/workspace/session/c3-private/world-result.json');r=json.loads(p.read_text()) if p.exists() else {};print(json.dumps({'ended':bool(r.get('termination_reason')),'valid':r.get('valid',True),'reason':r.get('termination_reason')}))"
        return json.loads(await self.simulator.trusted_exec(['/usr/bin/python3','-c',code],timeout=15))

    async def collect(self):
        with tempfile.TemporaryDirectory(prefix='.collect-',dir=self.directory) as tmp:
            temp=Path(tmp)
            await self.simulator.get_file('/workspace/session/c3-private/world-result.json',temp/'world-result.json',max_bytes=1024**2)
            # Long online episodes record every control tick and can exceed 64 MiB.
            # This is trusted simulator evidence, not the public submission budget.
            audit_mib = 1024 if self.profile in ('d7-drawer-online-v2', 'd71-mixer-quick-service-dev-v1', 'd74-fetch-recovery-online-dev-v1', 'd74-fetch-recovery-online-dev-v2') else 64
            await self.simulator.get_file('/workspace/session/c3-private/world-audit.json',temp/'world-audit.json',max_bytes=audit_mib*1024**2)
            if self.profile in ('d7-drawer-online-v2','d8-drawer-offline-v2','d9-drawer-policy-v2','d9-drawer-policy-v3','d9-drawer-policy-v4','d9-drawer-policy-v5') or self.wave1:
                await self.simulator.get_file('/workspace/session/c3-private/world-diagnostics.json',temp/'world-diagnostics.json',max_bytes=4*1024**2)
                (temp/'world-diagnostics.json').replace(self.directory/'world-diagnostics.json')
            await self.simulator.get_file('/workspace/session/c3-private/world-timing.json',temp/'world-timing.json',max_bytes=65536)
            (temp/'world-timing.json').replace(self.directory/'world-timing.json')
            (temp/'world-result.json').replace(self.directory/'world-result.json')
            (temp/'world-audit.json').replace(self.directory/'world-audit.json')
        self.report['simulator_timing']=json.loads((self.directory/'world-timing.json').read_text())
        if getattr(self,'agent',None) is not None and not self.agent.closed:
            code="import json,pathlib;rows=[json.loads(p.read_text()) for p in pathlib.Path('/workspace/session/c3-private').glob('rpc-timing-*.json')];print(json.dumps({'segments':len(rows),'totals':{k:sum(r.get(k,0) for r in rows) for k in ('requests','roundtrip_s','service_s','transport_serialization_wait_s')}}))"
            timing=json.loads(await self.agent.trusted_exec(['/usr/bin/python3','-c',code],timeout=15))
            self.report['rpc_timing']=timing
            (self.directory/'rpc-timing.json').write_text(json.dumps(timing,indent=2)+'\n')
        self.report['result']=json.loads((self.directory/'world-result.json').read_text())
        history=self.directory/'result-history'
        history.mkdir(exist_ok=True)
        (history/(uuid.uuid4().hex+'.json')).write_text(json.dumps(self.report['result'],indent=2)+'\n')
        self._record()
        return self.report['result']

    def _record(self):
        (self.directory/'session.json').write_text(json.dumps(self.report,indent=2)+'\n')

    async def capture_service_diagnostics(self):
        code = """import json,pathlib
root=pathlib.Path('/workspace/session/c3-private');out={}
for name in ['server.log','proxy.log','proxy-result.json','rpc-attempts.jsonl','renderer-preflight.json','startup.json','world-timing.json']:
 p=root/name
 if p.is_file():out[name]=p.read_text(errors='replace')[-64000:]
for base in [pathlib.Path('/dev/shm'),root/'tmp']:
 for p in sorted([*base.glob('wb_blender_*/blender.log'),*base.glob('d72_rgb_*/blender.log')],key=lambda p:p.stat().st_mtime)[-12:]:
  out[str(p)]=p.read_text(errors='replace')[-24000:]
print(json.dumps(out))"""
        for sandbox in (self.agent,self.simulator):
            if sandbox.closed or not sandbox.uid:continue
            try:
                raw=await sandbox.trusted_exec(['/usr/bin/python3','-c',code],timeout=15,output_limit=512*1024)
                evidence=json.loads(raw)
            except Exception as exc:evidence={'diagnostic_error':str(exc)}
            destination=getattr(self,'startup_diagnostic_directory',self.directory)
            self.report['diagnostic_directory']=str(destination)
            (destination/(sandbox.c3_role+'-service-diagnostics.json')).write_text(json.dumps(evidence,indent=2))

    async def close(self):
        if getattr(self, 'startup_spec', None) or profile_capability(self.profile,'CAPTURE_SERVICE_DIAGNOSTICS'):
            try:
                await self.capture_service_diagnostics()
            except Exception as exc:
                self.report['diagnostic_capture_error']=dict(type=type(exc).__name__,message=str(exc))
        try:await self.agent.stop_process_session()
        except BaseException:pass  # Pod deletion below remains the authoritative cleanup.
        results=await asyncio.gather(self.agent.close(),self.simulator.close(),return_exceptions=True)
        self.report['cleanup_confirmed']=all(value is True for value in results)
        self._record()
        return self.report['cleanup_confirmed']

    async def __aenter__(self):
        await self.prepare()
        return self

    async def __aexit__(self,*args):
        await self.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=('server','proxy'))
    parser.add_argument('--config',type=Path,required=True)
    args=parser.parse_args()
    config=json.loads(args.config.read_text())
    try:
        (server if args.mode=='server' else proxy)(config)
    except BaseException as exc:
        if args.mode == 'server' and config.get('startup'):
            from .startup_contract import write_report, failure_category
            path = Path(config['report']).with_name('startup.json')
            report = json.loads(path.read_text()) if path.exists() else {}
            report.update(status='failed', error_type=type(exc).__name__, error=str(exc),
                          category=failure_category(exc, report.get('stage')))
            write_report(path, report)
        raise


if __name__=='__main__':main()

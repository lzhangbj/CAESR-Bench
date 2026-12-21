"""Native public development transports and the typed D2 continuation adapter."""
import hashlib
import json
from pathlib import Path
import shutil
import time

from .artifact_backend import ArtifactBackend, NativeTransport, _sha
from .c1_native_backend import C1NativeTransport
from .schema import ContractError, digest


def development_transport(request, runtime, profile, *, scheduling, creation_budget):
    if request.binding.task_id in ('D5.1','D5.3'):
        from .d5_development_transport import D5DevelopmentTransport
        return D5DevelopmentTransport(request,runtime,profile,scheduling=scheduling,creation_budget=creation_budget)
    if request.binding.task_id in ('D6.2','D6.5'):
        from .c2_cpu_transport import CPUTransport
        return CPUTransport(request,runtime.base,profile,scheduling=scheduling,creation_budget=creation_budget)
    if request.binding.task_id.startswith(('D1.', 'D2.', 'D3.')):
        return C1NativeTransport(request, runtime, profile, scheduling=scheduling, creation_budget=creation_budget)
    from .c2_ordinary_resources import resource_revision
    if request.binding.task_id in ('D4.1', 'D4.2') and resource_revision(request.profile) is None:
        from .c2_legacy_development import LegacyDevelopmentTransport
        return LegacyDevelopmentTransport(request, runtime, profile, scheduling=scheduling, creation_budget=creation_budget)
    return C2DevelopmentTransport(request, runtime, profile, scheduling=scheduling, creation_budget=creation_budget)


def c2_installer():
    from .c2_ordinary_install import INSTALL
    old = "if stage not in ('execution','judge'):raise ValueError('Exact native stage required')"
    privacy = "if stage=='execution' and (root/'opt/vendor/caesrbench').exists():"
    if INSTALL.count(old) != 1 or INSTALL.count(privacy) != 1:
        raise ContractError('Original ordinary installer preimage changed')
    result = INSTALL.replace(old, "if stage!='development':raise ValueError('Exact development stage required')").replace(
        privacy, "if stage!='judge' and (root/'opt/vendor/caesrbench').exists():")
    marker = "threads='1' if task in"
    if result.count(marker) != 1:
        raise ContractError('Original environment installer preimage changed')
    return result.replace(marker, "if task=='D6.3':libs=['/opt/blender/lib','/opt/blender-system-libs','/opt/lib','/opt/share/lib'];pythonpath='/public:/opt/share'\n" + marker)


def c2_publisher():
    from .c2_ordinary_install import PUBLISH
    old = "if value['stage_id'] not in ('execution','judge'):raise ValueError('Exact stage required')"
    storage = "value['input_storage']='runtime' if value['stage_id']=='execution' and value.get('resource_revision') is None else 'workspace'"
    if PUBLISH.count(old) != 1 or PUBLISH.count(storage) != 1:
        raise ContractError('Original ordinary publisher preimage changed')
    return PUBLISH.replace(old,
        "if value['stage_id']!='development' or value.get('development_schema')!='harbor-artifact-development-v1':raise ValueError('Exact development stage required')").replace(
            storage, "value['input_storage']='runtime'")


C2_WORKER_INSTALL = r'''
import hashlib,json,pathlib,shutil,sys
base=pathlib.Path('/workspace/session');bootstrap=pathlib.Path(sys.argv[1]);expected=sys.argv[2];original=sys.argv[3]
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
manifest=bootstrap/'runtime_manifest.json'
if sha(manifest)!=expected:raise ValueError('Development bootstrap manifest changed')
m=json.loads(manifest.read_bytes())
if m['kind']!='harbor-artifact-development-runtime-v1' or 'development_worker.py' not in m['files']:raise ValueError('Development worker inventory changed')
for name,expected_hash in m['files'].items():
 if name not in ('development_worker.py','d63_admission.json') and not name.startswith(('rootfs/opt/share/','rootfs/opt/blender/','rootfs/opt/blender-system-libs/')):raise ValueError('Foreign development dependency')
 if '..' in pathlib.PurePosixPath(name).parts:raise ValueError('Unsafe dependency member')
 member=bootstrap/name
 if any(a.is_symlink() for a in (member,*member.parents)) or not member.is_file() or sha(member)!=expected_hash:raise ValueError('Development dependency drift')
p=bootstrap/'development_worker.py'
if p.is_symlink() or sha(p)!=m['files']['development_worker.py']:raise ValueError('Development worker changed')
worker=pathlib.Path('/workspace/worker.py')
if worker.is_symlink() or sha(worker)!=original:raise ValueError('Ordinary worker preimage changed')
if (base/'agent-started').exists():raise ValueError('Development wrapper after candidate activity')
if any(name.startswith('rootfs/') for name in m['files']):
 if m.get('task_id')!='D6.3' or len(sys.argv)!=5:raise ValueError('Exact D6.3 destination required')
 root=pathlib.Path(sys.argv[4])
 for name,expected_hash in m['files'].items():
  if not name.startswith('rootfs/'):continue
  out=root/name[len('rootfs/'):]
  if any(a.is_symlink() for a in (out,*out.parents)) or out.exists():raise ValueError('Dependency destination collision')
  out.parent.mkdir(parents=True,exist_ok=True)
  shutil.copyfile(bootstrap/name,out);out.chmod((bootstrap/name).stat().st_mode&0o777)
  if sha(out)!=expected_hash:raise ValueError('Cross-volume dependency copy drift')
shutil.copyfile(worker,base/'development-mounts.py')
shutil.copyfile(p,worker)
print(json.dumps(dict(original_worker_sha256=original,development_worker_sha256=sha(worker),public_only=True,clock_reset=False)))
'''


STAGED_WARMUP_INSTALL = r'''
import hashlib,json,pathlib,sys
root,session,program,expected=sys.argv[1:]
root=pathlib.Path(root);session=pathlib.Path(session);raw=program.encode()
def safe(path):
 if not path.is_absolute() or '..' in path.parts or any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Untrusted warmup path')
 return path
safe(root);safe(session)
if len(raw)>65536 or hashlib.sha256(raw).hexdigest()!=expected:raise ValueError('Trusted warmup source drift')
if any((session/name).exists() for name in ('agent-started','setup-started','artifact-frozen')):raise ValueError('Warmup installation after release')
marker=safe(session/'ordinary-stage.json');value=json.loads(marker.read_bytes())
if (value.get('schema')!='harbor-c2-ordinary-inputs-v1' or value.get('state')!='ready'
 or value.get('stage_id')!='development' or value.get('development_schema')!='harbor-artifact-development-v1'
 or value.get('input_storage')!='runtime' or '/stage' in value.get('mounts',{})):raise ValueError('Exact unshadowed development warmup required')
target=safe(root/'stage/runtime/warmup.py')
if target.exists():raise ValueError('Trusted warmup cannot replace a runtime member')
target.parent.mkdir(parents=True,exist_ok=True)
with target.open('xb') as stream:stream.write(raw)
target.chmod(0o444)
if hashlib.sha256(target.read_bytes()).hexdigest()!=expected:raise ValueError('Installed warmup source drift')
print(json.dumps(dict(path='/stage/runtime/warmup.py',sha256=expected,bytes=len(raw))))
'''


async def staged_development_probe(sandbox, program, *, remaining, seconds=60):
    """Install one controller-pinned setup program, never overwrite sealed bytes."""
    if (not isinstance(program, str) or not program or len(program.encode()) > 65536
            or not 0 < seconds <= 1200 or sandbox.closed or not sandbox.clean
            or sandbox._agent_started or getattr(sandbox, '_setup_started', False)):
        raise ContractError('One bounded trusted development warmup required')
    expected = dict(path='/stage/runtime/warmup.py',
        sha256=hashlib.sha256(program.encode()).hexdigest(), bytes=len(program.encode()))
    installed = json.loads(await sandbox.trusted_exec(['/usr/bin/python3', '-c',
        STAGED_WARMUP_INSTALL, sandbox.rootfs_path, '/workspace/session', program,
        expected['sha256']], timeout=remaining()))
    if installed != expected:
        raise ContractError('Staged development warmup identity changed')
    result = await sandbox.execute_setup(['python3', '/stage/runtime/warmup.py'], min(seconds, remaining()))
    return dict(result, staged_warmup=installed)


def d63_development_probe(probe):
    """One immutable entry; retain all three original checks and their 60s caps."""
    pillow = "import PIL;from PIL import Image;assert PIL.__version__=='10.4.0';assert Image.new('RGB',(2,2)).size==(2,2)"
    checks = [('numerics', ['-c', probe]), ('pillow', ['-c', pillow]),
              ('blender', ['/public/scripts/blender.py', '--binary', '/opt/blender/blender', '--', '--version'])]
    return ("import json,subprocess,sys\n" + f"checks={checks!r}\n" +
        "for name,args in checks:\n"
        " result=subprocess.run([sys.executable,*args],timeout=60,check=True,capture_output=True,text=True)\n"
        " print(result.stdout,end='');print(result.stderr,end='',file=sys.stderr)\n"
        " print('CAESRBENCH_D63_SETUP='+json.dumps(dict(check=name,exit_code=result.returncode)),flush=True)\n")


class C2DevelopmentTransport(C1NativeTransport):
    async def setup(self, projection):
        from .artifact_stream import transfer_tree
        from .c2_ordinary_install import PROBE, linker_programs
        r, s = self.request, self.sandbox
        base = self.runtime.base
        if base is None:
            raise ContractError('Original C2 development base required')
        report = dict(runtime=await s.prepare(), role='development')
        end = min(time.monotonic() + r.controls.transfer_seconds, s.setup_deadline)
        def remaining():
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError('Original development setup/transfer deadline exhausted')
            return left
        async def trusted(argv):
            return await s.trusted_exec(argv, timeout=remaining())
        remote = '/workspace/session/work/ordinary-runtime-staging'
        report['runtime_transfer'] = await transfer_tree(s, base.root, remote, upload=True,
            max_bytes=r.controls.transfer.max_bytes, protection=r.controls.transfer, seconds=remaining())
        report['install'] = json.loads(await trusted(['/usr/bin/python3', '-c', c2_installer(),
            remote, base.manifest.sha256, s.rootfs_path, 'development']))
        await trusted(['/usr/bin/python3', '-c', 'import shutil;shutil.rmtree("/workspace/session/work/ordinary-runtime-staging")'])
        linker, aliases = linker_programs()
        if r.binding.task_id != 'D4.4':
            report['linker'] = json.loads(await trusted(['/usr/bin/python3', '-c', linker, s.rootfs_path]))
        if self.profile.gpu_count:
            report['assigned_driver_aliases'] = json.loads(await trusted(['/usr/bin/python3', '-c', aliases, s.rootfs_path]))
        bootstrap = '/workspace/session/work/development-bootstrap'
        report['bootstrap_transfer'] = await transfer_tree(s, self.runtime.root, bootstrap, upload=True,
            max_bytes=r.controls.transfer.max_bytes, protection=r.controls.transfer, seconds=remaining())
        report['worker'] = json.loads(await trusted(['/usr/bin/python3', '-c', C2_WORKER_INSTALL,
            bootstrap, self.runtime.manifest.sha256, base.verify(full=False)['files']['ordinary_worker.py']['sha256'], s.rootfs_path]))
        await trusted(['/usr/bin/python3', '-c', 'import shutil;shutil.rmtree("/workspace/session/work/development-bootstrap")'])
        files = {str(p.relative_to(projection)): _sha(p) for p in projection.rglob('*') if p.is_file()}
        mounts = {'/public': 'public'}
        if r.binding.task_id == 'D6.4':
            mounts['/opt/share'] = '_extra'
        report['public_transfer'] = await transfer_tree(s, projection, '/workspace/session/work/ordinary-input-staging',
            upload=True, max_bytes=r.controls.transfer.max_bytes, protection=r.controls.transfer, seconds=remaining())
        value = dict(task_id=r.binding.task_id, stage_id='development',
            development_schema='harbor-artifact-development-v1', mounts=mounts, files=files)
        report['projection'] = json.loads(await trusted(['/usr/bin/python3', '-c', c2_publisher(),
            s.rootfs_path, json.dumps(value)]))
        s._public_provisioned = True
        report['resources'] = await self.audit_resources(timeout=remaining())
        program = d63_development_probe(PROBE) if r.binding.task_id == 'D6.3' else PROBE
        probe = await staged_development_probe(s, program, remaining=remaining,
            seconds=180 if r.binding.task_id == 'D6.3' else 60)
        if probe.get('exit_code') != 0 or probe.get('cleanup_confirmed') is not True or probe.get('error'):
            raise ContractError('Original numerical development closure failed')
        if r.binding.task_id == 'D6.3':
            prefix = 'CAESRBENCH_D63_SETUP='
            checks = [json.loads(line[len(prefix):]) for line in probe.get('stdout', '').splitlines()
                      if line.startswith(prefix)]
            if checks != [dict(check=name, exit_code=0) for name in ('numerics','pillow','blender')]:
                raise ContractError('Original D6.3 development closure evidence missing')
            report.update(d63_pillow=checks[1], d63_blender=checks[2])
        report.update(probe=probe, qualification_passed=False, private_controller_installed=False)
        s._record('artifact-development-readiness.json', report)
        return report


class D2ContinuationTransport(NativeTransport):
    """Original D2 installer/ABI with the same run-wide finite allocation guard."""
    def __init__(self, request, runtime, profile, *, scheduling, creation_budget):
        super().__init__(request, runtime, profile)
        self.scheduling, self.creation_budget = scheduling, creation_budget

    allocate = C1NativeTransport.allocate


class D2ContinuationFactory:
    def __init__(self, runtime, *, binding, profile, invocations, case_ids, launch_check,
                 scheduling, creation_ledger, continuation, transport_factory=None):
        from .artifact_backend import RuntimeBundle, C1_KIND, D2_OFFLINE_KIND
        from .artifact_development_backend import ArtifactDevelopmentContinuation
        if (type(continuation) is not ArtifactDevelopmentContinuation or not isinstance(runtime, RuntimeBundle)
                or runtime.kind not in (C1_KIND, D2_OFFLINE_KIND) or not binding.task_id.startswith('D2.')
                or len(invocations) != 1 or invocations[0].stage_id != 'judge'):
            raise ContractError('Exact typed original D2 continuation required')
        continuation.verify_for(binding=binding, profile=profile, case_ids=case_ids, runtime=runtime,
            scheduling=scheduling, creation_ledger=creation_ledger, post_units=len(case_ids))
        self.binding, self.profile, self.runtime = binding, profile, runtime
        self.invocations, self.case_ids = tuple(invocations), tuple(case_ids)
        self.launch_check, self.continuation = launch_check, continuation
        self.scheduling, self.transport_factory = scheduling, transport_factory
        from .artifact_groups import invocation_data
        self.backend_id = 'native-d2-development-continuation-v1:' + digest(dict(
            continuation=continuation.identity(), runtime=runtime.identity,
            invocation=invocation_data(invocations[0]), recording_transport=transport_factory is not None))

    def __call__(self, request):
        self.continuation.verify()
        if (request.binding != self.binding or request.profile.sha256 != self.profile.sha256
                or request.case_id not in self.case_ids or request.invocation != self.invocations[0]):
            raise ContractError('D2 continuation request differs from original plan')
        if self.transport_factory is not None:
            factory = self.transport_factory
        else:
            def factory(r, runtime, profile):
                return D2ContinuationTransport(r, runtime, profile, scheduling=self.scheduling,
                    creation_budget=self.continuation.budget())
        return D2ContinuationBackend(request, self.runtime, self.launch_check,
            transport_factory=factory, controller_check=self.continuation.verify)


class D2ContinuationBackend(ArtifactBackend):
    async def allocate(self):
        if self._allocation_check is None:
            raise ContractError('Typed D2 continuation requires the shared allocation guard')
        return await super().allocate()

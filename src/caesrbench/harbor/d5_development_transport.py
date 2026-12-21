"""Exact D5 original installer/ABI with public-only development publication."""
import json
from pathlib import Path
import time

from .artifact_backend import _sha
from .c2_ordinary_backend import OrdinaryTransport
from .schema import ContractError


def helper_identity(manifest):
    """Only already-authenticated worker pins cross the exec argument boundary."""
    task = manifest['task_id']
    if task not in ('D5.1', 'D5.3'):
        raise ContractError('Exact D5 helper task required')
    names = {'d5_worker.py', 'd53_worker.py' if task == 'D5.3' else 'd5_worker.py'}
    return dict(task_id=task, files={name: dict(sha256=manifest['files'][name]['sha256'])
                                    for name in sorted(names)})


def installer_program():
    from .d5_native_install import installer_program as original
    source = original()
    before = "if stage not in ('execution','judge'):raise ValueError('Exact native stage required')"
    privacy = "if stage=='execution' and (root/'opt/vendor/caesrbench').exists():"
    if source.count(before) != 1 or source.count(privacy) != 1:
        raise ContractError('D5 original installer preimage changed')
    return source.replace(before, "if stage!='development':raise ValueError('Exact D5 development required')").replace(
        privacy, "if (root/'opt/vendor/caesrbench').exists():")


WORKER_INSTALL = r'''
import hashlib,json,pathlib,shutil,sys
bootstrap,expected,base_manifest,root=sys.argv[1:5];bootstrap=pathlib.Path(bootstrap);base_manifest=json.loads(base_manifest)
root=pathlib.Path(root);base=pathlib.Path('/workspace/session');worker=pathlib.Path('/workspace/worker.py')
def safe(p):
 if any(x.is_symlink() for x in (p,*p.parents)):raise ValueError('Linked D5 bootstrap')
 return p
def sha(p):return hashlib.sha256(safe(p).read_bytes()).hexdigest()
if sha(bootstrap/'runtime_manifest.json')!=expected:raise ValueError('D5 bootstrap manifest drift')
m=json.loads((bootstrap/'runtime_manifest.json').read_bytes());task=m.get('task_id')
if (m.get('kind')!='harbor-artifact-development-runtime-v1' or task not in ('D5.1','D5.3')
 or base_manifest['task_id']!=task or set(m['files'])!={'d5_development_worker.py','d5_assigned_gpu.py'}):raise ValueError('Exact D5 bootstrap identity required')
if m['base_runtime']['manifest']['sha256']!=sys.argv[5]:raise ValueError('D5 original base identity drift')
if (base/'agent-started').exists():raise ValueError('D5 development wrapper after activity')
preimage='d53_worker.py' if task=='D5.3' else 'd5_worker.py'
if sha(worker)!=base_manifest['files'][preimage]['sha256']:raise ValueError('D5 worker preimage drift')
p=bootstrap/'d5_development_worker.py'
if sha(p)!=m['files'][p.name]:raise ValueError('D5 development worker drift')
if any((root/name).exists() for name in ('opt/vendor/caesrbench','opt/vendor/scripts')):
 raise ValueError('Private D5 controller visible in development')
assigned=bootstrap/'d5_assigned_gpu.py'
if sha(assigned)!=m['files'][assigned.name]:raise ValueError('D5 assigned-device reader drift')
shutil.copyfile(assigned,safe(base/'d5-development-assigned.py'))
if task=='D5.3':
 share=safe(root/'opt/share')
 if share.exists() and not share.is_dir():raise ValueError('D5.3 extra mountpoint invalid')
 share.mkdir(parents=True,exist_ok=True)
shutil.copyfile(p,worker)
print(json.dumps(dict(task_id=task,development_worker_sha256=sha(worker),private_controller_installed=False)))
'''


class D5DevelopmentTransport(OrdinaryTransport):
    def __init__(self, request, runtime, profile, *, scheduling, creation_budget):
        from .artifact_development_runtime import ArtifactDevelopmentRuntime
        from .d5_native_runtime import D5Runtime, selected_profile, version, verify_binding_runtime
        from .c2_ordinary_runtime import execution_profile
        task = request.binding.task_id
        if (task not in ('D5.1','D5.3') or type(runtime) is not ArtifactDevelopmentRuntime
                or request.invocation.stage_id != 'development'
                or request.profile.sha256 != selected_profile(task).sha256):
            raise ContractError('Exact D5 development transport request required before allocation')
        stage = next(s for s in request.profile.stages if s.stage_id == 'development')
        base = runtime.base
        if (type(base) is not D5Runtime or base.kind != version(task)
                or profile != execution_profile(stage, task) or profile.gpu_count != 1):
            raise ContractError('Original D5 development resources/runtime required before allocation')
        verify_binding_runtime(request.binding, base)
        super().__init__(request, runtime, profile, scheduling=scheduling, creation_budget=creation_budget)

    async def setup(self, projection):
        from .artifact_stream import transfer_tree
        from .artifact_development_transport import c2_publisher
        from .d5_native_install import linker_programs, probe_program
        from .d5_native_runtime import D5Runtime, version
        base = self.runtime.base
        r, s = self.request, self.sandbox
        if (type(base) is not D5Runtime or base.kind != version(r.binding.task_id)
                or r.invocation.stage_id != 'development' or self.profile.gpu_count != 1):
            raise ContractError('Exact D5 development transport/runtime required')
        original = base.verify(full=False)
        helpers = json.dumps(helper_identity(original), sort_keys=True)
        if {p.name for p in projection.iterdir()} != {'public'}:
            raise ContractError('Only canonical public files may enter D5 development')
        report = dict(runtime=await s.prepare())
        end = min(time.monotonic() + r.controls.transfer_seconds, s.setup_deadline)
        def remaining():
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError('Original D5 development setup/transfer allowance exhausted')
            return left
        async def trusted(argv):
            return await s.trusted_exec(argv, timeout=remaining())
        remote = '/workspace/session/work/d5-development-runtime-staging'
        report['runtime_transfer'] = await transfer_tree(s, base.root, remote, upload=True,
            max_bytes=r.controls.transfer.max_bytes, protection=r.controls.transfer, seconds=remaining())
        report['install'] = json.loads(await trusted(['/usr/bin/python3', '-c', installer_program(),
            remote, base.manifest.sha256, s.rootfs_path, 'development']))
        # Pin the existing standalone extra/GPU readers before staging deletion.
        copy_helpers = "import hashlib,pathlib,shutil,sys,json;p=pathlib.Path(sys.argv[1]);m=json.loads(sys.argv[2]);b=pathlib.Path('/workspace/session');\nfor source,target in [('d5_worker.py','d5-development-extra.py')]:\n f=p/source\n if f.is_symlink() or hashlib.sha256(f.read_bytes()).hexdigest()!=m['files'][source]['sha256']:raise ValueError('D5 helper identity drift')\n shutil.copyfile(f,b/target)\n"
        report['helper_copy'] = await trusted(['/usr/bin/python3', '-c', copy_helpers, remote, helpers])
        await trusted(['/usr/bin/python3', '-c', 'import shutil,sys;shutil.rmtree(sys.argv[1])', remote])
        linker, aliases = linker_programs()
        report['linker'] = json.loads(await trusted(['/usr/bin/python3', '-c', linker, s.rootfs_path]))
        report['assigned_driver_aliases'] = json.loads(await trusted(['/usr/bin/python3', '-c', aliases, s.rootfs_path]))
        bootstrap = '/workspace/session/work/d5-development-bootstrap'
        report['bootstrap_transfer'] = await transfer_tree(s, self.runtime.root, bootstrap, upload=True,
            max_bytes=r.controls.transfer.max_bytes, protection=r.controls.transfer, seconds=remaining())
        report['worker'] = json.loads(await trusted(['/usr/bin/python3', '-c', WORKER_INSTALL,
            bootstrap, self.runtime.manifest.sha256, helpers, s.rootfs_path, base.manifest.sha256]))
        await trusted(['/usr/bin/python3', '-c', 'import shutil,sys;shutil.rmtree(sys.argv[1])', bootstrap])
        files = {str(p.relative_to(projection)): _sha(p) for p in projection.rglob('*') if p.is_file()}
        report['public_transfer'] = await transfer_tree(s, projection, '/workspace/session/work/ordinary-input-staging',
            upload=True, max_bytes=r.controls.transfer.max_bytes, protection=r.controls.transfer, seconds=remaining())
        value = dict(task_id=r.binding.task_id, stage_id='development',
            development_schema='harbor-artifact-development-v1', mounts={'/public': 'public'}, files=files)
        report['projection'] = json.loads(await trusted(['/usr/bin/python3', '-c', c2_publisher(), s.rootfs_path, json.dumps(value)]))
        s._public_provisioned = True
        report['resources'] = await self.audit_resources(timeout=remaining())
        from .artifact_development_transport import staged_development_probe
        probe = await staged_development_probe(s, probe_program(r.binding.task_id,
            target_gpu=r.binding.task_id == 'D5.3'), remaining=remaining)
        if probe.get('exit_code') != 0 or probe.get('cleanup_confirmed') is not True or probe.get('error'):
            raise ContractError('Original D5 development numerical/device readiness failed')
        report.update(probe=probe, private_controller_installed=False, qualification_passed=False)
        s._record('d5-development-readiness.json', report)
        return report

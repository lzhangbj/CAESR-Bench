"""D1.1 stage orchestration for direct Blender scene submissions.

The controller transfers opaque bounded files; semantic capture interpretation
and all scoring run in the fresh judge. Scene preparation loads the frozen scene
with automatic script execution disabled; no submitted program is executed.
"""
import argparse
import asyncio
import json
from pathlib import Path
import time
import uuid

from caesrbench.runtime.coding_controller import fixture_wheel
from caesrbench.runtime.d1_1_profiles import stage_allocation
from caesrbench.runtime.d1_1_gpu_probe import PROBE
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox, InvalidArtifact
from caesrbench.runtime.stage_timing import StageClock
from caesrbench.tasks.d1_1_primitive_scene.public_package import IMAGE_IDS, package


WARMUP = '''import os,resource
import numpy,scipy,PIL,json
print('CAESRBENCH_TERMINAL_PACKAGES='+json.dumps(dict(numpy=numpy.__version__,scipy=scipy.__version__,pillow=PIL.__version__)),flush=True)
shm=os.statvfs('/dev/shm')
assert shm.f_blocks*shm.f_frsize==1073741824, 'Unexpected shared-memory capacity'
with open('/dev/shm/roundtrip','wb') as f:f.write(b'qualification')
os.unlink('/dev/shm/roundtrip')
assert resource.getrlimit(resource.RLIMIT_NOFILE)==(1024,1024)
assert resource.getrlimit(resource.RLIMIT_FSIZE)==(2147483648,2147483648)
print('CAESRBENCH_SHM_BYTES=1073741824',flush=True)
os.makedirs('/work/cuda-cache',exist_ok=True)
os.execv('/opt/blender/blender',['blender','--background','--factory-startup',
 '--disable-autoexec','--python-exit-code','2','--python','/stage/runtime/warmup_blender.py'])
'''

BUILD = '''import pathlib,sys,os
sys.path.insert(0,'/public/interface')
from blender_submission import inspect_package
inspect_package(pathlib.Path('/stage/submission'))
pathlib.Path('/work/capture').mkdir()
os.execv('/opt/blender/blender',['blender','--background','--factory-startup',
 '--disable-autoexec','--python-exit-code','2','--python','/public/interface/blender_build.py','--',
 '--submission','/stage/submission','--capture','/work/capture/capture.json',
 '--ready-marker','/work/builder-ready.json','--start-marker','/stage/runtime/start'])
'''

INTERFACE_QUALIFICATION = '''
import runpy,sys,shutil
sys.path.insert(0,'/public/interface')
from image_png import decode_rgb_png
import numpy as np
# These tiny generic projection/texture smoke checks are not scored task renders.
# Keep their cost independent of the official 4096-sample grading policy, even
# when a frozen public SDK contains older renderer defaults.
@bpy.app.handlers.persistent
def smoke_quality(scene,*unused):
 scene.cycles.samples=64
 scene.cycles.use_adaptive_sampling=False
 scene.cycles.use_denoising=False
bpy.app.handlers.render_pre.append(smoke_quality)
for device in ('CPU','CUDA'):
 for fixture in ('cameras','textures'):
  bpy.ops.wm.read_factory_settings(use_empty=False)
  if smoke_quality not in bpy.app.handlers.render_pre:
   bpy.app.handlers.render_pre.append(smoke_quality)
  sys.argv=['blender','--','--sdk','/public/interface','--output',
    '/work/interface-check/'+fixture+'-'+device,'--device',device]
  runpy.run_path('/stage/runtime/qualify_'+fixture+'.py',run_name='__main__')
errors={}
for fixture,names in [('cameras',['unequal_focal','identity_warp','skew','distortion','barrel']),
                      ('textures',['original','captured'])]:
 for name in names:
  images=[]
  for device in ('CPU','CUDA'):
   p=pathlib.Path('/work/interface-check')/(fixture+'-'+device)/(name+'.png')
   images.append(np.frombuffer(decode_rgb_png(p.read_bytes()).pixels,dtype=np.uint8).astype(float))
  error=float(np.abs(images[0]-images[1]).mean()/255)
  errors[fixture+'/'+name]=error
  assert error<1/255,(fixture,name,error)
print('CAESRBENCH_INTERFACE_PARITY='+json.dumps(errors),flush=True)
if smoke_quality in bpy.app.handlers.render_pre:
 bpy.app.handlers.render_pre.remove(smoke_quality)
shutil.rmtree('/work/interface-check')
'''

RESOURCE_AUDIT = '''import json,pathlib,os,subprocess
r=pathlib.Path('/sys/fs/cgroup')
def read(n):
 p=r/n
 return p.read_text().strip() if p.exists() else None
print(json.dumps({'cpu_max':read('cpu.max'),'memory_max':read('memory.max'),
 'cpuset_cpus_effective':read('cpuset.cpus.effective'),'host_affinity':sorted(os.sched_getaffinity(0)),
 'pids_max':read('pids.max'),'memory_events':read('memory.events'),'memory_peak':read('memory.peak'),
 'gpu':subprocess.run(['/usr/bin/nvidia-smi','--query-gpu=name,memory.total,driver_version,mig.mode.current',
                     '--format=csv,noheader'],capture_output=True,text=True,check=True,timeout=10).stdout.strip(),
 'workspace_statvfs_bytes':os.statvfs('/workspace').f_blocks*os.statvfs('/workspace').f_frsize,
 'workspace_mounts':[l for l in pathlib.Path('/proc/self/mountinfo').read_text().splitlines()
                     if ' /workspace ' in l]}))
'''


def verify_resources(resources, profile):
    """Accept a measured quota or an exact cgroup CPU set, not requested limits."""
    quota, period = resources['cpu_max'].split()
    cpus = set()
    for part in resources.get('cpuset_cpus_effective', '').split(','):
        if not part:
            continue
        bounds = part.split('-')
        low, high = int(bounds[0]), int(bounds[-1])
        if len(bounds) > 2 or not 0 <= low <= high <= 65535:
            raise RuntimeError('invalid effective CPU set')
        cpus.update(range(low, high + 1))
    if not cpus or int(period) <= 0:
        raise RuntimeError('missing effective CPU allocation')
    quota_cores = len(cpus) if quota == 'max' else int(quota) / int(period)
    if (min(quota_cores, len(cpus)) != profile.cpu_cores
            or int(resources['memory_max']) != profile.memory_mib * 1024**2):
        raise RuntimeError('actual CPU/RAM cgroup does not match D1.1 profile')
    return 'cpuset' if len(cpus) == profile.cpu_cores else 'cpu_quota'


def write_bundle(root, files):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    root.chmod(0o700)
    for name, data in files.items():
        parts = Path(name).parts
        if not parts or Path(name).is_absolute() or any(p in ('.', '..') for p in parts):
            raise ValueError('invalid maintainer bundle path')
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return root


def runtime_files(role):
    scientific = Path(__file__).parent / 'probes/scientific_runtime.py'
    check = "import scipy,PIL\nprint('CAESRBENCH_BLENDER_PACKAGES='+json.dumps(dict(numpy=__import__('numpy').__version__,scipy=scipy.__version__,pillow=PIL.__version__)),flush=True)\n"
    warmup=WARMUP.replace('2147483648',str(stage_allocation(role).execution.guest_file_bytes))
    files = {'warmup.py': warmup.encode(), 'warmup_blender.py': (PROBE + check).encode(),
             'scientific_runtime.py': scientific.read_bytes(),
             'start': b'Controller starts active budget before launching submission work.\n'}
    if role == 'build':
        files['build.py'] = BUILD.encode()
    elif role == 'judge':
        task = Path(__file__).resolve().parents[1] / 'tasks/d1_1_primitive_scene'
        files['evaluation.py'] = (task / 'evaluation.py').read_bytes()
        for name in ('c1_scoring', 'c1_scoring_adapters'):
            files['caesrbench/tasks/'+name+'.py']=(task.parent/(name+'.py')).read_bytes()
        for package in ('caesrbench','caesrbench/tasks','caesrbench/tasks/d1_common'):
            files[package+'/__init__.py']=b''
        for module in ('metrics','image_metrics','perceptual','camera_metrics'):
            files['caesrbench/tasks/d1_common/'+module+'.py']=(task.parent/'d1_common'/(module+'.py')).read_bytes()
        from caesrbench.tasks.d1_common.perceptual import DEFAULT_WEIGHTS, load_weights
        load_weights(str(DEFAULT_WEIGHTS.resolve()))
        files['lpips_alex_v01.npz']=DEFAULT_WEIGHTS.read_bytes()
        files['geometry_alignment.py'] = (task / 'geometry_alignment.py').read_bytes()
        for fixture in ('cameras', 'textures'):
            name = 'qualify_'+fixture+'.py'
            files[name] = (task/name).read_bytes()
        files['warmup_blender.py'] += INTERFACE_QUALIFICATION.encode()
    return files


def public_files(case):
    observations = Path(case) / 'public/observations'
    return package({name: (observations / (name + '.png')).read_bytes() for name in IMAGE_IDS})


async def prepare_stage(root, role, public, *, inputs=None, active_seconds=None,
                        factory=KubernetesSandbox, setup_seconds=1200, allocation_override=None,
                        runtime_override=None, public_task_id=None, require_interface_parity=True,
                        development_source_hosts=(), development_source_policy=None):
    """Provision and warm a fresh stage; caller owns cleanup of returned backend.

    On failure this function closes the partially created pod before re-raising.
    No submitted code or submission-dependent rendering occurs during warmup.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=False)
    root.chmod(0o700)
    allocation = allocation_override or stage_allocation(role, active_seconds=active_seconds)
    if allocation.role != role:
        raise ValueError("stage allocation role mismatch")
    # Native 4-GiB captures need a larger opaque-transfer allowance. This does
    # not extend the separately enforced active command/development budget.
    transfer_seconds = 2400 if allocation.snapshot_bytes > 512*1024**2 else 600
    backend = factory(root / 'backend', phase_seconds=setup_seconds + allocation.active_seconds + transfer_seconds + 120,
                      wheel=fixture_wheel(), profile=allocation.execution)
    started = time.monotonic()
    report = {'allocation': allocation.disclosure(), 'setup_seconds': None}
    async def setup():
        report['runtime'] = await backend.prepare()
        report['renderer'] = await backend.provision_renderer()
        if role=='development':
            network_options = {'source_hosts': development_source_hosts} if development_source_hosts else {}
            if development_source_policy is not None:
                network_options['source_policy'] = development_source_policy
            report['development_runtime']=await backend.provision_development(**network_options)
        runtime = write_bundle(root / 'runtime-bundle', runtime_override if runtime_override is not None else runtime_files(role))
        await backend.stage_directory(runtime, slot='runtime', compressed=True)
        for slot, directory in (inputs or {}).items():
            await backend.stage_directory(directory, slot=slot, compressed=True)
        if public_task_id is None:
            await backend.provision_public(public)
        else:
            await backend.provision_public_directory(public, task_id=public_task_id)
        report['scientific_packages'] = json.loads(await backend._exec(
            ['/usr/bin/python3', backend.rootfs_path + '/stage/runtime/scientific_runtime.py'],
            timeout=240))
        report['resources'] = json.loads(await backend._exec(
            ['/usr/bin/python3', '-c', RESOURCE_AUDIT], timeout=15))
        resources = report['resources']
        report['cpu_enforcement'] = verify_resources(resources, allocation.execution)
        # Queue allowance can grow without increasing one trusted warmup command.
        warmup = await backend.execute_setup(['python3', '/stage/runtime/warmup.py'], min(1200,setup_seconds))
        report['warmup'] = warmup
        if warmup.get('exit_code') != 0 or warmup.get('cleanup_confirmed') is not True:
            raise RuntimeError('generic CUDA warmup failed')
        lines = [line.split('=', 1)[1] for line in warmup.get('stdout', '').splitlines()
                 if line.startswith('CAESRBENCH_GPU_RESULT=')]
        if len(lines) != 1:
            raise RuntimeError('generic CUDA warmup has no unique result')
        report['cuda'] = json.loads(lines[0])
        report['effective_renderer'] = {'name': 'Blender', 'version': report['cuda']['blender'],
            'engine': 'CYCLES', 'device': 'CUDA', 'generic_warmup_passed': True,
            'note': 'renderer above is the base installation receipt, not the final device qualification.'}
        parity = [line.split('=', 1)[1] for line in warmup.get('stdout', '').splitlines()
                  if line.startswith('CAESRBENCH_INTERFACE_PARITY=')]
        if role == 'judge' and require_interface_parity:
            if len(parity) != 1:
                raise RuntimeError('missing generic interface CPU/CUDA qualification')
            report['interface_parity'] = json.loads(parity[0])
        report['setup_seconds'] = time.monotonic() - started
        report['ready'] = True
        (root / 'setup.json').write_text(json.dumps(report, indent=2) + '\n')
        return backend, report
    try:
        # The pod lifetime reserves setup + full active budget + transfer/cleanup.
        # Bound ALL provisioning, staging and warmup together, not just each RPC,
        # so slow setup cannot consume the promised active allocation.
        # Allocation has its own allowance; the outer setup watchdog must not
        # cancel a queued pod before that allowance expires.
        queue_seconds = getattr(backend, 'queue_seconds', 0)
        if type(queue_seconds) not in (int, float):
            queue_seconds = 0
        return await asyncio.wait_for(setup(), setup_seconds + queue_seconds)
    except BaseException:
        report['setup_seconds'] = time.monotonic() - started
        report['ready'] = False
        report['cleanup_confirmed'] = await backend.close()
        (root / 'setup.json').write_text(json.dumps(report, indent=2) + '\n')
        raise


async def run_active(backend, argv, seconds):
    """Enforce a nonrenewable active clock outside the guest, including RPC time."""
    timer = StageClock(seconds)
    timer.start()
    try:
        result = await asyncio.wait_for(backend.execute(argv, timer.remaining()), timer.remaining())
    except asyncio.TimeoutError:
        result = {'status': 'timeout', 'exit_code': None,
                  'cleanup_confirmed': backend.closed, 'source': 'controller_deadline'}
    finally:
        timer.finish()
    return result, timer


async def final_resources(backend):
    if backend.closed:
        return {'unavailable': 'pod already closed during cancellation'}
    try:
        return json.loads(await backend._exec(['/usr/bin/python3', '-c', RESOURCE_AUDIT], timeout=15))
    except Exception as exc:
        return {'unavailable': type(exc).__name__}


def stage_failure(result, before, after, *, untrusted_builder=False, scene_preparation=False):
    """Only observed budget breaches are agent failures in a trusted judge."""
    if result.get('status') == 'timeout':
        return {'status': 'submission_failed', 'reason': 'active_time_limit', 'summary': 0}
    def oom_count(record):
        lines = record.get('resources', record).get('memory_events', '').splitlines()
        return dict(line.split() for line in lines if len(line.split()) == 2).get('oom_kill', '0')
    if int(oom_count(after)) > int(oom_count(before)):
        return {'status': 'submission_failed', 'reason': 'memory_limit', 'summary': 0}
    if scene_preparation:
        return {'status': 'submission_failed', 'reason': 'scene_preparation_error', 'summary': 0}
    if untrusted_builder:
        return {'status': 'submission_failed', 'reason': 'builder_error', 'summary': 0}
    return {'status': 'infrastructure_failed', 'reason': 'trusted_judge_failed'}


async def build_submission(root, submission, public, *, seconds=300, factory=KubernetesSandbox,
                           setup_seconds=1200):
    from caesrbench.tasks.d1_1_primitive_scene.blender_submission import inspect_package
    inspect_package(submission)
    root = Path(root)
    backend, setup = await prepare_stage(root, 'build', public,
        inputs={'submission': submission}, active_seconds=seconds, factory=factory,setup_seconds=setup_seconds)
    report = {'role': 'build', 'purpose': 'scene_preparation',
              'submission_format': 'd1-blend-scene-v1', 'executes_submission_program': False,
              'setup': setup, 'status': 'infrastructure_failed'}
    timer = None
    try:
        result, timer = await run_active(backend, ['python3', '/stage/runtime/build.py'], seconds)
        report['execution'] = result
        report['final_resources'] = await final_resources(backend)
        if result.get('cleanup_confirmed') is not True:
            raise RuntimeError('builder process cleanup unconfirmed')
        if result.get('exit_code') != 0:
            report.update(stage_failure(result, setup, report['final_resources'], scene_preparation=True))
        else:
            started = time.monotonic()
            try:
                report['capture'] = await asyncio.wait_for(
                    backend.collect_directory(root / 'capture', source='capture', compressed=True), 600)
                report['status'] = 'built'
            except InvalidArtifact:
                report.update(status='infrastructure_failed', reason='invalid_benchmark_capture_package')
            finally:
                report['transfer_seconds'] = time.monotonic() - started
    finally:
        cleanup_started = time.monotonic()
        try:
            if backend.clean:
                try:report['logs']=await asyncio.wait_for(backend.collect_development_records(root/'logs'),600)
                except Exception as exc:
                    report.update(status='infrastructure_failed',log_collection_error=type(exc).__name__)
        finally:
            report['cleanup_confirmed'] = await backend.close()
        if timer:
            timer.cleaned()
            report['timing'] = timer.report()
            report['timing'].update(setup_seconds=setup.get('setup_seconds'),
                post_active_seconds=report['timing']['cleanup_seconds'],
                cleanup_seconds=time.monotonic()-cleanup_started,
                active_accounting='Includes task-process startup, execution RPC and inner process cleanup.')
        if not report['cleanup_confirmed']:
            report['status'] = 'infrastructure_failed'
        (root / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


async def judge_capture(root, capture, private_case, public, *, seconds=1200, factory=KubernetesSandbox,
                        setup_seconds=1200):
    root = Path(root)
    backend, setup = await prepare_stage(root, 'judge', public,
        inputs={'capture': capture, 'private': private_case}, active_seconds=seconds, factory=factory,setup_seconds=setup_seconds)
    report = {'role': 'judge', 'setup': setup, 'status': 'infrastructure_failed'}
    timer = None
    try:
        argv = ['/opt/blender/blender', '--background', '--factory-startup', '--disable-autoexec',
                '--python-exit-code', '2', '--python-expr', "import sys; sys.path.insert(0,'/public/interface'); sys.path.insert(0,'/stage/runtime')",
                '--python', '/stage/runtime/evaluation.py', '--',
                '--case', '/stage/private', '--capture', '/stage/capture/capture.json',
                '--output', '/work/results', '--device', 'CUDA', '--lpips-weights', '/stage/runtime/lpips_alex_v01.npz']
        result, timer = await run_active(backend, argv, seconds)
        report['execution'] = result
        report['final_resources'] = await final_resources(backend)
        if result.get('cleanup_confirmed') is not True:
            raise RuntimeError('judge cleanup unconfirmed')
        if result.get('exit_code') == 0:
            started = time.monotonic()
            report['results'] = await asyncio.wait_for(
                backend.collect_directory(root / 'results', source='results', compressed=True), 600)
            report['transfer_seconds'] = time.monotonic() - started
            path = root / 'results/report.json'
            if path.stat().st_size > 65536:
                raise RuntimeError('judge report exceeds response cap')
            report['scores'] = json.loads(path.read_bytes())
            report['status'] = 'evaluated'
            report['submission_valid'] = report['scores'].get('status') == 'scored'
        else:
            report.update(stage_failure(result, setup, report['final_resources']))
    finally:
        cleanup_started = time.monotonic()
        try:
            if backend.clean:
                try:report['logs']=await asyncio.wait_for(backend.collect_development_records(root/'logs'),600)
                except Exception as exc:
                    report.update(status='infrastructure_failed',log_collection_error=type(exc).__name__)
        finally:
            report['cleanup_confirmed'] = await backend.close()
        if timer:
            timer.cleaned()
            report['timing'] = timer.report()
            report['timing'].update(setup_seconds=setup.get('setup_seconds'),
                post_active_seconds=report['timing']['cleanup_seconds'],
                cleanup_seconds=time.monotonic()-cleanup_started,
                active_accounting='Includes task-process startup, execution RPC and inner process cleanup.')
        if not report['cleanup_confirmed']:
            report['status'] = 'infrastructure_failed'
        (root / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def private_reference_bundle(case, output):
    """Exact judge-only data allowlist; no .blend, source Python or EXR files."""
    reference = Path(case) / 'private/reference'
    names = ['capture.json', 'cameras.json']
    for index in range(6):
        names.extend(f'image_{index:02d}.{suffix}' for suffix in ('depth.f32', 'labels.u16'))
        names.append(f'captured_image_{index:02d}.png')
        names.extend(f'hidden_{index:02d}.{suffix}'
                     for suffix in ('png', 'depth.f32', 'labels.u16', 'supported.u8'))
    files={name:(reference/name).read_bytes() for name in names}
    from caesrbench.tasks.c1_scoring import from_case
    if from_case(case,'D1.1') is not None:
        files['category_scoring.json']=(Path(case)/'private/category_scoring.json').read_bytes()
    return write_bundle(output,files)


async def qualification(args):
    root = Path(args.output) / uuid.uuid4().hex
    root.mkdir(parents=True, mode=0o700)
    public = public_files(args.case)
    source = Path(args.submission) if args.submission else None
    if args.repackage_authored_oracle:
        # A new copy preserves the historical oracle package and manifest.
        from caesrbench.tasks.d1_1_primitive_scene.blender_submission import seal_package
        from caesrbench.runtime.artifact_transport import snapshot
        snapshot(source, root / 'source')
        source = root / 'source'
        seal_package(source)
    result = {'benchmark_eligible': False, 'scope': 'maintainer stage qualification'}
    try:
        if args.capture:
            private = private_reference_bundle(args.case, root / 'private-reference')
            result['judge'] = await judge_capture(root / 'judge', Path(args.capture), private, public)
        else:
            result['build'] = await build_submission(root / 'build', source, public)
        if result.get('build', {}).get('status') == 'built' and not args.build_only:
            private = private_reference_bundle(args.case, root / 'private-reference')
            result['judge'] = await judge_capture(root / 'judge', root / 'build/capture', private, public)
    except Exception as exc:
        result['error_type'] = type(exc).__name__
        result['error'] = str(exc)[:2000]
    (root / 'report.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'archive': str(root), 'build': result.get('build', {}).get('status'),
                      'judge': result.get('judge', {}).get('status'), 'error_type': result.get('error_type')}))
    passed = (result.get('judge', {}).get('status') == 'evaluated' if not args.build_only
              else result.get('build', {}).get('status') == 'built')
    return 0 if passed else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--case', required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--submission')
    source.add_argument('--capture', help='Maintainer capture qualification without an untrusted build')
    parser.add_argument('--output', default='artifacts/d1_1/stage-qualification')
    parser.add_argument('--build-only', action='store_true')
    parser.add_argument('--repackage-authored-oracle', action='store_true',
                        help='Repackage a new copy of a maintainer-owned historical oracle')
    args = parser.parse_args()
    if not args.execute:
        parser.error('--execute is required to allocate owned high-priority pods')
    if args.capture and (args.build_only or args.repackage_authored_oracle):
        parser.error('capture qualification cannot request source building/repackaging')
    return asyncio.run(qualification(args))


if __name__ == '__main__':
    raise SystemExit(main())

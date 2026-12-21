"""Large-scene budgets must agree at provisioning, package and render boundaries."""
import json
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from caesrbench.runtime.d1_profiles import stage_allocation, profile_id
from caesrbench.runtime.d1_stages import install_interface, runtime_files
from caesrbench.runtime.d1_submission import inspect_package, worker_validator
from caesrbench.domains.mesh_renderer import configure_cuda_devices


@pytest.mark.parametrize('task,judge_seconds', [('D1.3',2400),('D1.5',5400)])
def test_large_scene_resources_are_consistent(task,judge_seconds,tmp_path):
    install_interface(tmp_path,task)
    budget=json.loads((tmp_path/'budget.json').read_text())
    assert budget['source_bytes']==4*1024**3
    assert budget['capture_bytes']==16*1024**3
    for role,seconds in [('development',6000),('judge',judge_seconds)]:
        a=stage_allocation(task,role);p=a.execution
        assert (p.cpu_cores,p.memory_mib,p.gpu_count)==(16,131072,2)
        assert a.active_seconds==seconds and a.snapshot_bytes==(4*1024**3 if role=='development' else 16*1024**3)
        assert budget['stages'][role]['execution']==p.to_dict()
        assert budget['stages'][role]['active_seconds']==seconds
        assert p.command_wall_seconds==seconds
        warmup=runtime_files(task,role)['warmup_blender.py'].decode()
        assert warmup.startswith('EXPECTED_GPU_COUNT=2\nEXPECTED_CPU_THREADS=16\n')
        compile(warmup,'warmup','exec')
    prep=stage_allocation(task,'build')
    assert (prep.execution.cpu_cores,prep.execution.memory_mib,prep.execution.gpu_count)==(4,32768 if task=='D1.3' else 65536,1)
    assert prep.active_seconds==300 and prep.snapshot_bytes==16*1024**3
    assert runtime_files(task,'build')['warmup_blender.py'].startswith(b'EXPECTED_GPU_COUNT=1\nEXPECTED_CPU_THREADS=4\n')
    with patch('caesrbench.runtime.d1_submission._inspect',return_value={}) as inspect:
        inspect_package(tmp_path,task)
        assert inspect.call_args.kwargs['package_bytes']==4*1024**3
    assert b'package_bytes=4294967296' in worker_validator(task)
    assert profile_id(task).endswith('-resources')


@pytest.mark.parametrize('task',['D1.2','D1.4'])
def test_other_tasks_keep_allocations(task):
    for role,cpu,seconds in [('development',8,6000),('build',4,300),('judge',4,1200)]:
        a=stage_allocation(task,role)
        assert (a.execution.cpu_cores,a.execution.memory_mib,a.execution.gpu_count)==(cpu,32768,1)
        assert a.active_seconds==seconds and a.snapshot_bytes==(512*1024**2 if role=='development' else 16*1024**3)


@pytest.mark.parametrize('task',['D1.3','D1.5'])
def test_judge_launchers_use_sixteen_threads(task):
    from caesrbench.runtime.d1_3_evaluation import phase_runtime as indoor
    from caesrbench.runtime.d1_5_evaluation import phase_runtime as outdoor
    for phase in ['inspect','render','align','score']:
        code=(indoor if task=='D1.3' else outdoor)(phase)['native_phase.py'].decode()
        assert "os.environ[key]='16'" in code
        if phase in ('inspect','render'):
            assert "'-t','16'" in code
        compile(code,'native_phase','exec')


@pytest.mark.parametrize('count',[1,2])
def test_cuda_enables_every_allocated_device_and_disables_cpu(count):
    devices=[SimpleNamespace(type='CUDA',use=False) for _ in range(count)]+[SimpleNamespace(type='CPU',use=True)]
    prefs=SimpleNamespace(devices=devices,get_devices=lambda:None,compute_device_type='')
    bpy=SimpleNamespace(context=SimpleNamespace(preferences=SimpleNamespace(addons={'cycles':SimpleNamespace(preferences=prefs)})))
    with patch.dict('sys.modules',{'bpy':bpy}):
        configure_cuda_devices(count)
        assert all(d.use for d in devices[:-1]) and not devices[-1].use
        with pytest.raises(ValueError,match='exactly'):
            configure_cuda_devices(3-count)


def test_d13_capture_and_numeric_caps_match():
    from caesrbench.domains.d13_native_scene import PACKAGE_BYTES
    from caesrbench.tasks.d1_3_rigid_objects.numeric_geometry import MAX_BYTES
    assert PACKAGE_BYTES==4*1024**3
    assert MAX_BYTES==16*1024**3


def test_d13_large_package_and_capture_cross_old_limit_but_reject_new_overflow(tmp_path):
    from d1_blend_fixtures import write_scene_package
    from caesrbench.domains.d13_native_scene import read_capture, VERSION
    package=tmp_path/'package';package.mkdir();write_scene_package(package)
    (package/'summary.md').write_text('Byte-boundary fixture; not a renderable scene.')
    with (package/'scene.blend').open('r+b') as stream:
        stream.truncate(513*1024**2)
    accepted=inspect_package(package,'D1.3',require_manifest=False)
    assert accepted['total_bytes']>512*1024**2
    with pytest.raises(ValueError,match='aggregate'):
        inspect_package(package,'D1.2',require_manifest=False)
    envelope=package/'capture.json'
    envelope.write_text(json.dumps(dict(version=VERSION,scene='scene.blend',
        sha256=accepted['files']['scene.blend'],bytes=(package/'scene.blend').stat().st_size,cameras=[])))
    assert read_capture(envelope,{})['bytes']==513*1024**2
    oversized=tmp_path/'oversized';oversized.mkdir()
    with (oversized/'scene.blend').open('wb') as stream:
        stream.truncate(4*1024**3+1)
    with pytest.raises(ValueError,match='aggregate'):
        inspect_package(oversized,'D1.3',require_manifest=False)

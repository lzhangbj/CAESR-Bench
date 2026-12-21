"""D54 trusted judge publication on one ordinary16CPU/32GiB allocation."""
import json
from pathlib import Path

from .c2_cpu_install import move_verified,inventory
from .d54_native_install import install
from .d54_judge_worker import validate_config


def publish_runtime(stage,receipt_sha256,seconds,*,runtime=Path('/runtime')):
    runtime=Path(runtime)
    if any(p.is_symlink() for p in (runtime,*runtime.parents)):
        raise ValueError('Linked D54 judge runtime namespace')
    for name in ('execution-only','judge-original'):
        (runtime/name).mkdir(parents=True,exist_ok=False)
    result=install(stage,receipt_sha256,seconds=seconds,learner_target=runtime/'execution-only',support_target=runtime/'judge-original')
    # Same-volume renames: preserve the independently copied original bytes.
    for name,target in (('python','rootfs'),('dependencies','dependencies')):
        destination=runtime/target
        if destination.exists() or destination.is_symlink():raise ValueError('D54 judge runtime target is not fresh')
        (runtime/'judge-original'/name).rename(destination)
    return dict(result,judge_python_root=str(runtime/'rootfs'),judge_dependencies=str(runtime/'dependencies'),
        numerical_bytes_modified=False,unused_execution_runtime_guest_mounted=False)


def publish_inputs(config,files,profile,*,base=Path('/workspace/session'),runtime=Path('/runtime')):
    base=Path(base);runtime=Path(runtime);validate_config(config,profile)
    if any(p.is_symlink() for root in (base,runtime) for p in (root,*root.parents)):
        raise ValueError('Linked D54 judge control namespace')
    expected=set(config['mounts'])
    if expected!={'/package','/upstream','/dependencies','/opt/vendor'}:raise ValueError('D54 judge mount inventory changed')
    if any(not name.startswith(('package/','upstream/')) for name in files):
        raise ValueError('D54 judge cannot receive accepted/submission aliases')
    result=move_verified(base/'work/input-staging',base/'inputs',files)
    rootfs=runtime/'rootfs'
    for path in ('work','tmp','proc','probe','package','upstream','dependencies','opt/vendor'):
        (rootfs/path).mkdir(parents=True,exist_ok=True)
    for path in ('package','upstream'):(base/'inputs'/path).mkdir(exist_ok=True)
    for path in ('dependencies','controller'):
        if not (runtime/path).is_dir():raise ValueError('D54 exact judge dependency/controller closure missing')
    (base/'work/output').mkdir(exist_ok=False)
    output=rootfs/'output'
    if output.exists() or output.is_symlink():raise ValueError('D54 original output alias is not fresh')
    output.symlink_to('/work/output',target_is_directory=True)
    with (base/'d54-judge.json').open('x') as stream:json.dump(config,stream)
    return dict(immutable_publication=result,output_alias='/output -> /work/output',
        original_argv_unchanged=True,submission_mounted=False,activity_started=False)

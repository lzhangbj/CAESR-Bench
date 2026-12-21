"""Build new public candidates from verified frozen inputs, without promotion."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[4]
SPEC = ROOT / 'doc/release/task_spec'


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(root):
    root = Path(root)
    result = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ValueError(f'Linked public path: {path}')
        if path.is_file():
            result[str(path.relative_to(root))] = digest(path)
    return result


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def frozen_public(task):
    """Verify input bytes only; old controller admission is a separate question."""
    if task == 'D5.2':
        binding = json.loads((SPEC / task / 'CURRENT_PUBLIC_PACKAGE.json').read_text())
        public = ROOT / binding['public_package']
        expected = json.loads((ROOT / binding['manifest']).read_text())
    elif task == 'D5.3':
        base = ROOT / 'artifacts/d5_3/delivery_20261023_v2'
        public = base / 'bundle/public'
        manifest = json.loads((base / 'bundle_manifest.json').read_text())
        expected = {name.removeprefix('public/'): value for name, value in manifest.items()
                    if name.startswith('public/')}
    elif task == 'D5.4':
        base = ROOT / 'artifacts/d5_4/pilot_20261022_r1'
        public = base / 'public'
        expected = json.loads((base / 'public_manifest.json').read_text())
    elif task == 'D5.5':
        binding = json.loads((SPEC / task / 'CURRENT_PUBLIC_PACKAGE.json').read_text())
        public = ROOT / binding['public']
        manifest_path = ROOT / binding['manifest']
        if digest(manifest_path) != binding['manifest_sha256']:
            raise ValueError('D5.5 source manifest differs from current binding')
        manifest = json.loads(manifest_path.read_text())
        expected = {name: entry['sha256'] for name, entry in manifest['public_files'].items()}
    else:
        raise ValueError('unsupported task')
    if inventory(public) != expected:
        raise ValueError(f'{task}: frozen public inventory/hash mismatch')
    return public, expected


def export_current_video_frames(public):
    """Decode existing r3 MP4s, preserving every frame and its presentation time.

    This does not render new physics, expose numeric trajectories, or relabel
    the older demos/ videos as current. The existing PNG reader is sufficient.
    """
    public = Path(public)
    videos = sorted((public / 'observations_r3').glob('*/*.mp4'))
    if not videos:
        raise ValueError('no authorized r3 videos')
    output = public / 'video_frames'
    output.mkdir(exist_ok=False)
    index = []
    for video in videos:
        probe = subprocess.run(
            ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames',
             '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(video)],
            check=True, capture_output=True, text=True, timeout=30)
        frames = json.loads(probe.stdout)['frames']
        times = [float(frame['best_effort_timestamp_time']) for frame in frames]
        if not times or any(not (0 <= t <= 6.000001) for t in times):
            raise ValueError('unexpected public video times')
        if any(b <= a for a, b in zip(times, times[1:])):
            raise ValueError('non-monotone public video times')
        case, view = video.parent.name, video.stem
        dest = output / case / view
        dest.mkdir(parents=True)
        subprocess.run(
            ['ffmpeg', '-nostdin', '-v', 'error', '-i', str(video), '-map', '0:v:0',
             '-vsync', '0', '-threads', '1', '-start_number', '0',
             str(dest / '%06d.png')], check=True, capture_output=True, timeout=120)
        images = sorted(dest.glob('*.png'))
        if len(images) != len(times):
            raise ValueError('decoded video frame count mismatch')
        index.append(dict(case=case, view=view, version='r3', reference_dt_s=0.00025,
                          source=str(video.relative_to(public)), source_sha256=digest(video),
                          frames=[dict(frame=i, time_s=t, path=str(image.relative_to(public)))
                                  for i, (t, image) in enumerate(zip(times, images))]))
    write_json(output / 'index.json', dict(
        provenance='Decoded existing observations_r3 MP4s; no new simulation or rendering.',
        historical_videos='demos/ retains historical 2 ms observations, not r3.',
        videos=index))
    return index


def revise_public(task, public):
    """Apply only the explicit task-specific contract fixes to a fresh copy."""
    public = Path(public)
    if task == 'D5.2':
        shutil.copyfile(SPEC / task / 'TASK.md', public / 'TASK.md')
        shutil.copyfile(ROOT/'scripts/d5_2/metric.py',public/'sdk/metric.py')
        shutil.copyfile(ROOT/'src/caesrbench/tasks/c2_common/evaluation_support.py',public/'sdk/evaluation_support.py')
    elif task == 'D5.3':
        shutil.copyfile(ROOT / 'scripts/d5_3_release/check_output.py', public / 'check_output.py')
        shutil.copyfile(ROOT / 'src/caesrbench/tasks/d5_3_chain/validation.py',
                        public / 'support/validation.py')
        shutil.copyfile(ROOT/'src/caesrbench/tasks/d5_3_chain/output_io.py',public/'support/output_io.py')
        shutil.copyfile(ROOT/'src/caesrbench/tasks/c2_common/evaluation_support.py',public/'support/evaluation_support.py')
        sdk = public / 'SDK.md'
        text = sdk.read_text()
        old = '- 当前局部验证单 worker 超时 240 秒，12 次完整 rollout；这是验证预算，不是最终 agent 提交预算。最终资源限制依据成本测量在模型实验前登记。'
        new = '- 当前开发预算最多 1200 秒、CPU-only；隔离回放每案例最多 1800 秒、16-CPU affinity。这不是 cgroup CPU 配额认证。结构检查同时验证数值绝对值不超过 1e6；通过不代表几何或运动准确。'
        if old not in text and new not in text:
            raise ValueError('unrecognized D5.3 SDK budget text')
        # This linked maintainer document is not in the public whitelist.
        text = text.replace(old, new).replace('[数据与评分契约](DATA_METRIC_CONTRACT.md)',
                                               '[公开任务说明](TASK.md)')
        sdk.write_text(text)
        task_path = public / 'TASK.md'
        text = task_path.read_text().replace('shape, timestamps and finiteness',
                                            'shape, timestamps, finiteness and the absolute numeric bound 1e6')
        text += '\nCurrent limits: 1200 seconds development, CPU-only; 1800 seconds per isolated replay with 16-CPU affinity. No new correctness feedback.\n'
        task_path.write_text(text)
    elif task == 'D5.4':
        export_current_video_frames(public)
        with (public / 'TASK.md').open('a') as stream:
            stream.write('\nCurrent r3 video frames are readable with the existing read_public PNG tool. '
                         'Read video_frames/index.json for case, view, version, frame timestamps and paths. '
                         'Only T2_replant has current full videos; other current cases retain their existing '
                         '3.5-second stills. demos/ videos remain historical 2 ms observations.\n')
    elif task == 'D5.5':
        for name in ('TASK.md', 'SDK.md', 'EVALUATION.md'):
            shutil.copyfile(SPEC / task / name, public / name)
        for name in ('component_run.py','diagnostics.py'):
            shutil.copyfile(ROOT/'scripts/d5_5_gpu_plugin'/name,public/'sdk'/name)
    else:
        raise ValueError('unsupported task')


def stage_candidate(task, out):
    source, before = frozen_public(task)
    out = Path(out).resolve()
    if out == source or source in out.parents:
        raise ValueError('candidate must be outside the frozen public package')
    out.mkdir(parents=True, exist_ok=False)
    public = out / 'public'
    # No hard links: edits to a candidate must never mutate frozen inputs.
    shutil.copytree(source, public)
    revise_public(task, public)
    after = inventory(public)
    if inventory(source) != before:
        raise ValueError('frozen input changed while preparing candidate')
    changed = sorted(name for name in before if after.get(name) != before[name])
    added = sorted(set(after) - set(before))
    allowed_changes = {'D5.2': {'TASK.md','sdk/metric.py'}, 'D5.3': {'TASK.md', 'SDK.md', 'check_output.py'},
                       'D5.4': {'TASK.md'}, 'D5.5': {'TASK.md', 'SDK.md', 'EVALUATION.md','sdk/component_run.py'}}[task]
    if not set(changed) <= allowed_changes or set(before) - set(after):
        raise ValueError('unexpected public changes')
    if any(not (task == 'D5.3' and name in ('support/validation.py','support/output_io.py','support/evaluation_support.py')) and
           not (task == 'D5.2' and name == 'sdk/evaluation_support.py') and
           not (task == 'D5.5' and name == 'sdk/diagnostics.py') and
           not (task == 'D5.4' and name.startswith('video_frames/')) for name in added):
        raise ValueError('unexpected public additions')
    write_json(out / 'public_manifest.json', after)
    receipt = dict(task=task, source=str(source.relative_to(ROOT)), source_public_sha256=before,
                   changed=changed, added=added, frozen_source_unchanged=True,
                   qualification_inherited=False, status='maintenance_candidate',
                   model_calls=0, gpu_allocations=0,
                   metric_version='d5.5-observation-v0.3' if task == 'D5.5' else 'unchanged')
    write_json(out / 'candidate.json', receipt)
    return receipt

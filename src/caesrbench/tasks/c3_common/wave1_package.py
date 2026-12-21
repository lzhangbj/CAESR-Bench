"""Public package builder for the wave-1 tasks (interface v2). Everything written here is agent-visible.

Layout of <dest>/:
  TASK.md INTERFACE.md EVALUATION.md      canonical docs from doc/release/task_spec/<task>/
  task.json goal.json budget.json         identity, goal text, draft budgets
  interface.json                          InterfaceSpec (actions, instruments, cameras, rates)
  scene.json                       task public_spec(): mechanics, fixtures, materials, sub-goals, scoring
  robot_model.json camera_calibration.json  task-owned kinematic description or effective model export, plus declared camera calibration
  cases/<name>.json                       D9 development case files (held-out cases are never packaged)
  c3_transport.py c3_rpc.py c3_interface.py c3_client.py sdk_example.py   public SDK
  <camera>_initial.png [<camera>_initial_depth_m.npy] initial_instruments.json  initial sensors from the renderer (depth only for cameras that declare it)
  manifest.json                           sha256 per file

A forbidden-content check refuses private material (witness actions, reviewer camera,
private descriptions) before the manifest is written.
"""
import hashlib
import json
import shutil
from pathlib import Path

import numpy as np

from . import wave1_profiles
from .public_model import export_cameras, export_model

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
SDK_FILES = {'c3_transport.py': HERE / 'transport.py', 'c3_rpc.py': HERE / 'tools.py',
             'c3_interface.py': HERE / 'interface_spec.py', 'c3_client.py': HERE / 'public_client_v2.py'}
DOCS = ('TASK.md', 'INTERFACE.md', 'EVALUATION.md')
FORBIDDEN_NAMES = ('witness', 'review', 'private', 'heldout', 'held_out', 'solver', 'trace')
FORBIDDEN_TEXT = ('wheel_slip_private', 'private_description', 'ball_in_tray', 'block_pose(')

GOALS = {
    'D9.3': 'Approach the selected moving spacecraft docking port with finite thruster pulses, physically capture and lock, and hold a stable connection for the final 2 seconds. Submit one reusable policy.',
    'D9.1': 'Reorient the marked rounded cuboid with a single fixed-palm right hand and hold the supplied target for 2 s; submit one reusable policy.',
    'D8.4': 'Install the beam on the matching marked supports, leave it quiet and independently supported, and detach and clear the hook. Development reset is allowed; submit a fixed action sequence for fresh replay.',
    'D8.2': 'Lift the 4 kg box from the low platform, place it entirely behind the shelf lip, withdraw both hands and finish in a stable stance. No walking, throwing or climbing. Robot contact with fixed fixtures is permitted. Develop with resets; submit one fixed action sequence for independent replay.',
    'D8.3': 'Land the engine-out aircraft in the marked touchdown zone, maintain a legal landing and stop inside the runway. Develop with resets; submit one fixed action sequence for fresh replay.',
    'D7.4': 'Place the complete bases of T1, T2 and T3 inside their matching visible docks without touching lines, release and hold the equipment quiet for 2 s. No robot parking or stopping requirement. Success ends automatically; no reset.',
    'D7.5': 'Send the whole ball through holes 1, 2, 3 from front to back in order, using any robot-controlled technique. Each hole earns checkpoint credit; pursue full success with fewer actions. Success ends automatically. Ball-only refresh retains robot state, earned credit and cumulative actions. No reset.',
    'D7.2': 'Get up from the fixed prone posture and stand stably on both feet for 2 s at finish. Body support is allowed while rising, and falls may be recovered from. No walking or heading goal. One continuing episode; no reset; step-by-step actions are sufficient.',
    'D7.3': 'Recover the articulated B-double using legal driving controls, reverse the rear trailer into the marked bay, '
            'align at its stop position, keep both trailers fully inside the lane and stop the whole combination. '
            'One continuing episode without reset or rollback; success ends automatically; finish is optional early stopping. No demonstrations are supplied.',
    'D8.5': 'Drive the mobile manipulator through the two-door vestibule: open the pull door (press its lever, pull, pass), let it '
            'close behind you so the interlock releases the push door, open the push door with its bar and stop in the goal strip '
            'beyond it with both doors closed and the arm stowed. Develop with resets; submit one fixed action sequence that is '
            'replayed from reset.',
    'D9.5': 'Drive the tracked robot from the start to the marked goal region at the end of the course, over the stairs, gaps, '
            'rubble and ramps the case holds, and stop there on its tracks with the flippers stowed, on every case of the '
            'published family. Develop on the three development cases; submit one policy that runs unchanged on the development '
            'cases and the held-out cases.',
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def build_public(dest, profile, *, renderer='blender', docs_root=None, write_initial=True, active_stage_seconds=None, feedback_config=None):
    dest = Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError('destination must be empty: %s' % dest)
    dest.mkdir(parents=True, exist_ok=True)
    mod = wave1_profiles.task_module(profile)
    spec = mod.SPEC
    shared=wave1_profiles.shared_d9(profile)
    shared_d8=wave1_profiles.shared_d8(profile)
    online_checkpoints=wave1_profiles.online_checkpoints(profile)
    if shared or shared_d8 or online_checkpoints:
        if online_checkpoints:FeedbackConfig=mod.FeedbackConfig
        else:
            from .d9_feedback import FeedbackConfig
        visibility=FeedbackConfig.parse(feedback_config).to_dict()
        (dest/'feedback.json').write_text(json.dumps(visibility,indent=2)+'\n')
    elif feedback_config is not None:raise ValueError('Feedback switches require a shared D8/D9 profile')
    task_id = spec.task_id
    mode = wave1_profiles.mode(profile)
    docs_root = Path(docs_root or getattr(mod, 'PUBLIC_DOCS_ROOT', REPO / 'doc' / 'release' / 'task_spec' / task_id))
    for name in DOCS:
        src = docs_root / name
        if not src.exists():
            raise FileNotFoundError('missing canonical doc %s' % src)
        shutil.copy(src, dest / name)
    for name, source in getattr(mod, 'PUBLIC_FILES', {}).items():
        if Path(name).name != name:
            raise ValueError('Public attachment must be a basename')
        shutil.copyfile(source, dest / name)
    # Explicit task-owned nested assets (e.g. the agent's own robot meshes).
    # Never recursively copy a task asset directory: it can contain private data.
    for name, source in getattr(mod, 'PUBLIC_ASSET_FILES', {}).items():
        relative = Path(name)
        target = dest / relative
        if relative.is_absolute() or '..' in relative.parts or not relative.parts:
            raise ValueError('Invalid public asset path: %s' % name)
        if target.exists() or not target.resolve().is_relative_to(dest.resolve()):
            raise ValueError('Public asset destination collision: %s' % name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    if shared:
        from .d9_shared import instructions
        (dest/'AGENT_INSTRUCTIONS.md').write_text(instructions(mod,visibility)+'\n')
        with (dest/'INTERFACE.md').open('a') as stream:stream.write('\nActual run feedback configuration: `'+json.dumps(visibility)+'`.\n')
    if shared_d8:
        from .d8_shared import instructions
        (dest/'AGENT_INSTRUCTIONS.md').write_text(instructions(mod)+'\n')
        with (dest/'INTERFACE.md').open('a') as stream:stream.write('\nActual run feedback configuration: `'+json.dumps(visibility)+'`.\n')
    if online_checkpoints:
        (dest/'AGENT_INSTRUCTIONS.md').write_text(mod.AGENT_INSTRUCTIONS+'\n')
        with (dest/'INTERFACE.md').open('a') as stream:stream.write('\nActual run feedback configuration: `'+json.dumps(visibility)+'`.\n')
    if wave1_profiles.automatic_online_end(profile) and not online_checkpoints:
        (dest/'AGENT_INSTRUCTIONS.md').write_text(mod.AGENT_INSTRUCTIONS+'\n')
    from .effective_contract import resolve, instructions
    with (dest/"AGENT_INSTRUCTIONS.md").open("a") as stream:stream.write("\n"+instructions(profile)+"\n")
    contract = resolve(profile)
    (dest / "contract.json").write_text(json.dumps({**contract.public(), "contract_sha256": contract.digest}, indent=2) + "\n")
    public = mod.public_spec()
    (dest / 'interface.json').write_text(spec.to_json())
    (dest / 'scene.json').write_text(json.dumps(public, indent=2) + '\n')
    (dest / 'task.json').write_text(json.dumps({
        'schema_version': 'c3-task-v2', 'task_id': task_id, 'profile': profile, 'mode': mode,
        'protocol_version': contract.protocol_version, 'contract_sha256': contract.digest,
        **({'content_version': mod.CONTENT_VERSION} if hasattr(mod, 'CONTENT_VERSION') else {}),
        'dimension': {'online': 'D7 online solving', 'offline': 'D8 offline solving', 'policy': 'D9 reusable policy'}[mode],
        'control_dt_s': spec.control_dt_s, 'scoring': {'contract': 'EVALUATION.md', **public['scoring']},
        'sdk': {'client': 'c3_client.py', 'rpc': 'c3_rpc.py', 'interface': 'c3_interface.py', 'example': 'sdk_example.py', 'revision': 'v2'},
        'renderer': 'Blender 4.5.3 LTS EEVEE (agent cameras)' + (', depth from the Z pass' if any(c.depth for c in spec.cameras) else ', RGB only (no depth channel)'),
        'information_boundary': getattr(mod,'INFORMATION_BOUNDARY','own-body instruments and declared cameras only; external object state is sensed, never supplied'),
    }, indent=2) + '\n')
    (dest / 'goal.json').write_text(json.dumps({
        'schema_version': 'c3-goal-v2', 'task_id': task_id, 'goal': mod.PUBLIC_GOAL if hasattr(mod, 'PUBLIC_GOAL') else GOALS[task_id],
        'subgoals': public['subgoals'], 'terminal_conditions': public.get('terminal_conditions', []),
        'scoring': {'contract': 'EVALUATION.md', **public['scoring']},
    }, indent=2) + '\n')
    budget = wave1_profiles.budget_metadata(profile)
    if active_stage_seconds is not None:
        if type(active_stage_seconds) is not int or active_stage_seconds < 1:
            raise ValueError('Positive integer probe budget required')
        budget['default_active_stage_seconds'] = budget['active_stage_seconds']
        budget['active_stage_seconds'] = active_stage_seconds
        budget['status'] = 'explicit-development-probe-budget'
    (dest / 'budget.json').write_text(json.dumps(budget, indent=2) + '\n')
    for name, src in SDK_FILES.items():
        shutil.copy(src, dest / name)
    if hasattr(mod,'PUBLIC_CLIENT_FILE'):
        with (dest/'c3_client.py').open('a') as f:f.write('\n'+mod.PUBLIC_CLIENT_FILE.read_text())
    if shared and visibility['allow_rewind']:
        with (dest/'c3_client.py').open('a') as f:f.write("\ndef _rewind(self,n):return self.rpc.call('rewind',n=n)\nClient.rewind=_rewind\n")
    if shared_d8 and not visibility['allow_rewind']:
        with (dest/'c3_client.py').open('a') as f:f.write("\nif hasattr(Client,'rewind'): delattr(Client,'rewind')\n")
    (dest / 'sdk_example.py').write_text(_sdk_example(mod, mode))
    # effective model exports and initial sensors
    world = mod.World(renderer=renderer if write_initial else None)
    try:
        robot = mod.public_robot_model() if hasattr(mod, 'public_robot_model') else export_model(world.model, mod.PUBLIC_BODIES, mod.PUBLIC_WORLD_GEOMS)
        (dest / 'robot_model.json').write_text(json.dumps(robot, indent=1) + '\n')
        (dest / 'camera_calibration.json').write_text(json.dumps((mod.public_camera_calibration() if hasattr(mod, 'public_camera_calibration') else export_cameras(world.model, world.data, spec,
            include_world_pose=not getattr(mod,'REDACT_ROOT_POSE',False))), indent=2) + '\n')
        if mode == 'policy':
            (dest / 'cases').mkdir()
            for name in public['family']['development_cases']:
                world.select_case(name)
                (dest / 'cases' / (name + '.json')).write_text(json.dumps(world.public_case(), indent=2) + '\n')
            world.select_case(public['family']['development_cases'][0])
            shutil.copy(HERE / 'policy_sdk_v2.py', dest / 'c3_policy_sdk.py')
            (dest / 'policy_template.py').write_text(getattr(mod, 'POLICY_TEMPLATE', None) or _policy_template(mod))
            (dest / 'submission_example.json').write_text(json.dumps({'schema_version': 'c3-policy-v2', 'profile': mod.PROFILE,
                                                                       'command': ['python3', '/submission/policy.py']}, indent=2) + '\n')
        if write_initial:
            from PIL import Image
            obs = world.observe()
            instruments = {f.name: obs[f.name] for f in spec.instruments}
            (dest / 'initial_instruments.json').write_text(json.dumps(instruments, indent=1) + '\n')
            for name, frame in obs['cameras'].items():
                Image.fromarray(frame['rgb']).save(dest / (name + '_initial.png'))
                if 'depth_m' in frame:
                    np.save(dest / (name + '_initial_depth_m.npy'), frame['depth_m'], allow_pickle=False)
    finally:
        world.close()
    check_public(dest)
    files = sorted(p for p in dest.rglob('*') if p.is_file() and p.name != 'manifest.json')
    manifest = {'schema_version': 'c3-public-package-v2', 'task_id': task_id, 'profile': profile,
                'files': {str(p.relative_to(dest)): sha256(p) for p in files}}
    (dest / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n')
    return manifest


def check_public(dest):
    """Refuse private material by name and by content marker."""
    dest = Path(dest)
    for p in dest.rglob('*'):
        if not p.is_file():
            continue
        low = p.name.lower()
        if any(k in low for k in FORBIDDEN_NAMES):
            raise ValueError('forbidden public file name: %s' % p)
        if p.suffix in ('.py', '.json', '.md'):
            from .scoring_disclosure import audit_public_file
            audit_public_file(p)
            text = p.read_text(errors='replace')
            for marker in FORBIDDEN_TEXT:
                if marker in text:
                    raise ValueError('private marker %r in public file %s' % (marker, p))
    return True


def verify_manifest(dest):
    dest = Path(dest)
    manifest = json.loads((dest / 'manifest.json').read_text())
    for rel, digest in manifest['files'].items():
        if sha256(dest / rel) != digest:
            raise ValueError('manifest mismatch: ' + rel)
    extra = {str(p.relative_to(dest)) for p in dest.rglob('*') if p.is_file()} - set(manifest['files']) - {'manifest.json'}
    if extra:
        raise ValueError('files not in manifest: %s' % sorted(extra))
    return manifest


def _sdk_example(mod, mode):
    if hasattr(mod, 'PUBLIC_SDK_EXAMPLE_FILE'):
        return mod.PUBLIC_SDK_EXAMPLE_FILE.read_text()
    spec = mod.SPEC
    first = spec.actions[0]
    zero = {a.name: [a.allowed_values[0] if a.allowed_values is not None else round((lo + hi) / 2, 4)
                     for lo, hi in zip(a.low, a.high)] for a in spec.actions}
    spec.validate_action(zero)
    lines = [
        '"""Observe-only smoke script for %s (%s). Run inside the agent sandbox with /public on PYTHONPATH."""' % (spec.task_id, mode),
        'import json',
        'from c3_client import Client, observation_from, rgbd',
        '',
        'client = Client()',
        'obs = observation_from(client.observe())',
        'print("tick", obs["tick"], "time_s", obs["time_s"])',
        'for name in %r:' % [f.name for f in spec.instruments],
        '    print(name, obs[name])',
        'for cam in %r:' % [c.name for c in spec.cameras],
        '    rgb, depth = rgbd(obs, cam, client.spec)',
        '    print(cam, rgb.shape, None if depth is None else depth.shape, "frame tick", obs["cameras"][cam]["tick"], "fresh", obs["cameras"][cam]["fresh"])',
        'print("budget", json.dumps(obs["budget"]))',
        '# A locally validated example action (not sent):',
        'print(client.action(**%r))' % zero,
        f'# Sending actions: client.step(action) or client.execute([a1, a2, ...]) (1-{spec.batch_max_actions} per batch).',
    ]
    if not any(c.depth for c in spec.cameras):
        lines[2] = 'from c3_client import Client, observation_from'
        lines[10:12] = ['    rgb = obs["cameras"][cam]["rgb"]', '    print(cam, rgb.shape, "RGB only", "frame tick", obs["cameras"][cam]["tick"])']
    if getattr(mod,'DEVELOPMENT_WALL_ONLY',False) and mode=='offline':
        lines.extend(['print(client.get_time())', '# client.rewind(n) restores n completed actions; reset restores the unique initial state.', '# plan = client.export_actions(); save it with submission.json, public_check, then explicitly submit.', '# Submission validation errors can be corrected before deadline; no automatic submission.'])
    if getattr(mod,'ONLINE_CHECKPOINT_PROTOCOL',False):
        lines = [line for line in lines if 'obs["budget"]' not in line]
        lines.extend(['print(client.get_time())', '# Full success stops automatically. finish() is only an optional early stop.'])
    elif mode == 'online':
        lines.append('# D7: the episode is irrevocable; client.finish() ends it and returns the terminal result.')
    elif mode == 'offline':
        lines.append('# D8: client.reset() starts a development trial; client.export_actions() returns executed rows for the submission.')
    else:
        lines.append('# D9: client.reset(case="dev_1") selects a development case; the submission is policy.py (see INTERFACE.md).')
    return '\n'.join(lines) + '\n'


def _policy_template(mod):
    import importlib
    try:
        return importlib.import_module(mod.__name__.rsplit('.', 1)[0] + '.policy_eval').POLICY_TEMPLATE
    except (ImportError, AttributeError):
        raise FileNotFoundError('no policy template for ' + mod.TASK_ID)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description='Build a wave-1 public package')
    ap.add_argument('--profile', required=True, choices=sorted(wave1_profiles.PROFILES))
    ap.add_argument('--dest', required=True)
    ap.add_argument('--renderer', default='blender', choices=['blender', 'mujoco'])
    ap.add_argument('--feedback-config', type=Path, help='Shared D9 fixed run switches as a JSON object')
    a = ap.parse_args(argv)
    m = build_public(a.dest, a.profile, renderer=a.renderer, feedback_config=json.loads(a.feedback_config.read_text()) if a.feedback_config else None)
    print(json.dumps({'files': len(m['files']), 'dest': a.dest}))


if __name__ == '__main__':
    main()

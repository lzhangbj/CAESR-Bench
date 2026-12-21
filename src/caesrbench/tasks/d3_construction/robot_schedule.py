"""Current G1 evaluation plan: 47 numerical states and 36 rendered images.

The exact vectors are public. This finite plan is not a whole-domain guarantee;
maintainers must source-screen every state before publishing a new case.
"""
from .evaluation_schedule import VERSION, digest, validate_schedule

REVISION = 'd3-robot-reduced-v1'
ARM_JOINTS = ('shoulder_pitch', 'shoulder_roll', 'shoulder_yaw', 'elbow',
              'wrist_roll', 'wrist_pitch', 'wrist_yaw')
LEG_JOINTS = ('hip_pitch', 'hip_roll', 'hip_yaw', 'knee', 'ankle_pitch', 'ankle_roll')
TORSO_CONTROLS = ('waist_yaw_joint', 'waist_roll_joint', 'waist_pitch_joint',
                  'root_translation_x', 'root_translation_y', 'root_translation_z',
                  'root_rotation_x', 'root_rotation_y', 'root_rotation_z')
FULL_IDS = ('baseline', 'arms_1', 'arms_2', 'arms_3', 'legs_1', 'legs_2', 'legs_3',
            'torso_root_1', 'torso_root_2', 'combined_1', 'combined_2', 'combined_3')


def build_schedule(contract):
    """Deterministic signed excursions from defaults toward published endpoints."""
    controls = contract['controls']
    expected = {f'{side}_{joint}_joint' for side in ('left', 'right')
                for joint in ARM_JOINTS + LEG_JOINTS} | set(TORSO_CONTROLS)
    if contract['task_id'] != 'D3.3' or set(controls) != expected or not {'front', 'back', 'left'} <= {c['id'] for c in contract['cameras']}:
        raise ValueError('Reduced G1 schedule requires 35 named controls and three cameras')
    defaults = {k: v['default'] for k, v in controls.items()}

    def query(name, fractions):
        values = defaults.copy()
        for key, fraction in fractions.items():
            spec = controls[key]
            end = spec['max'] if fraction > 0 else spec['min']
            values[key] += abs(fraction) * (end - spec['default'])
        return dict(id=name, time=0., controls=values)

    # Asymmetric signs and magnitudes disambiguate swapped sides. Vary the
    # shoulder/elbow/wrist and hip/knee/ankle chains together to expose hierarchy.
    arms = []
    legs = []
    for index in range(3):
        arm = {}; leg = {}
        for side, shift in (('left', 0), ('right', 1)):
            for j, joint in enumerate(ARM_JOINTS):
                arm[f'{side}_{joint}_joint'] = (.65, -.45, .35)[(j + index + shift) % 3]
            for j, joint in enumerate(LEG_JOINTS):
                fraction = (.65, -.45, .35)[(j + index + shift) % 3]
                leg[f'{side}_{joint}_joint'] = abs(fraction) if joint == 'knee' else fraction
        arms.append(arm); legs.append(leg)
    torso = [{key: (.55 if (j + i) % 2 == 0 else -.4)
              for j, key in enumerate(TORSO_CONTROLS)} for i in range(2)]
    queries = [query('baseline', {})]
    queries += [query(f'arms_{i+1}', values) for i, values in enumerate(arms)]
    queries += [query(f'legs_{i+1}', values) for i, values in enumerate(legs)]
    queries += [query(f'torso_root_{i+1}', values) for i, values in enumerate(torso)]
    queries += [query(f'combined_{i+1}', {**arms[i], **legs[(i+1) % 3], **torso[i % 2]})
                for i in range(3)]
    # The farther endpoint gives a strong response witness, including knees
    # whose minimum equals baseline. Ties deliberately alternate sides/signs.
    for index, key in enumerate(sorted(controls)):
        spec = controls[key]
        low = spec['default'] - spec['min']; high = spec['max'] - spec['default']
        sign = 1 if high > low or high == low and index % 2 == 0 else -1
        queries.append(query('probe_' + key, {key: sign}))
    cameras = ['front', 'back', 'left']
    schedule = dict(version=VERSION, revision=REVISION, task_id='D3.3',
                    contract_sha256=digest(contract), queries=queries,
                    render_views={q['id']: cameras.copy() if q['id'] in FULL_IDS else [] for q in queries},
                    metric_groups={metric: [dict(id='full_configurations', weight=1., queries=list(FULL_IDS))]
                                   for metric in ('geometry', 'appearance', 'local_structure')})
    return validate_schedule(schedule, contract)


def reduced_schedule(schedule, contract):
    """Only the exact versioned plan replaces legacy prerequisites.

    An arbitrary sparse schedule cannot opt itself out of endpoint coverage by
    changing counts or groups. Contract and schedule remain public/hash bound.
    """
    if schedule is None or schedule.get('revision') != REVISION:
        return False
    if schedule != build_schedule(contract):
        raise ValueError('Reduced robot schedule differs from the versioned plan')
    return True

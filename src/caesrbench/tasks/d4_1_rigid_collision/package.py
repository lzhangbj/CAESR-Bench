"""Strict receipts and immutable, allowlisted snapshots for D4.1 packages."""
from pathlib import Path, PurePosixPath
import hashlib
import shutil
import stat

import numpy as np

from .state import read_json, write_json, validate_state, validate_times


class IntegrityError(RuntimeError):
    """Trusted data/runtime integrity failure; never a submission score."""


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def inventory(root):
    root = Path(root)
    result = {}
    if root.is_symlink():
        raise IntegrityError('Snapshot root may not be a symlink')
    for p in sorted(root.rglob('*')):
        mode = p.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        if not stat.S_ISREG(mode):
            raise IntegrityError('Only regular files/directories are allowed')
        result[p.relative_to(root).as_posix()] = digest(p)
    return result


def validate_receipt(root, manifest_name='manifest.json'):
    root = Path(root)
    manifest = read_json(root / manifest_name)
    expected = manifest.get('files')
    if not isinstance(expected, dict) or not expected:
        raise IntegrityError('Empty or malformed file manifest')
    for relative, sha in expected.items():
        p = PurePosixPath(relative)
        if (p.is_absolute() or '..' in p.parts or p.as_posix() != relative or
                not p.parts or not isinstance(sha, str) or len(sha) != 64):
            raise IntegrityError('Invalid manifest entry')
    actual = inventory(root)
    actual.pop(manifest_name, None)
    if actual != expected:
        raise IntegrityError('Unexpected, missing or changed package/runtime file')
    return manifest


def case_ids(manifest):
    discovered = sorted({PurePosixPath(p).parts[2] for p in manifest['files']
                         if len(PurePosixPath(p).parts) == 4 and p.startswith('private/cases/')})
    explicit = manifest.get('case_ids', discovered)
    if (not isinstance(explicit, list) or not explicit or explicit != sorted(set(explicit)) or
            explicit != discovered or len(explicit) != manifest.get('tests')):
        raise IntegrityError('Case inventory/count mismatch')
    for name in explicit:
        if not name.isascii() or len(name) != 3 or not name.isdigit():
            raise IntegrityError('Invalid case ID')
        for file in ('initial_state.json', 'actions.json', 'output_times_s.json', 'reference_states.json'):
            if f'private/cases/{name}/{file}' not in manifest['files']:
                raise IntegrityError('Incomplete case')
    return explicit


def snapshot(package, destination):
    """Copy verified bytes and verify the copy, closing check/copy races."""
    package, destination = Path(package), Path(destination)
    manifest = validate_receipt(package)
    case_ids(manifest)
    if destination.exists():
        raise FileExistsError('Snapshot destination must be new')
    destination.mkdir(parents=True)
    try:
        for relative, expected in manifest['files'].items():
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package / relative, target)
            if digest(target) != expected:
                raise IntegrityError('Source changed while snapshotting')
        write_json(destination / 'manifest.json', manifest)
        validate_receipt(destination)
    except BaseException:
        shutil.rmtree(destination)
        raise
    return manifest


def _validate_axis_initial(initial, cell):
    """Check geometric directions independently of the random sampler."""
    from .revise import CROSSING_PAIRS, SPEEDS
    speed_name, direction, spin = cell
    for index, body in enumerate(initial['bodies']):
        velocity = np.asarray(body['linear_velocity_m_s'], dtype=float)
        omega = np.asarray(body['angular_velocity_rad_s'], dtype=float)
        speed, angular_speed = np.linalg.norm(velocity), np.linalg.norm(omega)
        low, high = SPEEDS[speed_name]
        if not low-1e-12 <= speed <= high+1e-12:
            raise IntegrityError('Initial speed outside declared cell')
        if (spin == 'none' and angular_speed != 0) or (spin == 'spinning' and not 1.-1e-12 <= angular_speed <= 3.+1e-12):
            raise IntegrityError('Initial spin outside declared cell')
        heading = velocity/speed
        if direction == 'downward':
            if -heading[2] < np.cos(np.deg2rad(15.))-1e-12:
                raise IntegrityError('Initial direction outside downward cone')
        else:
            if direction == 'inward':
                target = np.zeros(2)
            else:
                pair = next(p for p in CROSSING_PAIRS if index in p)
                target = np.mean([initial['bodies'][i]['position_m'][:2] for i in pair],axis=0)
            delta = target-np.asarray(body['position_m'][:2])
            expected_yaw = np.arctan2(delta[1],delta[0])
            yaw = np.arctan2(heading[1],heading[0])
            yaw_error = abs(np.arctan2(np.sin(yaw-expected_yaw),np.cos(yaw-expected_yaw)))
            elevation = np.arcsin(np.clip(-heading[2],-1,1))
            if yaw_error > np.deg2rad(10.)+1e-12 or not np.deg2rad(5.)-1e-12 <= elevation <= np.deg2rad(15.)+1e-12:
                raise IntegrityError('Initial direction outside declared heading/elevation')


def validate_cases(package, manifest, *, audit_pose_symmetries=False):
    """Validate every trusted input/reference before executing a submission."""
    package = Path(package)
    public = package / 'public'
    scene = read_json(public / 'scene.json')
    ids = [b['object_id'] for b in scene['bodies']]
    ranges = read_json(public / 'ranges.json')
    axis_grid = ranges.get('schema_version') == 'axis_grid_v1' or manifest.get('regime_schema') == 'axis_grid_v1'
    expected_cells = None
    if axis_grid:
        from .revise import CELLS, DEMO_IDS, ranges_card
        from .score import PoseScorer
        if ranges != ranges_card() or manifest.get('regime_schema') != 'axis_grid_v1':
            raise IntegrityError('Axis-grid declaration differs from frozen recipe')
        if manifest['demos'] != len(DEMO_IDS) or manifest['tests'] != 12 or ids != [f'body_{i:03d}' for i in range(8)]:
            raise IntegrityError('Axis grid requires four demos, twelve tests and eight ordered bodies')
        expected_cells = {f'{i:03d}':cell for i,cell in enumerate(CELLS)}
        config = read_json(public/'evaluation.json')
        try:
            PoseScorer(scene, public, config)
            if any(config.get(k) != v for k,v in dict(horizon_s=23/12,output_hz=24,timestamps_per_case=46).items()):
                raise ValueError('Incorrect temporal metric schedule')
            if audit_pose_symmetries:
                from .pose_config import build_pose_config
                audited = build_pose_config(scene,public)
                if any(config.get(k) != v for k,v in audited.items()):
                    raise ValueError('Declared metric differs from actual mesh symmetry audit')
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            raise IntegrityError('Invalid temporal-pose metric contract') from exc
    seen = set()
    fixed = None
    counts = {'demos': 0, 'cases': 0}
    observed_linear, observed_angular = [], []
    for split, directory, response in [('demos', public / 'demos', 'response_states.json'),
                                       ('cases', package / 'private/cases', 'reference_states.json')]:
        names = sorted({PurePosixPath(p).parts[2] for p in manifest['files']
                        if p.startswith('public/demos/' if split == 'demos' else 'private/cases/')})
        if axis_grid and names != (list(DEMO_IDS) if split == 'demos' else sorted(expected_cells)):
            raise IntegrityError('Axis grid split does not match the declared demo subset or full test grid')
        for name in names:
            path = directory / name
            if axis_grid:
                speed, direction, spin = expected_cells[name]
                expected_regime = dict(schema_version='axis_grid_v1',cell_id=name,speed=speed,direction=direction,spin=spin)
                if read_json(path/'regime.json') != expected_regime:
                    raise IntegrityError('Episode regime does not match declared cell')
            initial, times = read_json(path / 'initial_state.json'), read_json(path / 'output_times_s.json')
            validate_state(initial, ids, 0.)
            validate_times(times, scene['engine']['fixedTimeStep'])
            if axis_grid:
                if times != [i/24 for i in range(1,47)] or [b['object_id'] for b in initial['bodies']] != ids:
                    raise IntegrityError('Axis grid requires fixed 46 timestamps and ordered initial bodies')
                _validate_axis_initial(initial, expected_cells[name])
            if read_json(path / 'actions.json') != []:
                raise IntegrityError('D4.1 has no later actions')
            poses = [(b['object_id'], b['position_m'], b['quaternion_xyzw']) for b in initial['bodies']]
            if fixed is None:
                fixed = poses
            if poses != fixed:
                raise IntegrityError('Initial poses differ')
            # Compare numeric states, not serialization bytes: whitespace, key order,
            # int/float spelling and signed zero cannot bypass duplicate detection.
            fingerprint = tuple((b['object_id'], *b['position_m'], *b['quaternion_xyzw'],
                                 *b['linear_velocity_m_s'], *b['angular_velocity_rad_s']) for b in initial['bodies'])
            if fingerprint in seen:
                raise IntegrityError('Duplicate demo/test initial state')
            seen.add(fingerprint)
            refs = read_json(path / response)
            if not isinstance(refs, list) or len(refs) != len(times):
                raise IntegrityError('Reference length mismatch')
            for ref, time in zip(refs, times):
                validate_state(ref, ids, time)
            for body in initial['bodies']:
                observed_linear.extend(body['linear_velocity_m_s'])
                observed_angular.extend(body['angular_velocity_rad_s'])
            counts[split] += 1
    if counts != {'demos': manifest['demos'], 'cases': manifest['tests']}:
        raise IntegrityError('Split count mismatch')
    for values, key in [(observed_linear, 'linear_velocity_components_m_s'),
                        (observed_angular, 'angular_velocity_components_rad_s')]:
        low, high = ranges[key]
        if min(values) < low or max(values) > high:
            raise IntegrityError('Case outside advertised envelope')
    return dict(counts=counts, unique_initial_states=len(seen), same_initial_poses=True,
                linear_component_extrema=[min(observed_linear), max(observed_linear)],
                angular_component_extrema=[min(observed_angular), max(observed_angular)],
                axis_grid_validated=bool(axis_grid), pose_symmetries_reaudited=bool(axis_grid and audit_pose_symmetries))


def seal(package, *, status='frozen_pilot_candidate'):
    """Seal a new maintainer-staged directory. Do not reseal an existing freeze."""
    package = Path(package)
    manifest = read_json(package / 'manifest.json')
    if manifest.get('status') == 'frozen_pilot_candidate':
        raise ValueError('Cannot modify a frozen pilot package')
    manifest['files'] = {k: v for k, v in inventory(package).items() if k != 'manifest.json'}
    manifest['case_ids'] = case_ids(manifest)
    manifest['validation'] = validate_cases(package, manifest, audit_pose_symmetries=True)
    manifest['status'] = status
    manifest['official_release'] = False
    write_json(package / 'manifest.json', manifest)
    return validate_receipt(package)

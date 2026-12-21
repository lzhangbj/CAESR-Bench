"""Build four covering demos and the balanced twelve-case D4.1 test grid, never mutate a freeze."""
import argparse
import copy
import hashlib
import itertools
import json
from pathlib import Path
import shutil

import numpy as np

from .bullet_backend import World, backend_identity
from .package import digest, inventory, validate_receipt
from .state import read_json, write_json

from . import TASK_ID

VERSION = TASK_ID
SPEEDS = {'low': (.5, 1.5), 'medium': (1.5, 2.5)}
DIRECTIONS = ('downward', 'inward', 'mixed_crossing')
SPINS = ('none', 'spinning')
CELLS = tuple(itertools.product(SPEEDS, DIRECTIONS, SPINS))
# Cover each speed × spin pair once and all three directions, without score filtering.
# Keep original grid IDs and RNG draws so retained trajectories remain identical.
DEMO_CELL_INDICES = (0, 3, 8, 11)
DEMO_IDS = tuple(f'{i:03d}' for i in DEMO_CELL_INDICES)
# Pair nearby bodies in different parts of the original layout. Pair midpoints,
# unlike the global scene origin, produce four crossing/opposed encounter areas.
CROSSING_PAIRS = ((0, 1), (2, 3), (4, 5), (6, 7))


def velocity_initial(initial, rng, cell):
    """Independent per-body magnitudes and headings, fixed scene poses."""
    speed_name, direction, spin = cell
    result = copy.deepcopy(initial)
    for index, body in enumerate(result['bodies']):
        if direction == 'downward':
            # Uniform solid-angle cone of half-angle 15 degrees about world -Z.
            z = rng.uniform(np.cos(np.deg2rad(15.)), 1.)
            az = rng.uniform(0., 2*np.pi)
            r = np.sqrt(max(0., 1-z*z))
            heading = np.array([r*np.cos(az), r*np.sin(az), -z])
        else:
            position = np.array(body['position_m'])
            if direction == 'inward':
                target_xy = np.zeros(2)
            else:
                pair = next(pair for pair in CROSSING_PAIRS if index in pair)
                target_xy = np.mean([initial['bodies'][j]['position_m'][:2] for j in pair], axis=0)
            delta = target_xy - position[:2]
            yaw = np.arctan2(delta[1], delta[0]) + rng.uniform(-np.pi/18, np.pi/18)
            # 5–15 degree downward elevation retains horizontal encounters while
            # gravity independently determines the subsequent falling motion.
            elevation = rng.uniform(np.pi/36, np.pi/12)
            heading = np.array([np.cos(elevation)*np.cos(yaw), np.cos(elevation)*np.sin(yaw), -np.sin(elevation)])
        body['linear_velocity_m_s'] = (rng.uniform(*SPEEDS[speed_name])*heading).tolist()
        if spin == 'none':
            omega = np.zeros(3)
        else:
            axis = rng.normal(size=3)
            axis /= np.linalg.norm(axis)
            omega = rng.uniform(1., 3.) * axis
        body['angular_velocity_rad_s'] = omega.tolist()
    return result


def ranges_card():
    return dict(schema_version='axis_grid_v1', scene_changes='Initial velocities only; poses, objects and physical properties fixed.',
        linear_velocity_components_m_s=[-2.5, 2.5], angular_velocity_components_rad_s=[-3., 3.],
        speed_norm_m_s={key:list(value) for key,value in SPEEDS.items()},
        angular_speed_norm_rad_s={'none':[0.,0.], 'spinning':[1.,3.]},
        direction_patterns=dict(downward='Uniform solid-angle cone within 15 degrees of world -Z.',
            inward='Horizontal heading toward world XY origin, uniform yaw jitter [-10,10] degrees, downward elevation uniform [5,15] degrees.',
            mixed_crossing='Horizontal heading toward fixed pair midpoint, uniform yaw jitter [-10,10] degrees, downward elevation uniform [5,15] degrees.'),
        crossing_pairs=[[f'body_{i:03d}',f'body_{j:03d}'] for i,j in CROSSING_PAIRS],
        spin_axis='World-space unit axis drawn uniformly on sphere by normalizing three independent standard normal variates.',
        sampling='Each body independently samples total speed uniformly in its cell range, then multiplies by its unit heading; spin is zero or independent uniform total angular speed times unit axis.',
        allocation='Four demonstrations cover every speed × spin pair and all three directions; twelve held-out episodes cover the full factorial grid. No score-based filtering.',
        demo_cell_ids=list(DEMO_IDS),
        cells=[dict(case_id=f'{i:03d}', speed=s, direction=d, spin=w) for i,(s,d,w) in enumerate(CELLS)],
        held_out='All twelve declared cells, including eight combinations without a public demonstration; independent private random stream; exact complete initial state supplied at evaluation initialization only.')


def audited_rollout(scene, assets, initial, times):
    """Reference stepping with passive contact reads at every tick (no new solver)."""
    states = []
    pairs = set()
    ticks_with_contacts = 0
    penetration = 0.
    maximum_speed = 0.
    maximum_spin = 0.
    maximum_radius = 0.
    all_finite = True
    with World(scene, assets) as world:
        world.reset(initial)
        reverse = {value:key for key,value in world.ids.items()}
        for target in times:
            target_tick = round(target/scene['engine']['fixedTimeStep'])
            while world.ticks < target_tick:
                world.advance(scene['engine']['fixedTimeStep'])
                contacts = world.call('getContactPoints')
                active = [contact for contact in contacts if contact[8] <= 0.]
                ticks_with_contacts += bool(active)
                for row in active:
                    pairs.add(tuple(sorted((reverse[row[1]], reverse[row[2]]))))
                    penetration = max(penetration, -float(row[8]))
                state = world.state()
                for body in state['bodies']:
                    all_finite = all_finite and all(np.isfinite(body[key]).all() for key in
                        ('position_m', 'quaternion_xyzw', 'linear_velocity_m_s', 'angular_velocity_rad_s'))
                    maximum_speed = max(maximum_speed, float(np.linalg.norm(body['linear_velocity_m_s'])))
                    maximum_spin = max(maximum_spin, float(np.linalg.norm(body['angular_velocity_rad_s'])))
                    maximum_radius = max(maximum_radius, float(np.linalg.norm(body['position_m'])))
            states.append(state)
            # Match the established reference rollout's observation-time query.
            world.contacts()
    return states, dict(contact_pairs=sorted(pairs), object_contact=any('floor' not in p for p in pairs),
        floor_contact=any('floor' in p for p in pairs), contact_ticks=ticks_with_contacts,
        audited_ticks=round(times[-1]/scene['engine']['fixedTimeStep']),
        max_penetration_m=penetration, max_linear_speed_m_s=maximum_speed,
        max_angular_speed_rad_s=maximum_spin, max_world_radius_m=maximum_radius,
        finite=bool(all_finite and np.isfinite([penetration, maximum_speed, maximum_spin, maximum_radius]).all()))


def build(source, output, *, seed=20261014, with_pose_config=True):
    source, output = Path(source), Path(output)
    old = validate_receipt(source)
    if output.exists():
        raise FileExistsError('Use a new output directory; historical packages are immutable.')
    output.mkdir(parents=True)
    public, private = output/'public', output/'private'
    # Copy only static public ingredients; regenerate all trajectory outputs.
    for relative in old['files']:
        if not relative.startswith('public/') or relative.startswith('public/demos/'):
            continue
        target = output/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source/relative, target)
    private.mkdir()
    scene = read_json(public/'scene.json')
    scene['task_version'] = VERSION
    write_json(public/'scene.json', scene)
    initial = read_json(public/'initial_state.json')
    # This template provides poses only; per-episode controls replace zero speeds.
    for body in initial['bodies']:
        body['linear_velocity_m_s'] = [0.,0.,0.]
        body['angular_velocity_rad_s'] = [0.,0.,0.]
    write_json(public/'initial_state.json', initial)
    write_json(public/'ranges.json', ranges_card())
    times = [i/24 for i in range(1,47)]
    seen = set()
    coverage = []
    initial_by_split = {}
    for split, stream in (('demos',0), ('cases',1)):
        rng = np.random.default_rng(np.random.SeedSequence([seed, stream]))
        for index, cell in enumerate(CELLS):
            start = velocity_initial(initial, rng, cell)
            if split == 'demos' and index not in DEMO_CELL_INDICES:
                continue
            fingerprint = hashlib.sha256(json.dumps(start,sort_keys=True).encode()).hexdigest()
            if fingerprint in seen:
                raise ValueError('Duplicate initial state across splits')
            seen.add(fingerprint)
            initial_by_split[(split,index)] = start
            location = (public if split == 'demos' else private)/split/f'{index:03d}'
            metadata = dict(schema_version='axis_grid_v1', cell_id=f'{index:03d}',
                speed=cell[0], direction=cell[1], spin=cell[2])
            states, audit = audited_rollout(scene, public/'assets', start, times)
            write_json(location/'initial_state.json', start)
            write_json(location/'actions.json', [])
            write_json(location/'output_times_s.json', times)
            write_json(location/'regime.json', metadata)
            write_json(location/('response_states.json' if split == 'demos' else 'reference_states.json'), states)
            coverage.append(dict(split=split, case_id=f'{index:03d}', **metadata, initial_sha256=fingerprint, **audit))
    paired = []
    for index in DEMO_CELL_INDICES:
        a = initial_by_split['demos',index]['bodies']; b = initial_by_split['cases',index]['bodies']
        paired.append(dict(cell_id=f'{index:03d}', changed_linear_vectors=sum(x['linear_velocity_m_s']!=y['linear_velocity_m_s'] for x,y in zip(a,b)),
            changed_angular_vectors=sum(x['angular_velocity_rad_s']!=y['angular_velocity_rad_s'] for x,y in zip(a,b)),
            same_poses=all((x['position_m'],x['quaternion_xyzw'])==(y['position_m'],y['quaternion_xyzw']) for x,y in zip(a,b))))
    audit = dict(generation_seed=seed, all_ticks_audited=True, coverage=coverage, paired_demo_test=paired,
        source_manifest_sha256=digest(source/'manifest.json'), unique_initial_states=len(seen),
        score_based_filtering=False, simulation_failures=0,
        note='None spin applies only at initialization; collisions may induce spin. Low/medium refer only to initial total speed; gravity accelerates bodies afterward.')
    write_json(private/'axis_coverage.json', audit)
    write_json(private/'coverage.json', coverage)
    if with_pose_config:
        from .pose_config import build_pose_config
        config = build_pose_config(scene, public)
        config.update(horizon_s=23/12, output_hz=24, timestamps_per_case=46, status='Candidate temporal pose metric; maintainer qualification required before freeze.')
        write_json(public/'evaluation.json', config)
    manifest = dict(task_version=VERSION, status='candidate_not_release_qualified', demos=len(DEMO_IDS), tests=len(CELLS),
        case_ids=[f'{i:03d}' for i in range(12)], parent_manifest_sha256=digest(source/'manifest.json'),
        generation_seed=seed, backend=backend_identity(), regime_schema='axis_grid_v1',
        reset='fresh_reset_at_source_frame_zero', files=inventory(output))
    write_json(output/'manifest.json', manifest)
    return dict(package=str(output.resolve()), unique_initial_states=len(seen),
        object_contact_episodes=sum(row['object_contact'] for row in coverage),
        floor_contact_episodes=sum(row['floor_contact'] for row in coverage),
        max_penetration_m=max(row['max_penetration_m'] for row in coverage),
        finite=all(row['finite'] for row in coverage))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--seed',type=int,default=20261014)
    parser.add_argument('--defer-pose-config',action='store_true',help='Maintainer staging only; attach pose config before freeze.')
    args = parser.parse_args()
    print(json.dumps(build(args.source,args.output,seed=args.seed,with_pose_config=not args.defer_pose_config),indent=2))


if __name__ == '__main__':
    main()

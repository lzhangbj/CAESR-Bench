"""D2.2 revision: collision geometry, disclosures and sparse ambiguity controls."""
from copy import deepcopy

import numpy as np
import pytest

from caesrbench.tasks.d2_reconstruction import d22_acquisition as acquisition
from caesrbench.tasks.d2_reconstruction import d22_studio as studio
from caesrbench.domains.reconstruction_geometry import validate_closed_convex
from caesrbench.domains.mesh_scene import validate_capture


def test_bevel_is_closed_convex_and_preserves_extents():
    scene = studio.beveled_box([.035, .16, .26], [.2, .4, .6])
    validate_capture(scene, [])
    hull = validate_closed_convex(scene)
    assert np.allclose(np.ptp(hull['vertices'], axis=0), [.035, .16, .26])
    assert 0 < hull['volume_m3'] < .035*.16*.26
    assert len(hull['vertices']) > 8
    for radius in (0, .02):
        with pytest.raises(ValueError):
            studio.beveled_box([.035, .16, .26], [1, 0, 0], radius)


@pytest.mark.parametrize('profile,count', [('full96', 96), ('three_view24', 24), ('sparse16', 16)])
def test_schedules_use_existing_cameras_and_bracket_episode(profile, count):
    rows = acquisition.schedule(profile)
    assert sum(len(r['views']) for r in rows) == count
    assert rows[0]['time'] == 0 and rows[-1]['time'] == 3
    assert all(set(r['views']) <= {0, 1, 2} for r in rows)
    if profile != 'full96':
        assert [r['time'] for r in rows] == list(acquisition.TIMES)


def test_pair_selection_detects_occluded_targets_and_is_deterministic():
    visible = np.ones((8, 3, 10))*100
    visible[:, 1, 0] = 0
    directions = np.eye(3)
    pairs, receipt = acquisition.select_pairs(visible, directions)
    assert pairs == [[0, 2]]*8
    assert all(r['selected'] == [0, 2] for r in receipt)
    assert acquisition.select_pairs(visible, directions)[0] == pairs
    with pytest.raises(ValueError):
        acquisition.schedule(pairs=[[0, 0]]*8)


def test_priors_reject_unreported_track_resistance_and_nonzero_initial_velocity():
    evidence = {'engine_version': '3.2.7', 'gravity_m_s2': [0, 0, -9.81],
        'initial_velocities': np.zeros((10, 2, 3)).tolist(), 'release_ball': True,
        'damping': {'linear': 0., 'angular': 0.},
        'dynamics_audit': [dict(role=role, lateral_friction=0 if role == 'track' else .55,
            restitution=0, rolling_friction=0, spinning_friction=0)
            for role in ['tabletop', 'track']+['target']*10]}
    assert studio.verify_physics(evidence) == studio.PHYSICS_PRIORS
    changed = deepcopy(evidence); changed['dynamics_audit'][1]['spinning_friction'] = .002
    with pytest.raises(ValueError, match='resistance'):
        studio.verify_physics(changed)
    changed = deepcopy(evidence); changed['initial_velocities'][0][0][0] = .01
    with pytest.raises(ValueError, match='rest'):
        studio.verify_physics(changed)


def test_time_warp_preserves_observed_poses_but_changes_intermediate_motion():
    from caesrbench.domains.animated_scene import interpolate
    times = np.linspace(0, 3, 1441).tolist()
    capture = {'version':'d2-animation-v1','interval':[0,3], 'bindings':[
        {'target_id':'t0','asset_id':'a0','asset_sha256':'fixture','times':times,
         'translations':[[t,0,0] for t in times],'quaternions':[[1,0,0,0]]*len(times),'joints':{}}]}
    warped = acquisition.time_warp(capture, acquisition.TIMES)
    for t in acquisition.TIMES:
        assert np.allclose(interpolate(capture['bindings'][0],t)[0],
                           interpolate(warped['bindings'][0],t)[0], atol=1e-12)
    assert abs(interpolate(warped['bindings'][0],2.)[0][0]-2.) > .03
    assert np.all(np.diff(warped['bindings'][0]['times']) > 0)
    assert len(warped['bindings'][0]['times']) < 4096
    assert all(type(t) is float for t in warped['bindings'][0]['times'])
    assert all(type(x) in (float,int) for p in warped['bindings'][0]['translations'] for x in p)
    assert capture['bindings'][0]['times'] == times


def test_contact_brackets_do_not_claim_subframe_timing_support():
    report = acquisition.contact_brackets([{'pair':['t0','t1'],'time':.55}], acquisition.schedule())
    assert report[0]['bracket'] == [.5,.62]
    assert report[0]['wider_than_timing_scale'] is True


def test_continuous_track_is_closed_and_outward_wound():
    from collections import Counter
    _,_,_,context,parts = studio.scene()
    ramp = context['meshes'][1]
    assert ramp['vertices'] == parts[1]['vertices']
    assert ramp['triangles'] == parts[1]['triangles']
    vertices = np.asarray(ramp['vertices']); faces = np.asarray(ramp['triangles'])
    triangles = vertices[faces]
    assert np.einsum('ij,ij->i',triangles[:,0],np.cross(triangles[:,1],triangles[:,2])).sum() > 0
    edges, winding = Counter(), Counter()
    for face in faces:
        for a,b in zip(face,np.roll(face,-1)):
            key = tuple(sorted((a,b))); edges[key] += 1; winding[key] += 1 if a < b else -1
    assert set(edges.values()) == {2} and set(winding.values()) == {0}


def test_contact_refinement_adds_observations_without_replacing_originals():
    rows = acquisition.schedule()
    events = [{'pair':['t0','t1'],'time':.55},{'pair':['t1','t2'],'time':.78}]
    refined = acquisition.refine_contact_intervals(events,rows)
    assert all(row in refined for row in rows)
    assert len(refined) > len(rows)
    assert all(r['width_seconds'] <= .03+1e-12 for r in acquisition.contact_brackets(events,refined))


def test_motion_refinement_reduces_unobserved_motion_without_removing_images():
    original = [{'time':0.,'views':[0,1]},{'time':3.,'views':[0,1]}]
    capture = {'interval':[0,3],'bindings':[{'target_id':'t0','times':[0.,3.],
        'translations':[[0.,0.,0.],[3.,0.,0.]],'quaternions':[[1.,0.,0.,0.]]*2,'joints':{}}]}
    rows, audit = acquisition.refine_motion_intervals(capture,original)
    assert len(rows) > len(original)
    assert all(row in rows for row in original)
    assert len({row['time'] for row in rows}) == len(rows)
    assert max(row['position_difference_m'] for row in audit[-1]['intervals']) <= .05
    assert audit[0]['added_times'] == [1.5]
    assert original == [{'time':0.,'views':[0,1]},{'time':3.,'views':[0,1]}]

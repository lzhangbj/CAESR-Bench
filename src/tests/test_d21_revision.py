"""D2.1 acquisition evidence and material transport, without fabricated GPU RGB."""
from copy import deepcopy
import json

import numpy as np
import pytest

from caesrbench.tasks.d2_reconstruction.d21_acquisition import (
    KNOT_TIMES, PROFILES, schedule, apply_contract, reference_motion_check,
)
from caesrbench.tasks.d2_reconstruction.synthetic import specification, prepare_case
from caesrbench.tasks.d2_reconstruction.d21_appearance import revise
from caesrbench.domains.procedural_materials import promote, validate_texture, VERSION
from caesrbench.domains.reconstruction_capture import validate_reconstruction
from caesrbench.domains.reconstruction_render import scene_with_context
from caesrbench.domains.mesh_scene import validate_capture
from caesrbench.domains.animated_scene import evaluate_animation


@pytest.mark.parametrize('profile,images,timestamps', [('sparse19',19,12)])
def test_candidate_schedule_and_explicit_knots(profile, images, timestamps):
    rows = schedule(profile)
    assert len(rows) == timestamps and sum(len(r['views']) for r in rows) == images
    assert set(KNOT_TIMES) <= {r['time'] for r in rows}
    assert all(len(r['views']) >= 2 for r in rows if r['time'] in KNOT_TIMES)
    assert set(v for r in rows for v in r['views']) == {0,1,2}
    generic, contract, exact, capture, _ = specification('D2.1')
    revised = apply_contract(contract,profile)
    assert reference_motion_check(capture)['valid']
    assert revised['motion_policy']['public_times'] == list(KNOT_TIMES)
    assert revised['acquisition']['adopted']
    assert 'acquisition' not in contract
    from caesrbench.tasks.d2_reconstruction.prompt import prompt_text
    assert json.dumps(list(KNOT_TIMES)) in prompt_text(revised)


def test_extra_observation_does_not_permit_hidden_motion_breakpoint():
    _, _, _, motion, _ = specification('D2.1')
    moving = motion['bindings'][0]
    moving['times'].insert(1,.10)
    moving['translations'].insert(1,[-.45,-.15,.14])
    moving['quaternions'].insert(1,[1,0,0,0])
    with pytest.raises(ValueError,match='seven knots'):
        reference_motion_check(motion)


@pytest.mark.parametrize('profile,count', [('sparse19',19)])
def test_sparse_case_packaging_retains_exact_motion_and_scoring(tmp_path,profile,count):
    root=prepare_case(tmp_path/profile,resolution=24,acquisition=profile,renderer='cpu-triangle-fixture-v1')
    read=lambda p:json.loads((root/p).read_text())
    contract=read('public/scene_contract.json')
    assert len(read('public/observations.json')) == count
    assert read('private/provenance.json')['input_images'] == count
    assert read('private/scoring.json')['weights'] == dict(geometry=.3,motion=.3,appearance=.25,temporal=.15,interaction=0.)
    assert contract['submission_policy']['stages'] == ['development','judge']
    assert set(read('public/budget.json')['stages']) == {'development','judge'}
    from caesrbench.runtime.d2_reconstruction_pilot import verify_case
    assert verify_case(root)[0] == 'D2.1'


def test_studio_motion_and_rest_texture_coordinates_survive_animation():
    generic, contract, original, motion, _=specification('D2.1')
    exact, revised, animation=revise(original,contract,motion)
    capture=dict(version='d2-reconstruction-v1',assets=exact,animation=animation,context=None)
    validate_reconstruction(capture,revised,generic)
    for a,b in zip(motion['bindings'],animation['bindings']):
        assert {k:v for k,v in a.items() if k!='asset_sha256'} == {k:v for k,v in b.items() if k!='asset_sha256'}
    for aid,asset in exact.items():
        mesh=asset['scene']['meshes'][0]
        assert len(mesh['triangles']) > 12
        assert np.ptp(mesh['vertices'],axis=0) == pytest.approx(np.ptp(original[aid]['scene']['meshes'][0]['vertices'],axis=0))
    first=evaluate_animation(animation,exact,0)
    last=evaluate_animation(animation,exact,2)
    assert first['scene']['meshes'][0]['vertices'] != last['scene']['meshes'][0]['vertices']
    assert first['scene']['meshes'][0]['rest_coordinates'] == last['scene']['meshes'][0]['rest_coordinates']
    for state in (first,last):
        validate_capture(scene_with_context(state,revised['context']),[])
    with pytest.raises(ValueError,match='Material schema'):
        validate_reconstruction(capture,contract,generic)


@pytest.mark.parametrize('key,value', [('kind','python'),('scale',[float('nan'),1,1]),('detail',100),('color',[-1,0,0]),('path','/tmp/texture')])
def test_procedural_materials_reject_unbounded_or_external_data(key,value):
    texture=dict(kind='noise',scale=[1,1,1],detail=2,roughness=.5,color=[.5]*3)
    texture[key]=value
    with pytest.raises(ValueError):validate_texture(texture)


def test_mixed_material_versions_and_context_are_promoted():
    from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box
    original=box([1,1,1],[.4]*3)
    result=scene_with_context({'scene':original},promote(original))
    validate_capture(result,[])
    assert result['version']==VERSION
    assert original['version']=='mesh-capture-v1-dev'


def test_procedural_shader_is_in_both_isolated_runtimes():
    from caesrbench.runtime.d2_reconstruction_stages import public_interface,runtime_files
    name='caesrbench/domains/procedural_materials.py'
    assert public_interface('D2.1')['interface/'+name]==runtime_files('D2.1','judge')[name]


def test_studio_rejects_cpu_reference_fallback(tmp_path):
    with pytest.raises(ValueError,match='require Blender CUDA'):
        prepare_case(tmp_path/'case',appearance='studio-v2',renderer='cpu-triangle-fixture-v1')


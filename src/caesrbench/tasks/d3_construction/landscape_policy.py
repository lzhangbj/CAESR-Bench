"""Public requirements for the current D3.1 landscape."""
from copy import deepcopy
from pathlib import Path
from .contract import read_json
from .evaluation_schedule import digest

PROFILE = 'd3.1-landscape-requirements-v2-candidate'
PROFILE_V2 = 'd3.1-landscape-requirements-v2-candidate'
PROFILES = {PROFILE: 'landscape_requirements_v2.json'}


def is_landscape(spec):
    return spec.get('profile') in PROFILES or 'landscape_requirements' in spec


def requirements(profile=PROFILE):
    if profile not in PROFILES:
        raise ValueError('Unknown landscape revision')
    return read_json(Path(__file__).with_name(PROFILES[profile]))


def policy(spec=None):
    register = requirements(spec['profile'] if spec is not None else PROFILE)
    return dict(version=register['policy']['version'], task_id='D3.1',
                requirements=register, official_score=None, benchmark_eligible=False)


def policy_digest(spec=None):
    return digest(policy(spec))


def validate_landscape(spec):
    """Only the published, versioned policy is admissible; no private overrides."""
    from .contract import validate_contract, profile_id
    if spec.get('task_id') != 'D3.1' or spec.get('profile') not in PROFILES:
        raise ValueError('Landscape profile identity')
    if spec.get('landscape_requirements') != requirements(spec['profile']):
        raise ValueError('Unpublished landscape requirements')
    base = deepcopy(spec)
    del base['landscape_requirements']
    base['profile'] = profile_id('D3.1')
    validate_contract(base)
    expected = ['terrain', 'soil_base'] + [o['id'] for o in requirements(spec['profile'])['policy']['objects']] + ['groundcover']
    if spec['components'] != expected:
        raise ValueError('Landscape semantic component inventory')
    if [c['id'] for c in spec['cameras']] != ['aerial', 'rear', 'ground', 'landmark_detail', 'planting_detail']:
        raise ValueError('Landscape inspection views')
    return spec


def schedule(spec):
    return dict(version='d3-evaluation-schedule-v1', revision=spec['landscape_requirements']['revision'],
                task_id='D3.1', contract_sha256=digest(spec),
                queries=[dict(id='static_scene', time=0., controls={})],
                render_views={'static_scene': [c['id'] for c in spec['cameras']]},
                metric_groups={k: [dict(id='static', weight=1., queries=['static_scene'])]
                               for k in ('geometry', 'appearance', 'local_structure')})

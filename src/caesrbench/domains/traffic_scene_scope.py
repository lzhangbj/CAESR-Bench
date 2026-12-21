"""Versioned open traffic inventory, bounded by the public scene contract.

Known identities remain reference anchors. Additional reconstructed actors are
permitted and participate in rendering/occlusion; they cannot redefine scored
identities or create additional reference obligations. Static meshes live in
the bounded context scene and support independent numeric face materials.
"""
from copy import deepcopy
import re

VERSION = 'd2.5-observable-scene-v1'


def make_scope(template_id, *, max_actors=64):
    return dict(version=VERSION, template_id=template_id, max_actors=max_actors,
        extra_asset_rule=dict(mode='rigid', extent_min=[.01, .01, .01],
            extent_max=[30., 10., 10.], center_tolerance_m=1e-5,
            max_vertex_displacement_m=None, max_joint_displacement_m=0.,
            max_vertices=20000, max_triangles=40000, preserve_topology=False),
        identity_policy='preserve-declared-identities; extras-use-extra_ prefix',
        reference_scope='observable-in-region-only', full_hidden_surface_truth=False)


def validate_scope(contract, templates):
    scope = contract.get('scene_scope')
    if scope is None:
        return None
    if contract['task_id'] != 'D2.5' or scope.get('version') != VERSION:
        raise ValueError('Observable scene scope is specific to D2.5')
    expected = make_scope(scope.get('template_id'), max_actors=scope.get('max_actors'))
    if scope != expected:
        raise ValueError('Unsupported observable-scene scope')
    if scope['template_id'] not in templates or templates[scope['template_id']].get('rig') is not None:
        raise ValueError('Additional actors require a generic rigid template')
    if type(scope['max_actors']) is not int or not len(contract['targets']) <= scope['max_actors'] <= 256:
        raise ValueError('Invalid observable-scene actor budget')
    if contract['reconstruction']['context_mode'] != 'reconstruct':
        raise ValueError('Observable scene requires reconstructed static infrastructure')
    if any(t['target_id'].startswith('extra_') for t in contract['targets']):
        raise ValueError('Reference identities cannot use the extra_ namespace')
    return scope


def expanded_contract(submission, contract, templates):
    """Translate open inventory into the existing strict independent validator."""
    scope = validate_scope(contract, templates)
    if scope is None:
        return contract, templates
    effective, priors = deepcopy(contract), deepcopy(templates)
    effective.pop('scene_scope')
    bindings = submission['animation']['bindings']
    if type(bindings) is not list or len(bindings) > scope['max_actors']:
        raise ValueError('Observable scene exceeds actor budget')
    known = {t['target_id']: t['asset_id'] for t in contract['targets']}
    extra_assets = set()
    extra_ids = set()
    for binding in bindings:
        tid, aid = binding['target_id'], binding['asset_id']
        if tid in known:
            continue
        if (type(tid) is not str or not re.fullmatch(r'extra_[a-zA-Z0-9_]{1,64}', tid)
                or type(aid) is not str or not re.fullmatch(r'extra_[a-zA-Z0-9_]{1,64}', aid)
                or aid in priors or tid in extra_ids):
            raise ValueError('Additional actors require unique extra_ target and asset identities')
        extra_assets.add(aid); extra_ids.add(tid)
        priors[aid] = deepcopy(templates[scope['template_id']])
        effective['reconstruction']['assets'][aid] = deepcopy(scope['extra_asset_rule'])
        effective['targets'].append(dict(target_id=tid, asset_id=aid, role='observable_actor'))
    if set(submission['assets']) != set(templates) | extra_assets:
        raise ValueError('Asset inventory must cover declared targets and bound additional actors')
    return effective, priors

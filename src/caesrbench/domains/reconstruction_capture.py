"""Data-only boundary for D2 joint shape, appearance and motion reconstruction.

Legacy animation captures retain their immutable-asset contract. This separate
version validates reconstructed assets against disclosed generic-template bounds
before passing numeric motion to the existing independent animation validator.
No submitted code, external paths or executable scene objects are accepted.
"""
from copy import deepcopy
import math

from .animation_capture import (
    MAX_BYTES, canonical_bytes, number, parse_json, validate_assets,
    validate_capture as validate_animation, vector,
)
from .mesh_scene import validate_capture as validate_mesh
from .reconstruction_flexible import enabled as flexible_enabled, validate_landmarks

VERSION = 'd2-reconstruction-v1'
DESIGN_VERSION = 'd2-joint-reconstruction-v1'
POLICY_VERSION = 'd2-reconstruction-policy-v1'
TASKS = tuple(f'D2.{i}' for i in range(1, 6))


def _positive_int(value, name):
    if type(value) is not int or value <= 0:
        raise ValueError(f'{name} must be a positive integer')
    return value


def _vertices(scene):
    return [v for mesh in scene['meshes'] for v in mesh['vertices']]


def _bounds(scene):
    vertices = _vertices(scene)
    lo = [min(v[d] for v in vertices) for d in range(3)]
    hi = [max(v[d] for v in vertices) for d in range(3)]
    return lo, hi


def _distance(a, b):
    return math.dist(a, b)


def _nonnegative(value, name):
    number(value)
    if value < 0:
        raise ValueError(f'{name} must be nonnegative')
    return value


def validate_policy(contract, templates):
    """Validate trusted public policy separately from submitted data."""
    if contract.get('design_version') != DESIGN_VERSION or contract.get('task_id') not in TASKS:
        raise ValueError('Not a joint reconstruction case')
    if 'scene_scope' in contract:
        from .traffic_scene_scope import validate_scope
        validate_scope(contract, templates)
    validate_assets(templates)
    policy = contract['reconstruction']
    flexible = flexible_enabled(contract)
    if policy.get('landmark_policy') is not None:
        from .reconstruction_surface_anchors import POLICY
        if not flexible or policy['landmark_policy'] != POLICY:
            raise ValueError('Unsupported surface wrist contract')
    if flexible and contract['task_id'] != 'D2.4':
        raise ValueError('Optional human templates are enabled only for D2.4')
    if policy.get('version') != POLICY_VERSION:
        raise ValueError('Unsupported reconstruction policy')
    if policy.get('context_mode') not in ('fixed', 'reconstruct'):
        raise ValueError('Unknown surroundings reconstruction policy')
    if set(policy['assets']) != set(templates):
        raise ValueError('Every generic template requires an asset policy')
    if {t['asset_id'] for t in contract['targets']} != set(templates):
        raise ValueError('Target inventory must match generic template inventory')
    if len({t['target_id'] for t in contract['targets']}) != len(contract['targets']):
        raise ValueError('Duplicate target identity')
    for key in ('max_total_vertices', 'max_total_triangles', 'max_knots_per_target'):
        _positive_int(policy[key], key)
    for aid, rule in policy['assets'].items():
        template = templates[aid]
        rigged = template.get('rig') is not None
        if rule['mode'] not in (('free_human',) if flexible else (('skinned', 'rigid_parts') if rigged else ('rigid',))):
            raise ValueError('Asset policy mode differs from generic rig')
        if flexible:
            if rule['preserve_topology'] or rule.get('max_vertex_displacement_m') is not None:
                raise ValueError('Optional templates cannot require corresponding vertices')
            for key in ('max_joints', 'max_materials', 'max_skin_weights', 'max_pose_corrective_values'):
                _positive_int(rule[key], key)
        for key in ('extent_min', 'extent_max'):
            vector(rule[key], 3)
        if any(not 0 <= a <= b or b <= 0 for a, b in zip(rule['extent_min'], rule['extent_max'])):
            raise ValueError('Invalid asset extent bounds')
        for key in ('max_vertices', 'max_triangles'):
            _positive_int(rule[key], key)
        if type(rule['preserve_topology']) is not bool:
            raise ValueError('Topology policy must be boolean')
        if type(rule.get('require_convex', False)) is not bool:
            raise ValueError('Convexity policy must be boolean')
        for key in ('center_tolerance_m', 'max_vertex_displacement_m'):
            if rule.get(key) is not None:
                _nonnegative(rule[key], key)
        if rule['mode'] == 'skinned':
            if not rule['preserve_topology'] or rule.get('max_vertex_displacement_m') is None:
                raise ValueError('Skinned reconstruction requires bounded corresponding vertices')
            _nonnegative(rule['max_joint_displacement_m'], 'joint displacement')
        elif not flexible and not rigged and rule.get('center_tolerance_m') is None:
            raise ValueError('Rigid assets require a canonical center tolerance')
        if rule['mode'] == 'rigid_parts':
            _nonnegative(rule['max_joint_displacement_m'], 'joint displacement')
            if rule.get('center_tolerance_m') is None:
                raise ValueError('Articulated rigid parts require a bounded canonical center')
            if template['rig']['backend'] != 'linear-blend-skinning-v1':
                raise ValueError('Rigid articulated parts cannot have pose correctives')
        if template['scene']['cameras']:
            raise ValueError('Generic assets cannot contain cameras')
    bounds = policy.get('context_bounds')
    if policy['context_mode'] == 'reconstruct':
        if type(bounds) is not dict or set(bounds) != {'min', 'max'}:
            raise ValueError('Reconstructed surroundings require disclosed world bounds')
        vector(bounds['min'], 3); vector(bounds['max'], 3)
        if any(a >= b for a, b in zip(bounds['min'], bounds['max'])):
            raise ValueError('Invalid surroundings bounds')
    if contract.get('context') is not None:
        validate_mesh(contract['context'], [])
    return policy


def _validate_rig(asset, template, rule):
    rig, prior = asset.get('rig'), template.get('rig')
    if rule['mode'] == 'free_human':
        return  # Independent animation validation checks the submitted rig itself.
    if prior is None:
        if rig is not None:
            raise ValueError('Rigid target cannot introduce an articulation rig')
        return
    if rig is None or len(rig['joints']) != len(prior['joints']):
        raise ValueError('Reconstructed asset must retain the template skeleton')
    mutable = {'joints', 'weights'} if rule['mode'] == 'rigid_parts' else {'joints'}
    if {k: v for k, v in rig.items() if k not in mutable} != {k: v for k, v in prior.items() if k not in mutable}:
        raise ValueError('Skin weights, backend and corrective bases are fixed')
    if rule['mode'] == 'rigid_parts':
        labels = []
        for weights in rig['weights']:
            active = [i for i, w in enumerate(weights) if w != 0]
            if len(active) != 1 or weights[active[0]] != 1:
                raise ValueError('Rigid parts require exact one-hot skin weights')
            labels.append(active[0])
        if set(labels) != set(range(len(rig['joints']))):
            raise ValueError('Each articulated rigid part requires geometry')
        offset = 0
        for mesh in asset['scene']['meshes']:
            if any(len({labels[offset + i] for i in t}) != 1 for t in mesh['triangles']):
                raise ValueError('Rigid-part triangles cannot span different joints')
            offset += len(mesh['vertices'])
    for joint, reference in zip(rig['joints'], prior['joints']):
        if {k: v for k, v in joint.items() if k != 'rest'} != {k: v for k, v in reference.items() if k != 'rest'}:
            raise ValueError('Joint identity, topology, type, axis and limits are fixed')
        a, b = joint['rest'], reference['rest']
        if [r[:3] for r in a[:3]] != [r[:3] for r in b[:3]]:
            raise ValueError('Canonical joint rest orientations are fixed')
        tolerance = 0 if joint['parent'] < 0 else rule['max_joint_displacement_m']
        if _distance([r[3] for r in a[:3]], [r[3] for r in b[:3]]) > tolerance + 1e-10:
            raise ValueError('Joint rest position exceeds its disclosed bound')


def _validate_asset(asset, template, rule):
    scene, prior = asset['scene'], template['scene']
    if any(scene[k] != prior[k] for k in ('lights', 'environment', 'cameras')):
        raise ValueError('Submitted assets cannot alter lighting or cameras')
    nv = sum(len(m['vertices']) for m in scene['meshes'])
    nt = sum(len(m['triangles']) for m in scene['meshes'])
    if nv > rule['max_vertices'] or nt > rule['max_triangles']:
        raise ValueError('Reconstructed asset exceeds geometry budget')
    lo, hi = _bounds(scene)
    if any(not a - 1e-10 <= z - x <= b + 1e-10 for x, z, a, b in zip(lo, hi, rule['extent_min'], rule['extent_max'])):
        raise ValueError('Reconstructed dimensions exceed disclosed bounds')
    if rule.get('center_tolerance_m') is not None:
        p, q = _bounds(prior)
        if _distance([(x + z) / 2 for x, z in zip(lo, hi)], [(x + z) / 2 for x, z in zip(p, q)]) > rule['center_tolerance_m'] + 1e-10:
            raise ValueError('Asset canonical center moved; use world-space motion channels')
    if rule['preserve_topology']:
        if len(scene['meshes']) != len(prior['meshes']) or any(
            len(a['vertices']) != len(b['vertices']) or a['triangles'] != b['triangles']
            for a, b in zip(scene['meshes'], prior['meshes'])
        ):
            raise ValueError('This generic rig requires corresponding mesh topology')
    displacement = rule.get('max_vertex_displacement_m')
    if displacement is not None:
        vertices, original = _vertices(scene), _vertices(prior)
        if len(vertices) != len(original) or any(_distance(a, b) > displacement + 1e-10 for a, b in zip(vertices, original)):
            raise ValueError('Surface correction exceeds disclosed displacement bound')
    _validate_rig(asset, template, rule)
    if rule.get('require_convex'):
        from .reconstruction_geometry import validate_closed_convex
        validate_closed_convex(scene)
    return nv, nt


def _motion_contract(contract):
    result = deepcopy(contract)
    # Reuse independently validated traffic presence semantics, without changing
    # the public joint-reconstruction design version or legacy validator.
    if contract['task_id'] == 'D2.5':
        result['design_version'] = 'd2.5-traffic-scene-v2'
        for target in result['targets']:
            target.setdefault('required_intervals', [list(contract['interval'])])
    return result


def validate_reconstruction(submission, contract, templates):
    if 'scene_scope' in contract:
        from .traffic_scene_scope import expanded_contract
        effective, priors = expanded_contract(submission, contract, templates)
        return validate_reconstruction(submission, effective, priors)
    policy = validate_policy(contract, templates)
    flexible = flexible_enabled(contract)
    fields = {'version', 'assets', 'animation', 'context'} | ({'landmark_bindings'} if flexible else set())
    if type(submission) is not dict or set(submission) != fields:
        raise ValueError('Unexpected or missing reconstruction fields')
    if submission['version'] != policy.get('submission_version', VERSION):
        raise ValueError('Unsupported reconstruction submission version')
    assets = submission['assets']
    if type(assets) is not dict or set(assets) != set(templates):
        raise ValueError('Reconstructed asset inventory must match declared targets')
    # Counts precede expensive independent mesh and rig validation.
    totals = [0, 0]
    for aid, asset in assets.items():
        if type(asset) is not dict or not {'scene', 'sha256'} <= set(asset) or set(asset) - {'scene', 'rig', 'sha256'}:
            raise ValueError('Reconstructed asset requires scene, optional rig and digest')
        scene = asset['scene']
        if flexible:
            rule = policy['assets'][aid]
            rig = asset.get('rig') or {}
            nv = sum(len(m['vertices']) for m in scene['meshes'])
            joints = len(rig.get('joints', []))
            correctives = len(rig.get('pose_correctives', {})) * nv * 27
            if (joints > rule['max_joints'] or nv * joints > rule['max_skin_weights']
                    or correctives > rule['max_pose_corrective_values']
                    or len(scene['materials']) > rule['max_materials']):
                raise ValueError('Human rig or material allocation exceeds budget')
        if scene['version'] not in policy.get('material_scene_versions', ['mesh-capture-v1-dev']):
            raise ValueError('Material schema is not enabled by this case')
        totals[0] += sum(len(m['vertices']) for m in scene['meshes'])
        totals[1] += sum(len(m['triangles']) for m in scene['meshes'])
    context = submission['context']
    if policy['context_mode'] == 'fixed':
        if context is not None:
            raise ValueError('Fixed surroundings must not be replaced by submission')
    else:
        if type(context) is not dict:
            raise ValueError('Reconstructed surroundings are required')
        if context['version'] not in policy.get('material_scene_versions', ['mesh-capture-v1-dev']):
            raise ValueError('Context material schema is not enabled by this case')
        totals[0] += sum(len(m['vertices']) for m in context['meshes'])
        totals[1] += sum(len(m['triangles']) for m in context['meshes'])
    if totals[0] > policy['max_total_vertices'] or totals[1] > policy['max_total_triangles']:
        raise ValueError('Reconstruction exceeds total geometry budget')
    if flexible:
        from .embedded_textures import validate as validate_textures
        validate_textures([image for asset in assets.values() for image in asset['scene'].get('textures', [])])
    validate_assets(assets)
    for aid, asset in assets.items():
        _validate_asset(asset, templates[aid], policy['assets'][aid])
    if flexible:
        validate_landmarks(submission['landmark_bindings'], contract, assets)
    if policy['context_mode'] == 'reconstruct':
        validate_mesh(context, [])
        if context['version'] not in ('mesh-capture-v1-dev', 'mesh-capture-v5-procedural-dev'):
            raise ValueError('Reconstruction supports self-contained numeric materials')
        lighting = contract.get('context') or next(iter(templates.values()))['scene']
        if any(context[k] != lighting[k] for k in ('lights', 'environment', 'cameras')):
            raise ValueError('Reconstructed surroundings cannot alter lighting or cameras')
        lo, hi = _bounds(context); bounds = policy['context_bounds']
        if any(a < x or b > z for a, b, x, z in zip(lo, hi, bounds['min'], bounds['max'])):
            raise ValueError('Surroundings lie outside the declared reconstruction region')
    animation = submission['animation']
    for binding in animation['bindings']:
        if len(binding['times']) > policy['max_knots_per_target']:
            raise ValueError('Motion exceeds disclosed knot budget')
        if any(abs(number(v)) > 1e6 for row in binding['translations'] for v in row):
            raise ValueError('Motion exceeds numeric world-coordinate bounds')
    validate_animation(animation, _motion_contract(contract), assets)
    if contract['task_id'] == 'D2.1' and contract.get('motion_policy'):
        from .animation_motion_policy import motion_model_check
        times = contract['motion_policy'].get('public_times', contract.get('public_times', contract.get('input_times')))
        if times is None:
            raise ValueError('D2.1 reconstruction policy must disclose public_times')
        if not motion_model_check(animation, times)['valid']:
            raise ValueError('Motion violates the public-time interpolation guarantee')
    return submission


def materialize_reconstruction(submission, contract, templates):
    """Return validated reconstructed assets, motion and effective scene contract."""
    validate_reconstruction(submission, contract, templates)
    if 'scene_scope' in contract:
        from .traffic_scene_scope import expanded_contract
        contract, templates = expanded_contract(submission, contract, templates)
    effective = _motion_contract(contract)
    if flexible_enabled(contract):
        effective['landmark_bindings'] = deepcopy(submission['landmark_bindings'])
    if contract['reconstruction']['context_mode'] == 'reconstruct':
        effective['context'] = deepcopy(submission['context'])
    return deepcopy(submission['assets']), deepcopy(submission['animation']), effective


def parse_reconstruction(data, contract, templates):
    if type(data) is not bytes or not 0 < len(data) <= MAX_BYTES:
        raise ValueError('Reconstruction exceeds 512 MiB package limit')
    return validate_reconstruction(parse_json(data), contract, templates)


def load_reconstruction(path, contract, templates):
    from pathlib import Path
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('Reconstruction exceeds 512 MiB package limit')
    return parse_reconstruction(path.read_bytes(), contract, templates)

"""Public motion-conditioned organic construction contract (no source rig data)."""
import hashlib
import json
import math

VERSION = 'd3-horse-keypoints-v1'
POLICY_VERSION = 'd3-horse-keypoints-policy-v2'
LOCAL_POLICY_VERSION = 'd3-horse-keypoints-policy-v3'
AREA_POLICY_VERSION = 'd3-horse-keypoints-policy-v4'
PROFILE = 'd3.5-horse-keypoints-v1-candidate'
WEIGHTS = dict(keypoints=.30, deformation=.30, temporal=.20, contact=.10, rig=.10)


def is_horse(spec):
    return isinstance(spec, dict) and spec.get('profile') == 'd3.5-horse-images-v1-candidate'


def policy(spec=None):
    from .horse_images import is_image_horse, policy as image_policy
    if is_image_horse(spec):return image_policy(spec)
    revision = POLICY_VERSION if spec is None else spec['organic_keypoints'].get('scoring_revision', POLICY_VERSION)
    if revision not in {POLICY_VERSION, LOCAL_POLICY_VERSION, AREA_POLICY_VERSION}:
        raise ValueError('Unknown horse scoring revision')
    result = dict(version=revision, motion_version=VERSION, weights=WEIGHTS.copy(), status='engineering_unqualified',
        bands=dict(keypoints=[.005,.02], strain=[.15,.30], collapse=[.02,.10],
                   loop_position=[.005,.02], loop_velocity=[.05,.20],
                   acceleration=[80.,80.], penetration=[.002,.01],
                   contact_height=[.005,.02], sliding=[.02,.10]),
        collision='Use the public component scope and absolute crossed-area budget; source motion poses are not collision targets. Legacy prototype without collision uses rest plus .001.',
        minimum_rig_response=.005, minimum_skin_coverage=.99,
        maximum_collapsed_area_fraction=.02,
        minimum_component_quality=.5, minimum_total_score=70.,
        required_gates=['asset_integrity','skeletal_skinning','rig_dependency','sampled_self_intersections','local_deformation'],
        missing='Missing/unresolved measurements give null aggregate; no weight redistribution',
        official_score=None, benchmark_eligible=False)
    if revision in {LOCAL_POLICY_VERSION, AREA_POLICY_VERSION}:
        result['localized_extension'] = dict(stretch_allowance=3., maximum_normalized=.04,
            definition='For every mesh edge at every sampled time, max(posed_length - 3 * neutral_length, 0) / character_length <= 0.04. All components; no averaging.')
        result['required_gates'].append('localized_extension')
    if revision == AREA_POLICY_VERSION:
        result['surface_measurement'] = 'd3-rest-area-measurement-v1'
        result['deformation_measure'] = 'Neutral-area mean absolute principal stretch error; rest-area collapse unchanged.'
        result['temporal_measure'] = 'Exact neutral-area integral of squared piecewise-linear acceleration and loop differences; equal time mean.'
        result['ablation_measure'] = 'Exact neutral-area RMS of the same-time armature-disabled displacement.'
    return result


def policy_digest(spec=None):
    return hashlib.sha256(json.dumps(policy(spec),sort_keys=True,allow_nan=False).encode()).hexdigest()


def _number(x, low=-1e6, high=1e6):
    if type(x) not in (float,int) or not math.isfinite(x) or not low <= x <= high:
        raise ValueError('Invalid horse numeric value')


def _vector(v):
    if type(v) is not list or len(v)!=3: raise ValueError('Horse XYZ vector required')
    for x in v: _number(x)


def validate_motion(m, components, interval):
    from .contract import identifier
    if type(m) is not dict or set(m)-{'collision','scoring_revision'}!={'version','character_length_m','ground_z','cycle_displacement','meshes','landmarks','targets','contacts','sample_count'}:
        raise ValueError('Horse motion fields')
    if 'scoring_revision' in m and m['scoring_revision'] not in {LOCAL_POLICY_VERSION, AREA_POLICY_VERSION}:
        raise ValueError('Unsupported explicit horse scoring revision')
    if m['version']!=VERSION: raise ValueError('Horse motion version')
    _number(m['character_length_m'],.01,100.)
    _number(m['ground_z']); _vector(m['cycle_displacement'])
    if m['cycle_displacement'][2]!=0: raise ValueError('Gallop cycle displacement must be horizontal')
    if interval[0]!=0 or interval[1]<=0: raise ValueError('Horse cycle starts at zero and has positive duration')
    if type(m['sample_count']) is not int or not 24<=m['sample_count']<=240:
        raise ValueError('Horse sample count')
    if set(m['meshes'])!=set(components) or not components: raise ValueError('Horse mesh inventory')
    for mesh in m['meshes'].values():
        if set(mesh)!={'vertex_count','identity_sha256'}: raise ValueError('Horse mesh identity fields')
        if type(mesh['vertex_count']) is not int or not 3<=mesh['vertex_count']<=1000000: raise ValueError('Horse vertex count')
        if type(mesh['identity_sha256']) is not str or len(mesh['identity_sha256'])!=64 or any(c not in '0123456789abcdef' for c in mesh['identity_sha256']): raise ValueError('Horse identity digest')
    marks=m['landmarks']
    if type(marks) is not dict or not 4<=len(marks)<=128: raise ValueError('Horse landmark count')
    for name,mark in marks.items():
        identifier(name)
        if set(mark)!={'component','indices','weights'} or mark['component'] not in m['meshes']: raise ValueError('Landmark binding')
        indices=mark['indices'];weights=mark['weights']
        if type(indices) is not list or not 1<=len(indices)<=16 or len(set(indices))!=len(indices): raise ValueError('Landmark indices')
        if any(type(i) is not int or not 0<=i<m['meshes'][mark['component']]['vertex_count'] for i in indices): raise ValueError('Landmark vertex index')
        if type(weights) is not list or len(weights)!=len(indices): raise ValueError('Landmark weights')
        for w in weights: _number(w,0,1)
        if abs(sum(weights)-1)>1e-8: raise ValueError('Landmark weights must sum to one')
    targets=m['targets']
    if type(targets) is not list or not 4<=len(targets)<=32: raise ValueError('Sparse target count')
    previous=-1.
    for row in targets:
        if set(row)!={'time','positions'}: raise ValueError('Pose target fields')
        _number(row['time'],0,interval[1])
        if row['time']<=previous: raise ValueError('Target times must strictly increase')
        previous=row['time']
        if set(row['positions'])!=set(marks): raise ValueError('Every pose needs every landmark')
        for v in row['positions'].values(): _vector(v)
    if targets[0]['time']!=0 or targets[-1]['time']!=interval[1]: raise ValueError('Include both cycle endpoints')
    for name in marks:
        a=targets[0]['positions'][name];b=targets[-1]['positions'][name]
        if max(abs(b[i]-a[i]-m['cycle_displacement'][i]) for i in range(3))>.02*m['character_length_m']:
            raise ValueError('Source endpoint discontinuity exceeds preparation limit')
    contacts=m['contacts']
    if type(contacts) is not list or not contacts: raise ValueError('Explicit public hoof-contact intervals required for strict scoring')
    for c in contacts:
        if set(c)!={'landmark','interval','ground_velocity'} or c['landmark'] not in marks: raise ValueError('Contact fields')
        if type(c['interval']) is not list or len(c['interval'])!=2: raise ValueError('Contact interval')
        a,b=c['interval'];_number(a,0,interval[1]);_number(b,a,interval[1])
        if b<=a: raise ValueError('Empty contact interval')
        _vector(c['ground_velocity'])
        if c['ground_velocity'][2]!=0: raise ValueError('Ground velocity must be horizontal')
    if 'collision' in m:
        c=m['collision']
        if type(c) is not dict or set(c)!={'components','max_crossed_area_fraction'}:raise ValueError('Collision policy fields')
        if type(c['components']) is not list or not c['components'] or len(set(c['components']))!=len(c['components']) or not set(c['components'])<=set(components):raise ValueError('Collision component scope')
        _number(c['max_crossed_area_fraction'],0,.1)
    return m


def make_motion_spec(motion, fps=24.):
    from .contract import contract
    spec=contract('D3.5');spec['profile']=PROFILE
    spec['timeline']=dict(fps=float(fps),origin_frame=1.,interval=[0.,motion['targets'][-1]['time']])
    spec['components']=list(motion['meshes']);spec['organic_keypoints']=motion
    validate_motion(motion, spec['components'], spec['timeline']['interval'])
    return spec


def queries(spec):
    """Finite disclosed sampling domain; includes sparse targets and subframes."""
    from .horse_images import is_image_horse
    m=spec['image_horse']['motion'] if is_image_horse(spec) else spec['organic_keypoints'];T=spec['timeline']['interval'][1];n=m['sample_count']
    times={T*i/n for i in range(n+1)}|{r['time'] for r in m['targets']}
    for c in m['contacts']:
        a,b=c['interval'];times.update([a,(a+b)/2,b])
    merged=[]
    for t in sorted(times):
        if merged and t-merged[-1]<=1e-10:
            merged[-1]=t
        else:merged.append(t)
    return [dict(id='rest',time=0.,controls={})]+[dict(id=f'motion_{i:04d}',time=t,controls={}) for i,t in enumerate(merged)]

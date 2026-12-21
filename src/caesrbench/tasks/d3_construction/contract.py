"""Public, versioned contracts for the five replacement D3 designs.

Limits are engineering bounds until a case-specific workload is qualified.
This module contains no source locations, reference geometry or hidden queries.
"""
import json
import math
import re
from pathlib import Path

VERSION = 'd3-construction-v2'
MAPPING_VERSION = 'd3-native-mapping-v2'
TASKS = tuple(f'D3.{i}' for i in range(1, 6))
KINDS = dict(zip(TASKS, ('static_site', 'static_building', 'articulated_robot', 'nonrigid_dress', 'organic_animation')))
ROBOT_EXTERIOR_LIMITS = dict(package_bytes=512*1024**2, vertices=1000000, triangles=2000000,
    objects=2048, bones=512, samples=47, coordinate=1000.)
ROBOT_EXTERIOR_ASSETS = dict(images=64, image_pixels=16777216, shader_nodes=4096)
ID = re.compile(r'^[A-Za-z0-9_.-]{1,128}$')
CHANNEL = re.compile(r'^(?:(?:pose\.bones\["[^"\\\n]+"\]\.)?(?:location|rotation_euler|rotation_quaternion|scale)|\["[^"\\\n]+"\])$')


def read_json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key)
            result[key] = value
        return result
    def constant(value):
        raise ValueError('Nonfinite JSON number: ' + value)
    result = json.loads(Path(path).read_text(), object_pairs_hook=pairs, parse_constant=constant)
    finite_tree(result)
    return result


def finite_tree(value):
    if type(value) is float and not math.isfinite(value):
        raise ValueError('Nonfinite number')
    if isinstance(value, dict):
        for item in value.values(): finite_tree(item)
    elif isinstance(value, list):
        for item in value: finite_tree(item)


def number(value, low=-math.inf, high=math.inf):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError('Invalid numeric value')
    return value


def identifier(value):
    if type(value) is not str or not ID.fullmatch(value):
        raise ValueError('Invalid identifier')
    return value


def profile_id(task_id):
    if task_id not in TASKS: raise ValueError('Unknown construction task')
    return task_id.lower() + '-construction-v2-candidate'


def current_profile(task_id):
    profiles = {
        'D3.1': 'd3.1-landscape-requirements-v2-candidate',
        'D3.2': 'd3.2-workshop-interior-v2-candidate',
        'D3.3': 'd3.3-observable-exterior-v1-candidate',
        'D3.4': 'd3.4-dress-reconstruction-v2-candidate',
        'D3.5': 'd3.5-horse-images-v1-candidate',
    }
    if task_id not in profiles:
        raise ValueError('Unknown current construction task')
    return profiles[task_id]


def contract(task_id):
    profile_id(task_id)
    return dict(version=VERSION, task_id=task_id, kind=KINDS[task_id],
        profile=profile_id(task_id), benchmark_eligible=False,
        coordinates=dict(units='metres', up_axis='Z', alignment='fixed'),
        timeline=dict(fps=24., origin_frame=1., interval=[0., 0.] if task_id in TASKS[:3] else [0., 12.]),
        components=[], controls={}, canonical_rig=None,
        limits=dict(package_bytes=4 * 1024**3, vertices=10000000, triangles=20000000,
                    objects=100000, bones=4096, samples=512, coordinate=1000000.),
        render=dict(blender='4.5.3', engine='CYCLES', device='CPU', samples=64,
                    cpu_threads=4, resolution=[512, 512], view_transform='Standard', seed=0),
        lighting=dict(world=[.12, .12, .12], areas=[
            dict(position=[3., -4., 5.], target=[0., 0., 0.], energy=800., size=4., color=[1., 1., 1.]),
            dict(position=[-3., 2., 4.], target=[0., 0., 0.], energy=500., size=3., color=[1., 1., 1.])]),
        cameras=[], evidence=[], supplied_assets=[])


def validate_contract(value):
    if isinstance(value, dict) and 'category_scoring' in value:
        from caesrbench.tasks.c1_scoring import from_contract
        from_contract(value)
        validate_contract({k:v for k,v in value.items() if k!='category_scoring'})
        return value
    if type(value) is not dict or value.get('version') != VERSION:
        raise ValueError('Unsupported construction contract')
    if value.get('profile') == 'd3.3-observable-exterior-v1-candidate':
        if value.get('task_id') != 'D3.3':
            raise ValueError('Robot exterior profile identity')
        validate_contract({**value, 'profile': profile_id('D3.3')})
        if value['limits'] != ROBOT_EXTERIOR_LIMITS:raise ValueError('Robot exterior limits must match the published revision')
        return value
    if 'dress' in value or value.get('profile') in ('d3.4-dress-scenarios-v1-candidate', 'd3.4-dress-reconstruction-v2-candidate'):
        from .dress import PROFILE, validate
        if value.get('task_id')!='D3.4' or value.get('profile') != PROFILE:raise ValueError('Dress identity')
        base={k:v for k,v in value.items() if k!='dress'};base['profile']=profile_id('D3.4')
        validate_contract(base);validate(value['dress'],value);return value
    if value.get('profile') in ('d3.2-workshop-interior-v2-candidate',):
        if value.get('task_id') != 'D3.2':
            raise ValueError('Interior profile identity')
        validate_contract({**value, 'profile': profile_id('D3.2')})
        return value
    if 'image_horse' in value or value.get('profile')=='d3.5-horse-images-v1-candidate':
        from .horse_images import PROFILE, validate
        if value.get('task_id')!='D3.5' or value.get('profile')!=PROFILE:raise ValueError('Image horse profile identity')
        base={k:v for k,v in value.items() if k!='image_horse'};base['profile']=profile_id('D3.5')
        validate_contract(base);validate(value['image_horse'],value)
        return value
    from .landscape_policy import is_landscape, validate_landscape
    if is_landscape(value):
        return validate_landscape(value)
    template = contract(value.get('task_id'))
    if set(value) != set(template): raise ValueError('Unexpected contract fields')
    for key in ('profile', 'kind', 'coordinates'):
        if value[key] != template[key]: raise ValueError('Contract identity/coordinate mismatch')
    if value['benchmark_eligible'] is not False:
        raise ValueError('Public candidate contracts cannot self-declare qualification')
    limits = value['limits']
    if set(limits) != set(template['limits']): raise ValueError('Unexpected limits')
    for key, maximum in template['limits'].items():
        number(limits[key], 0 if key=='bones' else 1, maximum)
        if key != 'coordinate' and type(limits[key]) is not int: raise ValueError('Integral limit required')
    timeline = value['timeline']
    if set(timeline) != {'fps', 'origin_frame', 'interval'}: raise ValueError('Timeline fields')
    number(timeline['fps'], 1, 240); number(timeline['origin_frame'], -100000, 100000)
    if type(timeline['interval']) is not list or len(timeline['interval']) != 2: raise ValueError('Time interval')
    a, b = timeline['interval']; number(a, 0, 3600); number(b, a, 3600)
    if value['task_id'] in TASKS[:3] and [a, b] != [0., 0.]: raise ValueError('Static/configuration task cannot score animation')
    components = value['components']
    if type(components) is not list or len(set(components)) != len(components): raise ValueError('Component inventory')
    for name in components: identifier(name)
    if type(value['controls']) is not dict: raise ValueError('Control inventory')
    if value['task_id'] in TASKS[:2] and value['controls']: raise ValueError('Static tasks have no edit controls')
    for name, spec in value['controls'].items():
        identifier(name)
        if set(spec) != {'min', 'max', 'default', 'unit'}: raise ValueError('Control spec fields')
        number(spec['min']); number(spec['max'], spec['min']); number(spec['default'], spec['min'], spec['max'])
        if spec['unit'] not in ('radians', 'metres', 'degrees', 'normalized'): raise ValueError('Control unit')
    render = value['render']
    if set(render) != set(template['render']): raise ValueError('Render policy fields')
    for key in ('blender', 'engine', 'view_transform', 'seed'):
        if render[key] != template['render'][key]: raise ValueError('Unsupported render policy')
    if render['device'] not in ('CPU', 'CUDA'): raise ValueError('Render device')
    for key, maximum in [('samples', 4096), ('cpu_threads', 32)]:
        if type(render[key]) is not int: raise ValueError('Integral render setting')
        number(render[key], 1, maximum)
    if type(render['resolution']) is not list or len(render['resolution']) != 2: raise ValueError('Resolution')
    for n in render['resolution']:
        if type(n) is not int: raise ValueError('Integral resolution')
        number(n, 16, 4096)
    if value['canonical_rig'] is not None:
        raise ValueError('Current tasks do not prescribe a canonical rig')
    lighting = value['lighting']
    if type(lighting) is not dict or set(lighting) != {'world', 'areas'}: raise ValueError('Lighting policy')
    def vector(v, lo, hi):
        if type(v) is not list or len(v) != 3: raise ValueError('Lighting vector')
        for x in v: number(x, lo, hi)
    vector(lighting['world'], 0, 1)
    if type(lighting['areas']) is not list or len(lighting['areas']) > 32: raise ValueError('Lighting count')
    for light in lighting['areas']:
        if type(light) is not dict or set(light) != {'position','target','energy','size','color'}: raise ValueError('Area light fields')
        vector(light['position'], -1e6, 1e6); vector(light['target'], -1e6, 1e6); vector(light['color'], 0, 1)
        number(light['energy'], 0, 1e8); number(light['size'], .001, 1e4)
    for field in ('cameras', 'evidence', 'supplied_assets'):
        if type(value[field]) is not list: raise ValueError('Expected manifest list: ' + field)
    finite_tree(value)
    return value


def validate_mapping(value, spec):
    validate_contract(spec)
    if type(value) is not dict or set(value) != {'version', 'task_id', 'components', 'controls'}:
        raise ValueError('Mapping fields')
    if value['version'] != MAPPING_VERSION or value['task_id'] != spec['task_id']: raise ValueError('Mapping identity')
    if type(value['components']) is not dict or set(value['components']) != set(spec['components']):
        raise ValueError('Component mapping inventory')
    for selectors in value['components'].values():
        if type(selectors) is not list or not selectors: raise ValueError('Empty component')
        for selector in selectors:
            if type(selector) is not dict or set(selector) != {'object', 'polygons'}: raise ValueError('Component selector')
            if type(selector['object']) is not str or not 1 <= len(selector['object']) <= 256: raise ValueError('Object name')
            indices = selector['polygons']
            if indices is not None and (type(indices) is not list or not indices or
                any(type(i) is not int or i < 0 for i in indices) or len(set(indices)) != len(indices)):
                raise ValueError('Polygon selector')
    if type(value['controls']) is not dict or set(value['controls']) != set(spec['controls']): raise ValueError('Control mapping inventory')
    targets = set()
    for target in value['controls'].values():
        if type(target) is not dict or set(target) != {'object', 'data_path', 'index'}: raise ValueError('Control target fields')
        if type(target['object']) is not str or not 1 <= len(target['object']) <= 256: raise ValueError('Control object')
        path = target['data_path']
        if type(path) is not str or not CHANNEL.fullmatch(path): raise ValueError('Unsupported control data path')
        index = target['index']
        if path.startswith('['):
            if index is not None: raise ValueError('Custom scalar property has no index')
        elif type(index) is not int or not 0 <= index < (4 if path.endswith('rotation_quaternion') else 3):
            raise ValueError('Control channel index')
        key = (target['object'], path, index)
        if key in targets: raise ValueError('Controls cannot alias the same channel')
        targets.add(key)
    finite_tree(value)
    return value


def validate_queries(queries, spec):
    validate_contract(spec)
    if type(queries) is not list or not 1 <= len(queries) <= spec['limits']['samples']: raise ValueError('Query count')
    names = set()
    for query in queries:
        if type(query) is not dict or set(query) != {'id', 'time', 'controls'}: raise ValueError('Query fields')
        name = identifier(query['id'])
        if name in names: raise ValueError('Duplicate query ID')
        names.add(name)
        number(query['time'], *spec['timeline']['interval'])
        if type(query['controls']) is not dict or not set(query['controls']) <= set(spec['controls']): raise ValueError('Unknown query controls')
        for key, n in query['controls'].items(): number(n, spec['controls'][key]['min'], spec['controls'][key]['max'])
        if spec['task_id'] == 'D3.3' and set(query['controls']) != set(spec['controls']): raise ValueError('Robot query must specify all controls')
    if spec.get('profile') in ('d3.4-dress-scenarios-v1-candidate', 'd3.4-dress-reconstruction-v2-candidate'):
        from .dress import validate_queries as dress_queries
        dress_queries(queries)
    return queries

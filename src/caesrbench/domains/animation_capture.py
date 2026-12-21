"""Independent data-only animation boundary. No submitted code is imported here.

Development v1 stores numeric arrays in bounded JSON. Quaternion order is w,x,y,z;
roots map asset-local coordinates to the fixed metric world frame.
"""
import hashlib
import json
import math
from .mesh_scene import parse_json, validate_capture as validate_mesh, _rigid

MAX_BYTES = 512 * 1024 * 1024
VERSION = 'd2-animation-v1'


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def asset_digest(asset):
    return hashlib.sha256(canonical_bytes({'scene': asset['scene'], 'rig': asset.get('rig')})).hexdigest()


def _keys(value, keys):
    if type(value) is not dict or set(value) != set(keys.split()):
        raise ValueError('Unexpected or missing animation fields')


def number(value):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('Animation requires finite numeric values')
    return value


def vector(value, size):
    if type(value) is not list or len(value) != size:
        raise ValueError('Animation vector shape mismatch')
    for v in value:
        number(v)


def quaternion(value):
    vector(value, 4)
    if abs(sum(v*v for v in value)-1) > 1e-6:
        raise ValueError('Quaternion must have unit norm')


def validate_assets(assets):
    if type(assets) is not dict or not assets:
        raise ValueError('Missing trusted asset inventory')
    for asset_id, asset in assets.items():
        if type(asset_id) is not str or not asset_id:
            raise ValueError('Invalid asset ID')
        if asset.get('sha256') != asset_digest(asset):
            raise ValueError('Public asset digest mismatch')
        if asset['scene'].get('version') not in ('mesh-capture-v1-dev', 'mesh-capture-v5-procedural-dev', 'mesh-capture-v6-image-dev'):
            raise ValueError('Animation requires self-contained numeric mesh assets')
        validate_mesh(asset['scene'], [])
        rig = asset.get('rig')
        if rig is None:
            continue
        corrective=rig.get('backend')=='pose-corrective-lbs-v1'
        _keys(rig, 'backend joints weights'+(' pose_correctives' if corrective else ''))
        if rig['backend'] not in ('linear-blend-skinning-v1','pose-corrective-lbs-v1'):
            raise ValueError('Unsupported trusted rig backend; native model conversion is required')
        if type(rig['joints']) is not list or not rig['joints']:
            raise ValueError('Rig requires ordered joints')
        names = set()
        for i, joint in enumerate(rig['joints']):
            _keys(joint, 'name parent rest kind axis limits')
            name = joint['name']
            if type(name) is not str or not name or name in names:
                raise ValueError('Duplicate or invalid joint name')
            names.add(name)
            if type(joint['parent']) is not int or not -1 <= joint['parent'] < i:
                raise ValueError('Joint parents must precede children')
            _rigid(joint['rest'])
            if joint['kind'] not in ('fixed', 'rotation', 'revolute', 'prismatic'):
                raise ValueError('Unknown joint kind')
            vector(joint['axis'], 3)
            if joint['kind'] in ('revolute', 'prismatic') and abs(sum(x*x for x in joint['axis'])-1)>1e-6:
                raise ValueError('Scalar joint axis must be unit length')
            if joint['limits'] is not None:
                vector(joint['limits'], 2)
                if joint['kind'] not in ('revolute', 'prismatic') or joint['limits'][0]>joint['limits'][1]:
                    raise ValueError('Invalid joint limits')
        vertices = sum(len(m['vertices']) for m in asset['scene']['meshes'])
        if corrective:
            bases=rig['pose_correctives']
            rotations={j['name'] for j in rig['joints'] if j['kind']=='rotation'}
            if type(bases) is not dict or not set(bases)<=rotations:
                raise ValueError('Pose corrective basis must bind declared rotational joints')
            for basis in bases.values():
                if type(basis) is not list or len(basis)!=vertices:
                    raise ValueError('Pose corrective vertex count mismatch')
                for xyz in basis:
                    if type(xyz) is not list or len(xyz)!=3:
                        raise ValueError('Pose corrective coordinate shape mismatch')
                    for row in xyz: vector(row,9)
        if type(rig['weights']) is not list or len(rig['weights']) != vertices:
            raise ValueError('Skin weight vertex count mismatch')
        for weights in rig['weights']:
            vector(weights, len(rig['joints']))
            if any(w < 0 for w in weights) or abs(sum(weights)-1)>1e-6:
                raise ValueError('Skin weights must be nonnegative and sum to one')
    return assets


def validate_capture(capture, contract, assets):
    validate_assets(assets)
    _keys(capture, 'version interval bindings')
    if capture['version'] != VERSION:
        raise ValueError('Unsupported animation version')
    vector(capture['interval'], 2)
    if capture['interval'][0] >= capture['interval'][1] or capture['interval'] != contract['interval']:
        raise ValueError('Animation interval must equal the case interval')
    partial = contract.get('design_version') == 'd2.5-traffic-scene-v2' and contract.get('task_id') == 'D2.5'
    expected = {v['target_id']: v['asset_id'] for v in contract['targets']}
    if len(expected) != len(contract['targets']):
        raise ValueError('Duplicate contract target')
    if type(capture['bindings']) is not list or (not partial and len(capture['bindings']) != len(expected)):
        raise ValueError('Every target requires exactly one motion binding')
    seen = set()
    for b in capture['bindings']:
        _keys(b, 'target_id asset_id asset_sha256 times translations quaternions joints' +
              (' active_intervals' if partial and 'active_intervals' in b else ''))
        target = b['target_id']
        if type(target) is not str or target not in expected or target in seen:
            raise ValueError('Unknown or duplicate target identity')
        seen.add(target)
        if b['asset_id'] != expected[target] or b['asset_id'] not in assets:
            raise ValueError('Target bound to incorrect asset')
        asset = assets[b['asset_id']]
        if b['asset_sha256'] != asset['sha256']:
            raise ValueError('Motion asset hash mismatch')
        ts = b['times']
        if type(ts) is not list or len(ts)<2:
            raise ValueError('Motion needs at least interval endpoints')
        for t in ts:
            number(t)
        if any(a>=z for a,z in zip(ts,ts[1:])) or not capture['interval'][0]<=ts[0]<ts[-1]<=capture['interval'][1]:
            raise ValueError('Motion knots must strictly increase within interval')
        if not partial and (ts[0] != capture['interval'][0] or ts[-1] != capture['interval'][1]):
            raise ValueError('Motion knots must span interval')
        if partial:
            if asset.get('rig') is not None or len(ts)>10000:
                raise ValueError('Traffic requires rigid assets and at most 10000 knots per actor')
            intervals=b.get('active_intervals', [[ts[0],ts[-1]]])
            if type(intervals) is not list or not intervals:
                raise ValueError('Active intervals must be nonempty')
            previous=None
            for interval in intervals:
                vector(interval,2)
                if not ts[0]<=interval[0]<interval[1]<=ts[-1] or (previous is not None and interval[0]<=previous):
                    raise ValueError('Active intervals must be ordered, disjoint and inside knots')
                previous=interval[1]
        for key, validator in [('translations', lambda v: vector(v,3)), ('quaternions', quaternion)]:
            if type(b[key]) is not list or len(b[key]) != len(ts):
                raise ValueError('Motion channel shape mismatch')
            for value in b[key]:
                validator(value)
        if partial and any(abs(v)>1e6 for row in b['translations'] for v in row):
            raise ValueError('Traffic translations exceed the disclosed 1000000 metre numeric bound')
        joints = {j['name']:j for j in (asset.get('rig') or {}).get('joints',[]) if j['kind']!='fixed'}
        if type(b['joints']) is not dict or set(b['joints']) != set(joints):
            raise ValueError('Joint channels do not match immutable rig')
        for name, values in b['joints'].items():
            if type(values) is not list or len(values)!=len(ts):
                raise ValueError('Joint knot count mismatch')
            j=joints[name]
            for value in values:
                if j['kind']=='rotation':
                    quaternion(value)
                else:
                    number(value)
                    if j['limits'] is not None and not j['limits'][0]<=value<=j['limits'][1]:
                        raise ValueError('Joint exceeds declared hard limits')
    if contract.get('task_id') == 'D2.2' and contract.get('motion_policy', {}).get('version') == 'd2.2-bounded-curves-v1':
        from .animation_contact_policy import validate_motion_budget
        validate_motion_budget(capture, assets)
    return capture


def parse_capture(data, contract, assets):
    if type(data) is not bytes or not 0<len(data)<=MAX_BYTES:
        raise ValueError('Animation capture exceeds byte budget')
    return validate_capture(parse_json(data), contract, assets)


BINARY_VERSION = 'd2-animation-binary-v1'


def write_capture_directory(capture, output_dir, *, metadata_name='capture.json'):
    """Untrusted exporter. Judge must independently load and validate every byte."""
    from pathlib import Path
    import struct
    root=Path(output_dir);root.mkdir(parents=True,exist_ok=True)
    motion=root/'motion';motion.mkdir(exist_ok=False)
    total=0;counter=0
    def encode(values, shape):
        nonlocal total,counter
        flat=values if len(shape)==1 else [n for row in values for n in row]
        data=struct.pack('<'+'d'*len(flat),*flat)
        total+=len(data)
        if total>MAX_BYTES:raise ValueError('Capture exceeds aggregate byte budget')
        name=f'motion/{counter:08d}.f64';counter+=1
        (root/name).write_bytes(data)
        return {'path':name,'dtype':'<f8','shape':shape,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
    result={'version':BINARY_VERSION,'interval':capture['interval'],'bindings':[]}
    for b in capture['bindings']:
        k=len(b['times'])
        record={name:b[name] for name in ('target_id','asset_id','asset_sha256')}
        if 'active_intervals' in b:record['active_intervals']=b['active_intervals']
        for name,shape in [('times',[k]),('translations',[k,3]),('quaternions',[k,4])]:
            record[name]=encode(b[name],shape)
        record['joints']={name:encode(values,[k,4] if isinstance(values[0],list) else [k]) for name,values in b['joints'].items()}
        result['bindings'].append(record)
    metadata=canonical_bytes(result)
    if total+len(metadata)>MAX_BYTES:raise ValueError('Capture exceeds aggregate byte budget')
    path=root/metadata_name
    with path.open('xb') as stream:stream.write(metadata)
    return path


def load_capture(path, contract, assets):
    """Load bounded numeric JSON or binary arrays without trusting file headers.

    Every file in the capture directory must be declared and ordinary. Array
    dimensions and exact byte products are checked before reading or decoding.
    """
    import os
    from pathlib import Path, PurePosixPath
    import stat
    import struct
    path=Path(path)
    if path.is_dir():path=path/'capture.json'
    root=path.parent
    if root.is_symlink() or path.is_symlink():raise ValueError('Capture links are forbidden')
    files={};total=0
    for directory,dirs,names in os.walk(root,followlinks=False):
        for name in dirs:
            p=Path(directory)/name
            if p.is_symlink():raise ValueError('Capture directory links are forbidden')
        for name in names:
            p=Path(directory)/name;info=p.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise ValueError('Capture requires ordinary unlinked files')
            total+=info.st_size
            if total>MAX_BYTES:raise ValueError('Capture exceeds aggregate byte budget')
            files[p.relative_to(root).as_posix()]=info.st_size
    def read(name,limit):
        parts=PurePosixPath(name).parts
        if not parts or PurePosixPath(name).is_absolute() or any(p in ('.','..') for p in parts) or '\\' in name:
            raise ValueError('Unsafe capture array path')
        parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            for part in parts[:-1]:
                nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
                os.close(parent);parent=nxt
            fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
        finally:os.close(parent)
        with os.fdopen(fd,'rb') as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>limit:
                raise ValueError('Unsafe or oversized capture file')
            data=stream.read(limit+1)
            if len(data)>limit or len(data)!=info.st_size:raise ValueError('Capture file size mismatch')
            return data
    raw=read(path.name,MAX_BYTES)
    metadata=parse_json(raw)
    if type(metadata) is not dict:
        raise ValueError('Animation capture metadata must be an object')
    if metadata.get('version')!=BINARY_VERSION:
        if set(files)!={path.name}:raise ValueError('Unexpected JSON capture files')
        return parse_capture(raw,contract,assets)
    _keys(metadata,'version interval bindings')
    if type(metadata['bindings']) is not list:raise ValueError('Invalid binary binding list')
    used={path.name}
    def decode(desc,expected):
        _keys(desc,'path dtype shape bytes sha256')
        name=desc['path']
        if type(name) is not str or not name.startswith('motion/') or name in used or name not in files:
            raise ValueError('Unknown, aliased or unsafe capture array')
        shape=desc['shape']
        if type(shape) is not list or len(shape)!=len(expected):raise ValueError('Array rank mismatch')
        if desc['dtype'] not in ('<f4','<f8'):raise ValueError('Unsupported numeric array dtype')
        width=4 if desc['dtype']=='<f4' else 8
        count=1
        for dim,want in zip(shape,expected):
            if type(dim) is not int or dim<1 or (want is not None and dim!=want) or dim>MAX_BYTES//width//count:
                raise ValueError('Array dimensions exceed shape/byte budget')
            count*=dim
        if type(desc['bytes']) is not int or desc['bytes']!=count*width or files[name]!=count*width:
            raise ValueError('Array dtype or exact byte size mismatch')
        data=read(name,count*width)
        if hashlib.sha256(data).hexdigest()!=desc['sha256']:raise ValueError('Array digest mismatch')
        used.add(name)
        flat=[v[0] for v in struct.iter_unpack('<f' if width==4 else '<d',data)]
        for v in flat:number(v)
        return flat if len(shape)==1 else [flat[i:i+shape[1]] for i in range(0,len(flat),shape[1])]
    result={'version':VERSION,'interval':metadata['interval'],'bindings':[]}
    for b in metadata['bindings']:
        _keys(b,'target_id asset_id asset_sha256 times translations quaternions joints'+(' active_intervals' if 'active_intervals' in b else ''))
        record={key:b[key] for key in ('target_id','asset_id','asset_sha256')}
        if 'active_intervals' in b:record['active_intervals']=b['active_intervals']
        record['times']=decode(b['times'],[None]);k=len(record['times'])
        record['translations']=decode(b['translations'],[k,3]);record['quaternions']=decode(b['quaternions'],[k,4])
        if type(b['joints']) is not dict:raise ValueError('Invalid binary joint mapping')
        if type(b['asset_id']) is not str or b['asset_id'] not in assets:raise ValueError('Unknown binary asset')
        joints={j['name']:j for j in (assets[b['asset_id']].get('rig') or {}).get('joints',[]) if j['kind']!='fixed'}
        if set(b['joints'])!=set(joints):raise ValueError('Binary joint inventory mismatch')
        record['joints']={name:decode(desc,[k,4] if joints[name]['kind']=='rotation' else [k]) for name,desc in b['joints'].items()}
        result['bindings'].append(record)
    if used!=set(files):raise ValueError('Undeclared capture files')
    return validate_capture(result,contract,assets)

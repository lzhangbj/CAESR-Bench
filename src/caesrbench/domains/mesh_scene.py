"""Independent, standard-library validator for data-only development captures.

No Blender imports, task generator imports, file references, or code execution.
Keep this boundary independent from the SDK running alongside submitted Python.
"""
import json
import math
if __package__:
    from .camera_projection import check_projection
    from .scene_limits import PACKAGE_BYTES,CAPTURE_BYTES,VERTICES,TRIANGLES
else:
    from camera_projection import check_projection
    from scene_limits import PACKAGE_BYTES,CAPTURE_BYTES,VERTICES,TRIANGLES

MAX_BYTES = CAPTURE_BYTES


def _keys(obj, expected):
    if type(obj) is not dict or set(obj)!=set(expected.split()):
        raise ValueError('Unexpected or missing capture fields')


def _number(value, low, high):
    try:valid=type(value) in (int,float) and math.isfinite(value) and low<=value<=high
    except OverflowError:valid=False
    if not valid:
        raise ValueError('Invalid or out-of-range capture number')
    return value


def _list(value, minimum, maximum):
    if type(value) is not list or len(value)<minimum or (maximum is not None and len(value)>maximum):
        raise ValueError('Invalid capture list length')
    return value


def _vector(value, low, high, size=3):
    for item in _list(value,size,size):
        _number(item,low,high)


def _rigid(matrix):
    _list(matrix,4,4)
    for row in matrix:
        _vector(row,-math.inf,math.inf,4)
    if matrix[3]!=[0,0,0,1]:
        raise ValueError('Transform must be affine')
    rows = [row[:3] for row in matrix[:3]]
    for i in range(3):
        for j in range(3):
            if abs(sum(rows[i][k]*rows[j][k] for k in range(3))-(i==j))>1e-5:
                raise ValueError('Transform must be rigid')
    a,b,c = rows
    determinant = a[0]*(b[1]*c[2]-b[2]*c[1])-a[1]*(b[0]*c[2]-b[2]*c[0])+a[2]*(b[0]*c[1]-b[1]*c[0])
    if abs(determinant-1)>1e-5:
        raise ValueError('Reflected transform is unsupported')


def validate_camera(camera, *, width=512, height=512):
    _keys(camera,'id fx fy cx cy skew distortion world_from_camera')
    if type(camera['id']) is not str or not 1<=len(camera['id'])<=128:
        raise ValueError('Camera ID must be a bounded nonempty string')
    for key in ('fx','fy'):
        _number(camera[key],0,math.inf)
        if camera[key]<=0:raise ValueError('Focal length must be positive')
    for key in ('cx','cy'):
        _number(camera[key],-math.inf,math.inf)
    _number(camera['skew'],-math.inf,math.inf)
    _vector(camera['distortion'],-math.inf,math.inf,5)
    _rigid(camera['world_from_camera'])
    try:check_projection(camera,width=width,height=height)
    except (OverflowError,ZeroDivisionError) as exc:
        raise ValueError('Camera projection has nonfinite numerical arithmetic') from exc
    return camera


def validate_capture(scene, camera_ids, *, shared_intrinsics=True, image_sizes=None):
    if type(scene) is not dict:
        raise ValueError('Capture must be an object')
    human=scene.get('version')=='mesh-capture-v3-human-dev'
    pbr=scene.get('version')=='mesh-capture-v4-pbr-dev'
    procedural=scene.get('version')=='mesh-capture-v5-procedural-dev'
    embedded=scene.get('version')=='mesh-capture-v6-image-dev'
    textured=embedded or scene.get('version') in ('mesh-capture-v2-dev','mesh-capture-v3-human-dev','mesh-capture-v4-pbr-dev')
    _keys(scene,'version meshes materials lights environment cameras'+(' textures' if textured else '')+(' human' if human else ''))
    if scene['version'] not in ('mesh-capture-v1-dev','mesh-capture-v2-dev','mesh-capture-v3-human-dev','mesh-capture-v4-pbr-dev','mesh-capture-v5-procedural-dev','mesh-capture-v6-image-dev'):
        raise ValueError('Unknown capture version')
    textures=_list(scene['textures'],0,None) if textured else []
    if embedded:
        from .embedded_textures import validate
        validate(textures)
    elif textures:
        if __package__:
            from .texture_assets import validate_metadata
        else:
            from texture_assets import validate_metadata
        validate_metadata(textures)
    materials = _list(scene['materials'],1,None)
    for material in materials:
        _keys(material,'color roughness metallic'+(' texture' if textured else '')+
              (' orm_texture normal_texture normal_strength' if pbr else '')+(' procedural' if procedural else ''))
        if procedural:
            if __package__:
                from .procedural_materials import validate_texture
            else:
                from procedural_materials import validate_texture
            validate_texture(material['procedural'])
        _vector(material['color'],0,1)
        _number(material['roughness'],0,1)
        _number(material['metallic'],0,1)
        if textured and material['texture'] is not None and (type(material['texture']) is not int or not 0<=material['texture']<len(textures)):
            raise ValueError('Invalid material texture index')
        if pbr:
            for key in ('orm_texture','normal_texture'):
                if material[key] is not None and (type(material[key]) is not int or not 0<=material[key]<len(textures)):
                    raise ValueError('Invalid PBR texture index')
            _number(material['normal_strength'],0,10)
            if material['normal_texture'] is None and material['normal_strength']!=1:
                raise ValueError('Absent normal texture requires default strength')
            if material['orm_texture'] is not None and (material['roughness']!=1 or material['metallic']!=1):
                raise ValueError('ORM texture requires unit roughness and metallic factors')
    total_v = total_t = 0
    lower = [math.inf]*3
    upper = [-math.inf]*3
    for mesh in _list(scene['meshes'],1,None):
        _keys(mesh,'vertices triangles materials normals'+(' uvs' if textured else '')+(' rest_coordinates' if procedural else ''))
        vertices = _list(mesh['vertices'],3,VERTICES)
        triangles = _list(mesh['triangles'],1,TRIANGLES)
        total_v += len(vertices)
        total_t += len(triangles)
        _list(mesh['materials'],len(triangles),len(triangles))
        _list(mesh['normals'],len(triangles),len(triangles))
        if procedural:
            for corners in _list(mesh['rest_coordinates'],len(triangles),len(triangles)):
                for coordinate in _list(corners,3,3):
                    _vector(coordinate,-1e4,1e4)
        uvs=mesh['uvs'] if textured else None
        if uvs is not None:
            for corners in _list(uvs,len(triangles),len(triangles)):
                for uv in _list(corners,3,3):
                    _vector(uv,-math.inf,math.inf,2)
        for vertex in vertices:
            _vector(vertex,-math.inf,math.inf)
            for d in range(3):
                lower[d] = min(lower[d],vertex[d])
                upper[d] = max(upper[d],vertex[d])
        for triangle, material, normals in zip(triangles,mesh['materials'],mesh['normals']):
            _list(triangle,3,3)
            if any(type(i) is not int or not 0<=i<len(vertices) for i in triangle) or len(set(triangle))!=3:
                raise ValueError('Invalid triangle indices')
            if type(material) is not int or not 0<=material<len(materials):
                raise ValueError('Invalid material index')
            map_keys=('texture','orm_texture','normal_texture') if pbr else ('texture',)
            if textured and any(materials[material][key] is not None for key in map_keys) and uvs is None:
                raise ValueError('Textured surfaces require per-corner UV coordinates')
            a,b,c = (vertices[i] for i in triangle)
            u,v = ([b[k]-a[k] for k in range(3)],[c[k]-a[k] for k in range(3)])
            cross = [u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]]
            area_squared=sum(x*x for x in cross)
            edge_scale=max(abs(x) for x in u+v)
            if not math.isfinite(area_squared) or area_squared<=0 or not math.isfinite(edge_scale) or edge_scale<=0:
                raise ValueError('Degenerate triangle or nonfinite geometric arithmetic')
            un,vn=([x/edge_scale for x in u],[x/edge_scale for x in v])
            relative_cross=[un[1]*vn[2]-un[2]*vn[1],un[2]*vn[0]-un[0]*vn[2],un[0]*vn[1]-un[1]*vn[0]]
            if sum(x*x for x in relative_cross)<=1e-24:
                raise ValueError('Degenerate triangle or nonfinite geometric arithmetic')
            for normal in _list(normals,3,3):
                _vector(normal,-1,1)
                if abs(sum(x*x for x in normal)-1)>1e-4:
                    raise ValueError('Normals must have unit length')
    extent=max(upper[k]-lower[k] for k in range(3))
    if not math.isfinite(extent) or extent<=0:
        raise ValueError('Scene extent must be finite and positive')
    for light in _list(scene['lights'],0,None):
        _keys(light,'kind matrix color power size size_y')
        if light['kind'] not in ('POINT','AREA'):
            raise ValueError('Unsupported light')
        _rigid(light['matrix'])
        _vector(light['color'],0,1)
        _number(light['power'],0,math.inf)
        _number(light['size'],0,math.inf)
        _number(light['size_y'],0,math.inf)
        if light['kind']=='AREA' and min(light['size'],light['size_y'])<=0:
            raise ValueError('Area light dimensions must be positive')
    environment = scene['environment']
    _keys(environment,'color strength')
    _vector(environment['color'],0,1)
    _number(environment['strength'],0,math.inf)
    cameras = _list(scene['cameras'],len(camera_ids),len(camera_ids))
    seen = set()
    shared = None
    for camera in cameras:
        size = (image_sizes or {}).get(camera.get('id'), (512, 512))
        if len(size)!=2 or any(type(x) is not int or x<=0 for x in size):
            raise ValueError('Invalid observation dimensions')
        validate_camera(camera,width=size[0],height=size[1])
        if type(camera['id']) is not str or camera['id'] not in camera_ids or camera['id'] in seen:
            raise ValueError('Invalid/duplicate camera ID')
        seen.add(camera['id'])
        intrinsics = [camera[k] for k in ('fx','fy','cx','cy','skew','distortion')]
        if shared_intrinsics and shared is not None and shared!=intrinsics:
            raise ValueError('All observation cameras must share intrinsics')
        shared = intrinsics
    return scene


def parse_capture(data, camera_ids, *, shared_intrinsics=True, image_sizes=None):
    if type(data) is not bytes or not 0<len(data)<=MAX_BYTES:
        raise ValueError('Capture byte limit')
    result=validate_capture(parse_json(data),camera_ids,shared_intrinsics=shared_intrinsics,image_sizes=image_sizes)
    if len(data)+sum(t['bytes'] for t in result.get('textures',[]))>CAPTURE_BYTES:
        raise ValueError('Capture exceeds preparation workspace capacity')
    return result


def parse_camera(data):
    if type(data) is not bytes or not 0<len(data)<=PACKAGE_BYTES:
        raise ValueError('Custom camera JSON exceeds package byte budget')
    return validate_camera(parse_json(data))


def parse_json(data):
    def pairs(items):
        result = {}
        for key,value in items:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key]=value
        return result
    try:
        return json.loads(data,object_pairs_hook=pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    except (RecursionError,UnicodeError,json.JSONDecodeError) as exc:
        raise ValueError('Invalid capture JSON') from exc

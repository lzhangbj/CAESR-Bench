"""Fixed calibrated perspective/orthographic cameras for D3 construction."""
from caesrbench.tasks.d3_construction.contract import identifier, number
from caesrbench.domains.mesh_scene import validate_camera as validate_pinhole, _rigid


def validate_camera(camera,resolution):
    if type(camera) is not dict:raise ValueError('Camera must be an object')
    identifier(camera.get('id'))
    if [camera.get('width'),camera.get('height')]!=resolution:raise ValueError('Camera resolution differs from policy')
    for n in resolution:
        if type(n) is not int:raise ValueError('Integral resolution required')
        number(n,16,4096)
    model=camera.get('projection','perspective')
    if model=='perspective':
        fields=('id','fx','fy','cx','cy','skew','distortion','world_from_camera')
        if set(camera)-set(fields)-{'projection','width','height','clip_start','clip_end'}:raise ValueError('Unexpected perspective camera fields')
        validate_pinhole({k:camera[k] for k in fields},width=resolution[0],height=resolution[1])
        if camera['skew']!=0 or any(camera['distortion']) or abs(camera['fx']-camera['fy'])>1e-6:
            raise ValueError('Rectified square-pixel camera required')
    elif model=='orthographic':
        if set(camera)-{'id','projection','width','height','world_from_camera','ortho_scale','clip_start','clip_end'}:
            raise ValueError('Unexpected orthographic camera fields')
        _rigid(camera['world_from_camera']);number(camera['ortho_scale'],.0001,1e6)
    else:raise ValueError('Unsupported projection')
    near=camera.get('clip_start',.001);far=camera.get('clip_end',100000.)
    number(near,.000001,1000);number(far,near+1e-6,1e7)
    return camera


def set_camera(scene,record):
    import bpy
    from mathutils import Matrix
    validate_camera(record,[record['width'],record['height']])
    name='_caesrbench_render_camera'
    obj=bpy.data.objects.get(name)
    if obj is not None and obj.type!='CAMERA':raise ValueError('Reserved camera name collision')
    if obj is None:
        obj=bpy.data.objects.new(name,bpy.data.cameras.new(name));scene.collection.objects.link(obj)
    camera=obj.data
    camera.sensor_fit='HORIZONTAL';camera.sensor_width=36
    camera.shift_x=camera.shift_y=0
    if record.get('projection')=='orthographic':
        camera.type='ORTHO';camera.ortho_scale=record['ortho_scale']
    else:
        camera.type='PERSP';camera.lens=record['fx']*36/record['width']
        camera.shift_x=(record['width']/2-record['cx'])/record['width']
        camera.shift_y=(record['cy']-record['height']/2)/record['width']
    camera.clip_start=record.get('clip_start',.001);camera.clip_end=record.get('clip_end',100000.)
    camera.dof.use_dof=False
    matrix=Matrix(record['world_from_camera'])
    for row in range(3):matrix[row][1]*=-1;matrix[row][2]*=-1
    obj.matrix_world=matrix;scene.camera=obj
    scene.render.resolution_x=record['width'];scene.render.resolution_y=record['height']
    bpy.context.view_layer.update()
    return obj

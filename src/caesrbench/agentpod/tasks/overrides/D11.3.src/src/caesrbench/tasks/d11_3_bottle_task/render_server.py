"""Blender 4.5.3, Cycles CUDA, eight samples and GPU OIDN; no diagnostic replies."""
import bpy,json,sys,time
from pathlib import Path
import numpy as np
from mathutils import Matrix
sys.path.insert(0, str(Path(__file__).resolve().parent))
from camera_rig import CAMERAS, camera_world_matrix
assert bpy.app.version==(4,5,3)
binding_path,directory=sys.argv[sys.argv.index('--')+1:];binding=json.loads(Path(binding_path).read_text());directory=Path(directory)
scene=bpy.context.scene;scene.render.engine='CYCLES';scene.cycles.device='GPU';scene.cycles.samples=8;scene.cycles.seed=17
scene.cycles.use_adaptive_sampling=False;scene.cycles.use_denoising=True;scene.cycles.denoiser='OPENIMAGEDENOISE';scene.cycles.denoising_use_gpu=True
prefs=bpy.context.preferences.addons['cycles'].preferences;prefs.compute_device_type='CUDA';prefs.get_devices()
gpus=[d for d in prefs.devices if d.type=='CUDA'];assert len(gpus)==1
for d in prefs.devices:d.use=d.type=='CUDA'
scene.render.threads_mode='FIXED';scene.render.threads=8;scene.render.use_persistent_data=True
scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGB';scene.render.image_settings.compression=0
scene.render.use_multiview=True;scene.render.views_format='MULTIVIEW';scene.render.image_settings.views_format='INDIVIDUAL'
assert set(binding['cameras']) == set(CAMERAS), 'Rebuild the three-view scene asset'
scene.render.resolution_x=960;scene.render.resolution_y=720;scene.render.resolution_percentage=100
for view in scene.render.views:view.use=False
for i,name in enumerate(CAMERAS):
    camera=bpy.data.objects[binding['cameras'][name]];camera.name='Rig_'+name
    v=scene.render.views[i] if i<len(scene.render.views) else scene.render.views.new(name);v.name=name;v.use=True;v.camera_suffix='_'+name;v.file_suffix='_'+name
scene.camera=bpy.data.objects['Rig_left_gripper'];scene.render.filepath=str(directory/'bundle.png')
meta=np.array(binding['meta']);angles=np.arange(17)*2*np.pi/16;levels=np.array([0,0.03,0.065,0.1,0.135,0.17])
wall=bpy.data.objects[binding['wall']]
def radial(shell,angle,z):
    values=np.zeros((6,17));values[1:5,:16]=shell;values[:,-1]=values[:,0]
    angle=np.asarray(angle)%(2*np.pi);z=np.asarray(z)
    angular=np.array([np.interp(angle,angles,row) for row in values]);flat=angular.reshape(6,-1);zz=np.broadcast_to(z,angle.shape).ravel()
    iz=np.clip(np.searchsorted(levels,zz)-1,0,4);weight=np.clip((zz-levels[iz])/(levels[iz+1]-levels[iz]),0,1)
    answer=flat[iz,np.arange(len(zz))]*(1-weight)+flat[iz+1,np.arange(len(zz))]*weight
    return answer.reshape(angle.shape)
def update(s):
    shell=np.array(s['shell']);radius=meta[:,2]+radial(shell,meta[:,0],meta[:,1])
    xyz=np.column_stack((radius*np.cos(meta[:,0]),radius*np.sin(meta[:,0]),meta[:,1]+0.051))
    wall.data.vertices.foreach_set('co',xyz.astype(np.float32).ravel());wall.data.update()
    bpy.data.objects[binding['body']].matrix_world=Matrix(s['bottle_matrix'])@Matrix.Translation((0,0,-0.051))
    bpy.data.objects[binding['cap']].matrix_world=Matrix(s['cap_matrix'])@Matrix.Translation((0,0,-0.237))
    for name,ang,z in binding['markers']:
        r=0.0453+float(radial(shell,np.array(ang),np.array(z)));bpy.data.objects[name].location=(r*np.cos(ang),r*np.sin(ang),z+0.051)
    for name,T in s['robot_matrices'].items():
        if name in binding['robots']:bpy.data.objects[binding['robots'][name]].matrix_world=Matrix(T)
    for side,parts in binding['adapters'].items():
        for name,local in parts:bpy.data.objects[name].matrix_world=Matrix(s['palms'][side])@Matrix(local)
    for name,calibration in binding['calibration'].items():
        bpy.data.objects['Rig_'+name].matrix_world=Matrix(camera_world_matrix(calibration,s['palms']).tolist())
    bpy.context.view_layer.update()
print('D113_READY '+json.dumps(dict(blender=bpy.app.version_string,samples=8,gpu_oidn=True,render_threads=8,png_compression=0,cameras=list(CAMERAS),resolution=[960,720])),flush=True)
for line in sys.stdin:
    state=json.loads(line);update(state);bpy.ops.render.render(write_still=True)
    for name in CAMERAS:(directory/('bundle_'+name+'.png')).replace(directory/(name+'.png'))
    print('D113_RGB '+json.dumps({'ready':True}),flush=True)

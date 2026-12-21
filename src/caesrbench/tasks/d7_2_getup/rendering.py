"""Head-only Blender renderer for the candidate; compiled meshes match physics."""
import os
import copy
from pathlib import Path
import tempfile

import mujoco as mj
from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer


class HeadRenderer:
    def __init__(self, model, directory, *, blender=None, blender_env=None):
        model=copy.copy(model)  # Rendering material normalization must not mutate the physics model.
        directory=Path(directory);directory.mkdir(parents=True,exist_ok=False)
        for i in range(model.nmesh):
            start=model.mesh_vertadr[i];vertices=model.mesh_vert[start:start+model.mesh_vertnum[i]]
            start=model.mesh_faceadr[i];faces=model.mesh_face[start:start+model.mesh_facenum[i]]
            with (directory/(model.mesh(i).name+'.obj')).open('w') as f:
                for v in vertices:f.write('v '+' '.join(map(str,v))+'\n')
                for face in faces:f.write('f '+' '.join(str(int(v)+1) for v in face)+'\n')
        for g in range(model.ngeom):
            if model.geom_matid[g]>=0:model.geom_rgba[g]=model.mat_rgba[model.geom_matid[g]]
        env=dict(os.environ if blender_env is None else blender_env)
        env.pop('PYTHONHOME',None);env.pop('PYTHONPATH',None)
        env['OMP_NUM_THREADS']='4'
        if blender_env is None:env['CUDA_VISIBLE_DEVICES']=''
        self.bridge=BlenderRenderer(model,{'head_rgb':(640,480)},blender=blender,style=Path(__file__).with_name('blender_style.py'),geom_filter=lambda m,g:m.geom_type[g]==mj.mjtGeom.mjGEOM_PLANE or (m.geom_type[g]==mj.mjtGeom.mjGEOM_MESH and m.geom_group[g]==2),mesh_dir=directory.resolve(),out_dir=tempfile.mkdtemp(prefix='d72_rgb_'),env=env,depth_mode='none',eevee_samples=32,process_threads=4,render_threads=4)

    def __call__(self, data):
        self.bridge.sync(data)
        rgb,depth=self.bridge.render()['head_rgb']
        if depth is not None:raise RuntimeError('Unexpected depth channel')
        return rgb

    def close(self):
        self.bridge.close()

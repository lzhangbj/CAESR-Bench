"""Blender 4.5.3 RGB adapter for the declared D8.1 cameras."""
from pathlib import Path
import numpy as np
from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer

class Renderer(BlenderRenderer):
    def _describe(self,geom_filter,mesh_dir):
        description=super()._describe(geom_filter,mesh_dir)
        for geom in description['geoms']:
            gid=self.model.geom(geom['name']).id;mid=int(self.model.geom_matid[gid])
            if mid>=0 and np.allclose(self.model.geom_rgba[gid],[.5,.5,.5,1]):geom['rgba']=self.model.mat_rgba[mid].astype(float).tolist()
        return description

def make_renderer(model,cameras,directory,style,blender=None,env=None,samples=16):
    directory=Path(directory);meshdir=directory/'meshes';meshdir.mkdir(parents=True,exist_ok=True)
    for mid in range(model.nmesh):
        va,fa=int(model.mesh_vertadr[mid]),int(model.mesh_faceadr[mid])
        with (meshdir/(model.mesh(mid).name+'.obj')).open('w') as stream:
            for vertex in model.mesh_vert[va:va+model.mesh_vertnum[mid]]:stream.write('v %.9g %.9g %.9g\n'%tuple(vertex))
            for face in model.mesh_face[fa:fa+model.mesh_facenum[mid]]:stream.write('f %d %d %d\n'%tuple(face+1))
    return Renderer(model,{c.name:(c.width,c.height) for c in cameras},style=style,blender=blender,env=env,eevee_samples=samples,out_dir=directory/'bridge',mesh_dir=meshdir.resolve(),geom_filter=lambda m,g:m.geom_group[g]!=3 and m.geom_rgba[g,3]>0,depth_mode='none',png_compression=0,process_threads=8)

"""Persistent v5 RGB bridge; lossless uncompressed local image transport."""
from .render_transport import Renderer as BaseRenderer
from pathlib import Path

class Renderer(BaseRenderer):
    def __init__(self,*args,**kwargs):
        kwargs.setdefault('rgb_format','TARGA_RAW');super().__init__(*args,**kwargs)

def make_renderer(model,cameras,directory,style,blender=None,env=None,samples=8):
    directory=Path(directory);meshdir=directory/'meshes';meshdir.mkdir(parents=True,exist_ok=True)
    for mid in range(model.nmesh):
        va,fa=int(model.mesh_vertadr[mid]),int(model.mesh_faceadr[mid])
        with (meshdir/(model.mesh(mid).name+'.obj')).open('w') as f:
            for v in model.mesh_vert[va:va+model.mesh_vertnum[mid]]:f.write('v %.9g %.9g %.9g\n'%tuple(v))
            for face in model.mesh_face[fa:fa+model.mesh_facenum[mid]]:f.write('f %d %d %d\n'%tuple(face+1))
    return Renderer(model,{c.name:(c.width,c.height) for c in cameras},style=style,blender=blender,env=env,eevee_samples=samples,out_dir=directory/'bridge',mesh_dir=meshdir.resolve(),geom_filter=lambda m,g:m.geom_group[g]!=3 and m.geom_rgba[g,3]>0,depth_mode='none',process_threads=8)

"""Opt-in private baked asset loader for D8.4 study, not a release profile."""
import hashlib,json
from pathlib import Path


def style(bpy,scene,bodies,cams,cache):
    from mathutils import Vector
    assert bpy.app.version[:3]==(4,5,3)
    cache=Path(cache);manifest=json.loads((cache/'manifest.json').read_text())
    source_root=Path(__file__).resolve().parents[4]
    for name,expected in manifest['source_sha256'].items():
        if hashlib.sha256((source_root/name).read_bytes()).hexdigest()!=expected:raise RuntimeError('Stale study asset: '+name)
    asset=cache/'geometry.blend'
    if hashlib.sha256(asset.read_bytes()).hexdigest()!=manifest['asset_sha256']:raise RuntimeError('Study asset checksum mismatch')
    for o in list(scene.objects):
        if o.type in ('MESH','CURVE','FONT','LIGHT'):bpy.data.objects.remove(o,do_unlink=True)
    with bpy.data.libraries.load(str(asset),link=False) as (src,dst):
        dst.objects=src.objects;dst.worlds=[manifest['world']]
    for o in dst.objects:
        scene.collection.objects.link(o)
        if 'wb_parent_body' in o:
            # Newly appended objects have not had their dependency graph/world
            # matrices evaluated yet. The stored basis is the baked local pose.
            local=o.matrix_basis.copy();o.parent=bodies[o['wb_parent_body']];o.matrix_parent_inverse.identity();o.matrix_basis=local
    scene.world=dst.worlds[0]
    scene.view_settings.view_transform=manifest['view']['transform'];scene.view_settings.look=manifest['view']['look'];scene.view_settings.exposure=manifest['view']['exposure']
    scene.eevee.taa_render_samples=8;scene.render.threads_mode='FIXED';scene.render.threads=8;scene.render.image_settings.compression=0
    # Recreate only the two real dynamic cables and cylinder endpoints. Curves
    # use actual physics segment poses; no keyframes or invented motion.
    curves=[]
    for side,y in [('a',-.5),('b',.5)]:
        obj=bpy.data.objects['cable_visual_'+side];nodes=[];i=1
        while f'cable_{side}_{i}' in bodies:nodes.append(bodies[f'cable_{side}_{i}']);i+=1
        curves.append((obj.data.splines[0],nodes,y))
    barrel=bpy.data.objects['Luff hydraulic barrel'];piston=bpy.data.objects['Luff hydraulic piston']
    def update(*_):
        for spline,nodes,y in curves:
            points=[bodies['boom'].matrix_world@Vector((6,y,0))]+[o.matrix_world.translation for o in nodes]+[bodies['carrier'].matrix_world@Vector((0,y,.05))]
            for p,co in zip(spline.points,points):p.co=(*co,1)
        a=bodies['slew'].matrix_world@Vector((-.30,.24,-.10));b=bodies['boom'].matrix_world@Vector((1.7,.24,0));c=a+(b-a)*.60
        for obj,aa,bb in ((barrel,a,c),(piston,c,b)):
            obj.location=(aa+bb)/2;obj.rotation_quaternion=(bb-aa).to_track_quat('Z','Y');obj.scale.z=(bb-aa).length
    bpy.app.handlers.render_pre.append(update)
    scene['d8_visual_revision']='d84-industrial-study-r3-cached'

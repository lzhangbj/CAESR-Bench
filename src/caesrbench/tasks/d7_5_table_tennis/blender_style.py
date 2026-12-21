"""Load offline manufactured visuals. No online booleans or subdivision."""
from pathlib import Path

def style(bpy,scene,bodies,cams):
    from mathutils import Vector,Matrix
    for ob in list(scene.objects):
        if ob.type in ('MESH','FONT','CURVE','LIGHT'):bpy.data.objects.remove(ob,do_unlink=True)
    asset=Path(__file__).with_name('derived')/'visual_v10.blend'
    if not asset.is_file():asset=Path(__file__).with_name('assets')/'visual_v10.blend'
    with bpy.data.libraries.load(str(asset),link=False) as (source,target):
        target.collections=['D75 manufactured visuals']
    collection=target.collections[0];scene.collection.children.link(collection)
    for ob in collection.objects:
        values=ob['body_matrix'];transform=Matrix([values[i:i+4] for i in range(0,16,4)]);ob.parent=bodies[ob['body_name']];ob.matrix_basis=transform
        for mat in ob.data.materials:
            if mat and mat.use_nodes:
                for node in mat.node_tree.nodes:
                    if node.type=='TEX_COORD' and node.get('body_name'):node.object=bodies[node['body_name']]
    for name,pos,power,size,size_y,shadow in [
        ('Large studio key',(-1.2,-2.0,3.5),650,2.5,3.0,True),
        ('Soft edge reflection',(.0,2.4,2.8),400,1.4,2.6,False),
        ('Front soft fill',(2.2,-.4,3.3),160,2.0,2.0,False)]:
        light=bpy.data.lights.new(name,'AREA');light.energy=power;light.shape='RECTANGLE';light.size=size;light.size_y=size_y;light.use_shadow=shadow;light.shadow_filter_radius=2.0
        ob=bpy.data.objects.new(name,light);scene.collection.objects.link(ob);ob.location=pos;ob.rotation_euler=(Vector((.35,0,1.05))-ob.location).to_track_quat('-Z','Y').to_euler()
    bg=scene.world.node_tree.nodes['Background'];bg.inputs['Color'].default_value=(.32,.36,.40,1);bg.inputs['Strength'].default_value=.28
    scene.view_settings.view_transform='AgX';scene.view_settings.exposure=-.25
    for cam,*_ in cams.values():cam.data.clip_start=.002

"""Visual-only manufactured surface/normal refinement, no physics modifications."""
import importlib.util
from pathlib import Path


def style(bpy,scene,bodies,cams):
    assert bpy.app.version[:3]==(4,5,3)
    spec=importlib.util.spec_from_file_location('d85_v2_finish',Path(__file__).with_name('tiago_visual_v2.py'))
    base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
    base.style(bpy,scene,bodies,cams)
    # Replace high-contrast synthetic grain with a lower-contrast finish. Preserve
    # the flush metal kick plate mask and the original thickness/opening geometry.
    wood=bpy.data.materials.get('v1_oak_laminate')
    if wood:
        for node in wood.node_tree.nodes:
            if node.type=='VALTORGB':
                node.color_ramp.elements[0].color=(.26,.15,.073,1)
                node.color_ramp.elements[1].color=(.36,.24,.13,1)
            if node.type=='TEX_NOISE':node.inputs['Detail'].default_value=1
        wood.node_tree.nodes['Principled BSDF'].inputs['Roughness'].default_value=.52
    for name,rough,metal in [('v1_robot_powdercoat',.43,.04),('v1_satin_stainless',.36,.82),('v1_robot_graphite',.52,.12)]:
        mat=bpy.data.materials.get(name)
        if mat:
            p=mat.node_tree.nodes['Principled BSDF'];p.inputs['Roughness'].default_value=rough;p.inputs['Metallic'].default_value=metal
    # Mesh normals convey curved shells and fingers without subdivision, new
    # collision pairs or changed exterior shape. Keep sharp manufactured edges.
    for obj in list(scene.objects):
        if obj.type!='MESH':continue
        if '_visual_' in obj.name:
            for poly in obj.data.polygons:poly.use_smooth=True
            mod=obj.modifiers.new('Area weighted shell normals','WEIGHTED_NORMAL');mod.keep_sharp=True;mod.weight=30
        for mod in list(obj.modifiers):
            if mod.type in ('BEVEL','WEIGHTED_NORMAL'):
                bpy.context.view_layer.objects.active=obj
                bpy.ops.object.modifier_apply(modifier=mod.name)
    # Same lights and sample count; larger emitters soften grainy hard shadows.
    for obj in scene.objects:
        if obj.type=='LIGHT' and obj.data.type=='AREA':obj.data.size=1.25

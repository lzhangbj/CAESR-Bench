"""Native-camera finish refinement; unchanged physical hook/support silhouettes."""
import importlib.util
from pathlib import Path


def style(bpy,scene,bodies,cams):
    assert bpy.app.version[:3]==(4,5,3)
    spec=importlib.util.spec_from_file_location('d84_base_finish',Path(__file__).with_name('blender_style.py'))
    base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
    base.style(bpy,scene,bodies,cams)
    # Keep the existing manufactured geometry; remove subpixel bump that causes
    # sparkly contact surfaces at the declared 640x400/8-sample camera settings.
    for material in bpy.data.materials:
        if not material.use_nodes:continue
        nodes=material.node_tree.nodes;links=material.node_tree.links
        for node in list(nodes):
            if node.type=='BUMP':
                for link in list(node.outputs['Normal'].links):links.remove(link)
                nodes.remove(node)
        bsdf=nodes.get('Principled BSDF')
        if bsdf and 'pin' in material.name.lower():bsdf.inputs['Roughness'].default_value=.32
    # Apply existing static edge modifiers once at startup, not every pose sync.
    for obj in list(scene.objects):
        if obj.type!='MESH':continue
        for mod in list(obj.modifiers):
            if mod.type not in ('BEVEL','WEIGHTED_NORMAL'):continue
            bpy.context.view_layer.objects.active=obj
            bpy.ops.object.modifier_apply(modifier=mod.name)

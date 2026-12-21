"""Opt-in clarity refinement of the accepted r3 geometry, no physics changes."""
import importlib.util
from pathlib import Path


def style(bpy,scene,bodies,cams,cache,variant='crisp'):
    path=Path(__file__).with_name('visual_study_r3_cached.py')
    spec=importlib.util.spec_from_file_location('d84_r4_cache',path)
    base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
    base.style(bpy,scene,bodies,cams,cache)
    if variant=='baseline':return
    def material(name,color,metal,rough):
        m=bpy.data.materials.new(name);m.use_nodes=True
        p=m.node_tree.nodes.get('Principled BSDF')
        p.inputs['Base Color'].default_value=(*color,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        return m,p
    # A small, irregular saddle patch replaces the broad airbrushed Z band.
    m,p=material('r4 localized saddle wear',(.44,.034,.018),0,.37)
    n=m.node_tree.nodes;l=m.node_tree.links
    c=n.new('ShaderNodeTexCoord');offset=n.new('ShaderNodeVectorMath');offset.operation='SUBTRACT';offset.inputs[1].default_value=(.01,0,.047)
    l.new(c.outputs['Object'],offset.inputs[0])
    scale=n.new('ShaderNodeVectorMath');scale.operation='MULTIPLY';scale.inputs[1].default_value=(9,17,30);l.new(offset.outputs[0],scale.inputs[0])
    dist=n.new('ShaderNodeVectorMath');dist.operation='LENGTH';l.new(scale.outputs[0],dist.inputs[0])
    noise=n.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=65;noise.inputs['Detail'].default_value=1;l.new(c.outputs['Object'],noise.inputs[0])
    strength=n.new('ShaderNodeMath');strength.operation='MULTIPLY';strength.inputs[1].default_value=.18;l.new(noise.outputs['Fac'],strength.inputs[0])
    add=n.new('ShaderNodeMath');add.operation='ADD';l.new(dist.outputs['Value'],add.inputs[0]);l.new(strength.outputs[0],add.inputs[1])
    mask=n.new('ShaderNodeMapRange');mask.inputs['From Min'].default_value=.87;mask.inputs['From Max'].default_value=1.00;mask.inputs['To Min'].default_value=1;mask.inputs['To Max'].default_value=0;l.new(add.outputs[0],mask.inputs[0])
    mix=n.new('ShaderNodeMixRGB');mix.inputs[1].default_value=(.44,.034,.018,1);mix.inputs[2].default_value=(.28,.30,.31,1)
    l.new(mask.outputs[0],mix.inputs[0]);l.new(mix.outputs[0],p.inputs['Base Color']);l.new(mask.outputs[0],p.inputs['Metallic'])
    bpy.data.objects['Forged load hook'].data.materials[0]=m
    # Directional machining is roughness-only, bounded contrast, no subpixel
    # normal displacement. The existing mesh and all silhouettes are retained.
    shaft,p=material('r4 pin longitudinal machining',(.42,.46,.48),1,.29)
    n=shaft.node_tree.nodes;l=shaft.node_tree.links
    c=n.new('ShaderNodeTexCoord');wave=n.new('ShaderNodeTexWave');wave.bands_direction='X';wave.inputs['Scale'].default_value=22;wave.inputs['Distortion'].default_value=.5
    l.new(c.outputs['Object'],wave.inputs['Vector'])
    ramp=n.new('ShaderNodeMapRange');ramp.inputs['To Min'].default_value=.25;ramp.inputs['To Max'].default_value=.33
    l.new(wave.outputs['Fac'],ramp.inputs[0]);l.new(ramp.outputs[0],p.inputs['Roughness'])
    cap,_=material('r4 satin pin ends',(.36,.40,.42),1,.38)
    for obj in scene.objects:
        if obj.name=='lift_pin':obj.data.materials.clear();obj.data.materials.append(shaft)
        elif obj.name.startswith('lift_pin_cap'):obj.data.materials.clear();obj.data.materials.append(cap)
    # Subtle paint roughness at a resolvable scale, never a screen-space sharpen.
    for m in bpy.data.materials:
        if not m.use_nodes or 'industrial enamel' not in m.name:continue
        n=m.node_tree.nodes;l=m.node_tree.links;p=n.get('Principled BSDF')
        c=n.new('ShaderNodeTexCoord');noise=n.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=18;noise.inputs['Detail'].default_value=1
        l.new(c.outputs['Object'],noise.inputs[0]);r=n.new('ShaderNodeMapRange');r.inputs['To Min'].default_value=.34;r.inputs['To Max'].default_value=.41
        l.new(noise.outputs['Fac'],r.inputs[0]);l.new(r.outputs[0],p.inputs['Roughness'])
    if variant in ('light','shadow','crisp'):
        fill=bpy.data.lights['Sky fill'];fill.energy=1105
        bpy.data.lights['Workshop bounce'].energy=300
        fill.use_shadow=variant!='light';fill.use_shadow_jitter=False
        if variant=='shadow':fill.size=1.5
        if variant=='crisp':
            fill.size=.15
            scene.eevee.shadow_ray_count=2
    scene.view_settings.exposure=-.45
    scene['d8_visual_revision']='d84-clarity-r4-'+variant

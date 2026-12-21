"""Authored workstation material and shape helpers."""
import bpy
from mathutils import Vector

def material(name,color,roughness=0.5,metallic=0):
    m=bpy.data.materials.new(name);m.use_nodes=True
    p=m.node_tree.nodes.get('Principled BSDF')
    p.inputs['Base Color'].default_value=(*color,1)
    p.inputs['Roughness'].default_value=roughness;p.inputs['Metallic'].default_value=metallic
    return m


def cube(name,loc,scale,mat,bevel=0,collision=False):
    bpy.ops.mesh.primitive_cube_add(size=1,location=loc);o=bpy.context.object;o.name=name;o.dimensions=scale
    bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    o.data.materials.append(mat)
    if bevel:
        m=o.modifiers.new('Manufactured rounded edge','BEVEL');m.width=bevel;m.segments=3
        o.modifiers.new('Weighted normals','WEIGHTED_NORMAL')
    if collision:
        o.modifiers.new('Physical contact','COLLISION');o.collision.thickness_outer=0.001
        o.collision.thickness_inner=0.001;o.collision.cloth_friction=12
    return o


def cylinder(name,loc,radius,depth,mat):
    bpy.ops.mesh.primitive_cylinder_add(vertices=24,radius=radius,depth=depth,location=loc)
    o=bpy.context.object;o.name=name;o.data.materials.append(mat)
    b=o.modifiers.new('Edge radius','BEVEL');b.width=0.001;b.segments=2
    for p in o.data.polygons:p.use_smooth=True
    o.modifiers.new('Normals','WEIGHTED_NORMAL')
    return o


def line(name,points,radius,mat):
    c=bpy.data.curves.new(name,'CURVE');c.dimensions='3D';c.bevel_depth=radius;c.bevel_resolution=2
    s=c.splines.new('POLY');s.points.add(len(points)-1)
    for p,co in zip(s.points,points):p.co=(*co,1)
    o=bpy.data.objects.new(name,c);bpy.context.collection.objects.link(o);c.materials.append(mat);return o


def text_label(name,body,loc,size,mat,rotation=(0,0,0)):
    c=bpy.data.curves.new(name,'FONT');c.body=body;c.size=size;c.extrude=5e-05
    o=bpy.data.objects.new(name,c);bpy.context.collection.objects.link(o);o.location=loc;o.rotation_euler=rotation;c.materials.append(mat)
    return o


def camera(name,loc,target,lens=48):
    d=bpy.data.cameras.new(name);d.lens=lens
    o=bpy.data.objects.new(name,d);bpy.context.collection.objects.link(o);o.location=loc
    o.rotation_euler=(Vector(target)-o.location).to_track_quat('-Z','Y').to_euler();return o


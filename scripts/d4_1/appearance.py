"""Shared Blender appearance helpers; no scene data or simulation."""
import bpy

def linear_color(hex_color):
    rgb = [int(hex_color[k:k + 2], 16) / 255 for k in (1, 3, 5)]
    return tuple(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                 for v in rgb) + (1.0,)


def material(name, color, metallic=0, roughness=.7, ior=1.5, specular=.5):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = linear_color(color)
    bsdf.inputs['Metallic'].default_value = metallic
    bsdf.inputs['Roughness'].default_value = roughness
    bsdf.inputs['IOR'].default_value = ior
    bsdf.inputs['Specular IOR Level'].default_value = specular
    return mat


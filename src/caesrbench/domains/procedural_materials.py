"""Bounded numeric noise textures anchored to mesh rest coordinates.

No paths, external images, shader code or arbitrary node graphs cross the scene
boundary. Blender builds the fixed shader below for both preview and judging.
"""
from copy import deepcopy
import math

VERSION = 'mesh-capture-v5-procedural-dev'


def validate_texture(texture):
    if texture is None:
        return
    if type(texture) is not dict or set(texture) != {'kind', 'color', 'scale', 'detail', 'roughness'}:
        raise ValueError('Invalid numeric procedural texture')
    if texture['kind'] != 'noise':
        raise ValueError('Only bounded noise textures are supported')
    for key, low, high in [('color', 0, 1), ('scale', .01, 1000)]:
        value = texture[key]
        if type(value) is not list or len(value) != 3 or any(
                type(v) not in (int, float) or not math.isfinite(v) or not low <= v <= high for v in value):
            raise ValueError('Invalid procedural texture ' + key)
    for key, high in [('detail', 6), ('roughness', 1)]:
        value = texture[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= high:
            raise ValueError('Invalid procedural texture ' + key)


def promote(scene):
    """Copy an untextured numeric scene into the rest-coordinate texture schema."""
    result = deepcopy(scene)
    if result['version'] == VERSION:
        return result
    if result['version'] != 'mesh-capture-v1-dev':
        raise ValueError('Cannot promote image-textured scenes to procedural materials')
    result['version'] = VERSION
    for material in result['materials']:
        material['procedural'] = None
    for mesh in result['meshes']:
        mesh['rest_coordinates'] = [[mesh['vertices'][i][:] for i in tri] for tri in mesh['triangles']]
    return result


def install_shader(material, shader, record):
    """Build a fixed, bounded Principled-BSDF base-color texture in Blender."""
    texture = record.get('procedural')
    if texture is None:
        return
    validate_texture(texture)
    nodes, links = material.node_tree.nodes, material.node_tree.links
    coordinates = nodes.new('ShaderNodeAttribute')
    coordinates.attribute_name = 'caesrbench_rest_coordinates'
    scale = nodes.new('ShaderNodeVectorMath'); scale.operation = 'MULTIPLY'
    scale.inputs[1].default_value = texture['scale']
    links.new(coordinates.outputs['Vector'], scale.inputs[0])
    noise = nodes.new('ShaderNodeTexNoise'); noise.noise_dimensions = '3D'
    noise.inputs['Scale'].default_value = 1
    noise.inputs['Detail'].default_value = texture['detail']
    noise.inputs['Roughness'].default_value = texture['roughness']
    links.new(scale.outputs['Vector'], noise.inputs['Vector'])
    mix = nodes.new('ShaderNodeMixRGB'); mix.blend_type = 'MIX'
    mix.inputs[1].default_value = (*record['color'], 1)
    mix.inputs[2].default_value = (*texture['color'], 1)
    links.new(noise.outputs['Fac'], mix.inputs[0])
    links.new(mix.outputs['Color'], shader.inputs['Base Color'])

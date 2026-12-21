"""Unqualified D2.1 studio revision with beveled meshes and numeric textures.

Keeps the existing target extents, trajectories, cameras and generic priors.
The new surfaces/materials require fresh observations, references and calibration.
"""
from copy import deepcopy
import numpy as np

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.domains.procedural_materials import VERSION as MATERIAL_VERSION, promote
from caesrbench.tasks.d2_1_single_object_motion.studio import rounded_box, specification as studio

VERSION = 'd2.1-studio-procedural-v2'


def revise(exact, contract, capture):
    exact, contract, capture = deepcopy((exact, contract, capture))
    for aid, asset in exact.items():
        prior = asset['scene']
        points = np.array([v for m in prior['meshes'] for v in m['vertices']])
        size = np.ptp(points, axis=0)
        material = prior['materials'][0]
        scene = rounded_box(size, material['color'], radius=.008,
                            roughness=.36, metallic=0., wedge=aid == 'a0')
        # Canonical origins and original extents remain exact, including the
        # asymmetric upper surface after beveling.
        vertices = np.array(scene['meshes'][0]['vertices'])
        low, high = vertices.min(axis=0), vertices.max(axis=0)
        factors = size / (high-low)
        vertices = (vertices-(low+high)/2)*factors
        scene['meshes'][0]['vertices'] = vertices.tolist()
        normals = np.asarray(scene['meshes'][0]['normals']) / factors
        normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
        scene['meshes'][0]['normals'] = np.clip(normals, -1, 1).tolist()
        scene = promote(scene)
        # Subtle ceramic/paint variation; strong chromatic identity is retained.
        color = np.asarray(material['color'])
        scene['materials'][0].update(color=(color*.9).tolist(), procedural={
            'kind':'noise', 'color':color.tolist(), 'scale':[75.,75.,75.],
            'detail':2., 'roughness':.5})
        for key in ('lights', 'environment', 'cameras'):
            scene[key] = deepcopy(prior[key])
        asset['scene'] = scene
        asset['sha256'] = asset_digest(asset)
    for binding in capture['bindings']:
        binding['asset_sha256'] = exact[binding['asset_id']]['sha256']
    # Reuse only the authored studio's fixed surroundings and lighting. Its old
    # animation, cameras, renderer settings and target meshes are not imported.
    context = promote(studio()[1]['context'])
    # The historical studio has only two front cameras. Its rear cyclorama wall
    # would block the existing third camera; retain the tabletop and neutral floor.
    context['meshes'] = context['meshes'][:-1]
    # Standard color management clips bright albedo under the historical studio's
    # stronger lights. This measured exposure revision preserves chromatic detail.
    for light in context['lights']:
        light['power'] *= .2
    for material in context['materials']:
        color = np.array(material['color'])
        if color[0] > color[2]*2:  # timber materials; exclude neutral cyclorama
            material['procedural'] = dict(kind='noise', color=(color*.7).tolist(),
                scale=[3.,180.,35.], detail=3., roughness=.65)
    contract.update(context=context, appearance_version=VERSION,
        appearance_policy={'scene_version':MATERIAL_VERSION,
            'materials':'Principled color/roughness/metallic and optional bounded 3D noise',
            'coordinates':'per-triangle-corner rest_coordinates; preserved through animation',
            'motion_blur':False, 'depth_of_field':False,
            'lighting_revision':'studio-power-0.2-v1',
            'external_textures':False})
    contract['reconstruction']['material_scene_versions'] = ['mesh-capture-v1-dev', MATERIAL_VERSION]
    return exact, contract, capture

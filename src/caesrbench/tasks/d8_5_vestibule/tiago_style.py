"""Full-geometry TIAGo RGB style, shared by agent cameras and reviewer rendering."""
from pathlib import Path
import importlib.util

def style(bpy, scene, bodies, cams):
    spec = importlib.util.spec_from_file_location('d85_base_style', Path(__file__).with_name('blender_style.py'))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    module.style(bpy, scene, bodies, cams)
    for obj in bpy.data.objects:
        if obj.type == 'LIGHT': obj.data.energy *= .45
        if obj.type == 'MESH' and ('_visual_' in obj.name):
            for poly in obj.data.polygons: poly.use_smooth = True
    scene.view_settings.exposure = -.5

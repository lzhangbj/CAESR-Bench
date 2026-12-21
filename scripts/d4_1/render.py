"""Trusted pose renderer. Invoke only through scripts/blender.py (4.5.3 LTS)."""
import argparse
import json
from pathlib import Path
import sys

import bpy


def main():
    if bpy.app.version != (4, 5, 3):
        raise RuntimeError('Blender 4.5.3 LTS required')
    parser = argparse.ArgumentParser()
    parser.add_argument('--public', type=Path, required=True)
    parser.add_argument('--episodes', nargs='+', required=True)
    parser.add_argument('--samples', type=int, default=32)
    parser.add_argument('--resolution', type=int, default=512)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    spec = json.loads((args.public/'scene.json').read_text())
    look = json.loads((args.public/'appearance.json').read_text())
    # Reuse the exact approved material/color conversion recipe, never episode code.
    import importlib.util
    recipe_path = Path(__file__).resolve().parents[2]/'scripts/d4_1/appearance.py'
    loader = importlib.util.spec_from_file_location('approved_appearance', recipe_path)
    recipe = importlib.util.module_from_spec(loader); loader.loader.exec_module(recipe)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene; scene.render.engine = 'CYCLES'
    scene.cycles.samples = args.samples; scene.cycles.use_denoising = True; scene.cycles.seed = 3835
    scene.cycles.device = 'CPU'
    scene.render.threads_mode = 'FIXED'; scene.render.threads = 8
    scene.render.resolution_x = scene.render.resolution_y = args.resolution
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'; scene.render.image_settings.color_mode = 'RGB'
    scene.view_settings.view_transform = 'AgX'; scene.view_settings.look = 'AgX - Medium High Contrast'
    appearance = look['appearance']
    world = bpy.data.worlds.new('Neutral studio'); world.use_nodes = True
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (*appearance['world_linear_rgb'],1)
    world.node_tree.nodes['Background'].inputs['Strength'].default_value = appearance['world_strength']
    scene.world = world
    with bpy.data.libraries.load(str(args.public/'assets/dome/visual_geometry.blend'), link=False) as (src,dst):
        dst.objects = ['Dome']
    dome = dst.objects[0]; scene.collection.objects.link(dome); dome.scale = (2.,)*3
    dome.data.materials.clear(); dome.data.materials.append(recipe.material('Floor',appearance['floor_srgb_hex'],roughness=1,specular=0))
    for index, light in enumerate(appearance['lights']):
        data=bpy.data.lights.new(f'Area {index}','AREA'); data.energy=light['energy_W'];data.shape='DISK';data.size=light['size_m']
        obj=bpy.data.objects.new(data.name,data);scene.collection.objects.link(obj);obj.location=light['position']
        obj.rotation_euler=(-obj.location).to_track_quat('-Z','Y').to_euler()
    data=bpy.data.lights.new('Sun','SUN');data.energy=appearance['sun']['strength'];data.angle=appearance['sun']['angle_rad']
    sun=bpy.data.objects.new('Sun',data);scene.collection.objects.link(sun);sun.location=appearance['sun']['position']
    sun.rotation_euler=(-sun.location).to_track_quat('-Z','Y').to_euler()
    cd=bpy.data.cameras.new('Camera');camera=bpy.data.objects.new('Camera',cd);scene.collection.objects.link(camera);scene.camera=camera
    cd.lens=look['camera']['focal_length_mm'];cd.sensor_width=look['camera']['sensor_width_mm'];cd.sensor_fit='HORIZONTAL'
    camera.location=look['camera']['position_m'];camera.rotation_mode='QUATERNION';camera.rotation_quaternion=look['camera']['quaternion_wxyz']
    objects={}; materials={b['object_id']:b for b in look['bodies']}
    for b in spec['bodies']:
        bpy.ops.object.select_all(action='DESELECT')
        bpy.ops.wm.obj_import(filepath=str(args.public/b['visual_mesh']),forward_axis='Y',up_axis='Z',use_split_objects=False)
        obj=bpy.context.selected_objects[0];obj.name=b['object_id'];obj.scale=(b['scale'],)*3;obj.rotation_mode='QUATERNION'
        m=materials[b['object_id']];obj.data.materials.clear();obj.data.materials.append(recipe.material(obj.name,m['srgb_hex'],m['metallic'],m['roughness'],m['ior'],m['specular_ior_level']))
        objects[obj.name]=obj
    for episode in args.episodes:
        path=Path(episode)
        initial=json.loads((path/'initial_state.json').read_text())
        track=path/('response_states.json' if (path/'response_states.json').exists() else 'reference_states.json')
        states=[initial,*json.loads(track.read_text())[1::2]]
        destination=path/'frames';destination.mkdir(exist_ok=True)
        for k,state in enumerate(states):
            if (destination/f'{k:03d}.png').exists():
                continue
            for b in state['bodies']:
                obj=objects[b['object_id']];obj.location=b['position_m'];q=b['quaternion_xyzw'];obj.rotation_quaternion=[q[3],*q[:3]]
            scene.render.filepath=str(destination/f'{k:03d}.png');bpy.ops.render.render(write_still=True)
        assert scene.rigidbody_world is None
        (path/'render_receipt.json').write_text(json.dumps(dict(blender=bpy.app.version_string,physics_run=False,device='CPU',
            resolution=args.resolution,samples=args.samples,times_s=[s['time_s'] for s in states],fps=12),indent=2)+'\n')


if __name__=='__main__':
    main()

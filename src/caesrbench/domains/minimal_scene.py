"""Generic development example; no target geometry or reference cameras."""
import argparse
import json
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True


def main():
    import bpy
    from mathutils import Vector
    parser = argparse.ArgumentParser()
    parser.add_argument('--public', default='/public')
    parser.add_argument('--output', default='/work/submission')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    public, output = Path(args.public), Path(args.output)
    sys.path.insert(0, str(public / 'interface'))
    if (public / 'task_profile.json').exists():
        from caesrbench.domains import scene_sdk as sdk
        task = json.loads((public / 'task_profile.json').read_text())['task_id']
        observations = json.loads((public / 'observations.json').read_text())
    else:
        import scene_sdk as sdk
        task = 'D1.1'
        observations = json.loads((public / 'observations/manifest.json').read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.object
    material = bpy.data.materials.new('example_material')
    material.use_nodes = True
    cube.data.materials.append(material)
    world = bpy.data.worlds.new('example_world')
    world.use_nodes = True
    bpy.context.scene.world = world
    bpy.ops.object.light_add(type='AREA', location=(2, -2, 4))
    bpy.context.object.data.energy = 400
    for index, row in enumerate(observations):
        location = (4, -4, 3)
        if task == 'D1.5':
            # Generic nondegenerate rig; no reference camera information.
            angle = 2*math.pi*index/len(observations)
            location = (4*math.cos(angle), 4*math.sin(angle), 3+.3*math.sin(2*angle))
        bpy.ops.object.camera_add(location=location)
        camera = bpy.context.object
        camera.rotation_euler = (-Vector(camera.location)).to_track_quat('-Z', 'Y').to_euler()
        width, height = row.get('width', 512), row.get('height', 512)
        if (public / 'task_profile.json').exists():
            width, height = json.loads((public / 'task_profile.json').read_text())['image_sizes'][row['id']]
        sdk.register_camera(row['id'], camera, dict(fx=float(width), fy=float(width),
            cx=width/2, cy=height/2, skew=0., distortion=[0.]*5))
    output.mkdir(parents=True, exist_ok=True)
    if task == 'D1.4':
        from caesrbench.domains import human_schema
        sdk.register_person('example_person', [cube])
        sdk.register_context([])
        body = dict(schema_version=human_schema.SCHEMA_VERSION,
                    model_release=human_schema.MODEL_RELEASE,
                    implementation=human_schema.IMPLEMENTATION,
                    bodies=[human_schema.default_record('example_person')])
        (output / 'bodies.json').write_text(json.dumps(body) + '\n')
    sdk.save_submission(output)
    (output / 'summary.md').write_text('Generic starting scene; reconstruction remains to be done.\n')


if __name__ == '__main__':
    main()

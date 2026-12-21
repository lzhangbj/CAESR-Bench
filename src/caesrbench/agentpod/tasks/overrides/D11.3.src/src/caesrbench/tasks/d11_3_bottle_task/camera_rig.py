"""Three fixed optical mounts; hand views follow actual palms, never the object."""
import numpy as np

CAMERAS = {'left_gripper': [960, 720], 'right_gripper': [960, 720], 'side': [960, 720]}
# Left/bottle hand is the model's lower arm; right/cap hand is its upper arm.
HAND_CAMERAS = {'left_gripper': 'lower', 'right_gripper': 'upper'}


def camera_world_matrix(calibration, palms):
    if 'palm_from_camera' in calibration:
        return np.asarray(palms[calibration['palm']]) @ np.asarray(calibration['palm_from_camera'])
    return np.asarray(calibration['world_from_camera'])


def configure(scene, binding, palms):
    """Build the public camera rig in Blender, returning its exact calibration."""
    import bpy
    from mathutils import Matrix, Vector
    for obj in list(bpy.data.objects):
        if obj.type == 'CAMERA':
            bpy.data.objects.remove(obj, do_unlink=True)
    scene.render.resolution_x = 960
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
    calibration = {}
    objects = {}
    for name in CAMERAS:
        if name in HAND_CAMERAS:
            position, target, lens = (-0.025, 0.16, 0.12), (0.14, 0.02, -0.01), 20
        else:
            position, target, lens = (-0.39, -0.4, 0.32), (0, 0, 0.18), 57
        rotation = (Vector(target) - Vector(position)).to_track_quat('-Z', 'Y')
        transform = Matrix.Translation(position) @ rotation.to_matrix().to_4x4()
        data = bpy.data.cameras.new(name)
        data.lens = lens
        data.sensor_width = 36
        data.sensor_fit = 'HORIZONTAL'
        data.clip_start = 0.005
        data.clip_end = 30
        obj = bpy.data.objects.new('Rig_' + name, data)
        bpy.context.collection.objects.link(obj)
        row = dict(width=960, height=720,
                   K=[[lens / 36 * 960, 0, 480], [0, lens / 36 * 960, 360], [0, 0, 1]],
                   axes='camera +x right, +y up, -z forward; RGB rows downward')
        if name in HAND_CAMERAS:
            row.update(palm=HAND_CAMERAS[name], palm_from_camera=[list(r) for r in transform])
        else:
            row['world_from_camera'] = [list(r) for r in transform]
        obj.matrix_world = Matrix(camera_world_matrix(row, palms).tolist())
        calibration[name] = row
        objects[name] = obj.name
    binding['cameras'] = objects
    binding['calibration'] = calibration
    scene.camera = bpy.data.objects[objects['left_gripper']]
    bpy.context.view_layer.update()
    return binding

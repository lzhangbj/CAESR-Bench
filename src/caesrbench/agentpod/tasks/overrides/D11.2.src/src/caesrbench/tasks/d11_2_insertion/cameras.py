"""Public, fixed camera calibration; wrist views never track private objects."""
AGENT_VIEWS = ('overview', 'left_gripper', 'right_gripper')
OBSERVATION_RESOLUTION = (800, 600)
WRIST_CAMERAS = {
    'left_gripper': dict(body='a0_hand', position_m=[-0.055, -0.075, 0.025],
                         look_at_m=[-0.04, 0, 0.1034], lens_mm=24.0),
    'right_gripper': dict(body='a1_hand', position_m=[-0.055, -0.075, 0.025],
                          look_at_m=[-0.075, 0, 0.1034], lens_mm=24.0),
}

def attach(cams, objects, trace):
    import json
    from mathutils import Vector
    from .scene_helpers import camera
    names=json.loads((trace/'report.json').read_text())['body_names']
    for name,spec in WRIST_CAMERAS.items():
        body=names.index(spec['body'])
        parent=next(o for o in objects if o['physics_body_id']==body)
        cam=camera(name,spec['position_m'],spec['look_at_m'],spec['lens_mm'])
        cam.parent=parent
        cam.location=spec['position_m']
        cam.rotation_euler=(Vector(spec['look_at_m'])-Vector(spec['position_m'])).to_track_quat('-Z','Y').to_euler()
        cam.data.clip_start=0.003;cam.data.clip_end=20
        cam.data.sensor_fit='HORIZONTAL';cam.data.sensor_width=36
        cam['observation_role']=name
        cams[name]=cam


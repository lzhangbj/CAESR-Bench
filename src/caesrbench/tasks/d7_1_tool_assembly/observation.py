"""Candidate camera/proprioception observations, without privileged object state.

The two fixed cameras come from the scene. This module never exposes initial
configuration, object identities/poses, contacts, judge results or reference
controllers. Runtime isolation and action budgets belong to later packaging.
"""
from pathlib import Path
import shutil
import tempfile
import numpy as np
import mujoco
from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer

CAMERAS = {'review': (960, 720), 'side': (960, 720), 'overhead': (960,720), 'stereo_right': (960,720),
           'left_wrist': (640,480), 'right_wrist': (640,480)}


class AssemblyBlenderRenderer(BlenderRenderer):
    """Resolve the robot assets' MuJoCo material colors in the visual export."""
    def _describe(self, geom_filter, mesh_dir):
        description = super()._describe(geom_filter, mesh_dir)
        m = self.model
        for geom in description['geoms']:
            gid = m.geom(geom['name']).id
            mid = int(m.geom_matid[gid])
            if mid >= 0 and np.allclose(m.geom_rgba[gid], [.5,.5,.5,1]):
                geom['rgba'] = m.mat_rgba[mid].astype(float).tolist()
        return description


class ObservationRenderer:
    def __init__(self, world, output, *, cameras=None, env=None, blender=None, style_path=None, eevee_samples=32, rgb_format='PNG', process_threads=None, render_threads=None):
        self.world = world
        self.cameras = dict(CAMERAS if cameras is None else cameras)
        if not self.cameras or any(name not in CAMERAS for name in self.cameras):
            raise ValueError('Only declared fixed scene cameras are available')
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=False)
        self.meshdir = Path(tempfile.mkdtemp(prefix='d71_meshes_'))
        m = world.model
        try:
            for mid in range(m.nmesh):
                va, fa = int(m.mesh_vertadr[mid]), int(m.mesh_faceadr[mid])
                vertices = m.mesh_vert[va:va+m.mesh_vertnum[mid]]
                faces = m.mesh_face[fa:fa+m.mesh_facenum[mid]]
                with (self.meshdir/(m.mesh(mid).name+'.obj')).open('w') as stream:
                    for v in vertices: stream.write('v %.9g %.9g %.9g\n' % tuple(v))
                    for f in faces: stream.write('f %d %d %d\n' % tuple(f+1))
            self.renderer = AssemblyBlenderRenderer(m, self.cameras,
                style=Path(style_path or Path(__file__).with_name('visual_style.py')).resolve(),
                geom_filter=lambda model, i: model.geom_group[i] != 3,
                mesh_dir=self.meshdir, out_dir=self.output/'bridge',
                blender=blender, eevee_samples=eevee_samples, depth_mode='none', env=env,
                rgb_format=rgb_format,process_threads=process_threads,render_threads=render_threads)
        except Exception:
            shutil.rmtree(self.meshdir)
            raise

    def calibration(self):
        m=self.world.model
        result={}
        for name,(width,height) in self.cameras.items():
            cid=m.camera(name).id
            focal=.5*height/np.tan(np.deg2rad(float(m.cam_fovy[cid]))/2)
            result[name]={'width':width,'height':height,
                'intrinsic_matrix':[[focal,0,width/2],[0,focal,height/2],[0,0,1]],
                'mount_body':m.body(int(m.cam_bodyid[cid])).name,
                'mount_position_m':m.cam_pos[cid].tolist(),
                'mount_quaternion_wxyz':m.cam_quat[cid].tolist(),
                'optical_axes':'image right +X, image up +Y, viewing -Z',
                'distortion':'none'}
        return result

    def observe(self):
        w = self.world
        self.renderer.sync(w.data)
        rendered = self.renderer.render()
        # Contact taxels report only local fingertip loads, never other-body IDs.
        touch = {side+'_'+finger:0. for side in ('left','right') for finger in ('ff','mf','rf','th')}
        tip_bodies = {w.model.body(side+'_hand_'+finger+'_tip').id:side+'_'+finger
                      for side in ('left','right') for finger in ('ff','mf','rf','th')}
        for ci,contact in enumerate(w.data.contact):
            force=np.zeros(6);mujoco.mj_contactForce(w.model,w.data,ci,force)
            for geom in (contact.geom1,contact.geom2):
                name=tip_bodies.get(int(w.model.geom_bodyid[geom]))
                if name is not None:touch[name]+=max(0.,float(force[0]))
        wrist = {side:np.r_[w.data.sensor(side+'_wrist_force').data,
                            w.data.sensor(side+'_wrist_torque').data].copy()
                 for side in ('left','right')}
        return {'time_s': float(w.data.time),
                'rgb': {name: rendered[name][0].copy() for name in self.cameras},
                'joint_position_rad': w.data.qpos[w.qadr].copy(),
                'joint_velocity_rad_s': w.data.qvel[w.dadr].copy(),
                'joint_effort_Nm': w.data.actuator_force.copy(),
                'wrist_wrench_N_Nm': wrist, 'fingertip_normal_load_N': touch}

    def close(self):
        try: self.renderer.close()
        finally: shutil.rmtree(self.meshdir, ignore_errors=True)

    def __enter__(self): return self
    def __exit__(self, *args): self.close()

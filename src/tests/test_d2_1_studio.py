"""Protect the studio revision's geometry, motion and evaluation-camera contract."""
import unittest
from copy import deepcopy
import numpy as np
from caesrbench.tasks.d2_1_single_object_motion.studio import specification,camera_at
from caesrbench.tasks.d2_1_single_object_motion.data import specification as original,world,evaluation_camera
from caesrbench.domains.animation_capture import validate_capture
from caesrbench.domains.mesh_scene import validate_capture as validate_mesh
from caesrbench.domains.animated_scene import rotation


class StudioTests(unittest.TestCase):
    def test_assets_preserve_motion_and_declared_symmetries(self):
        assets,contract,capture,times,hidden=specification()
        old=original()
        validate_capture(capture,contract,assets);validate_mesh(contract['context'],[])
        self.assertEqual(times,old[3]);self.assertEqual(hidden,old[4])
        for b,previous in zip(capture['bindings'],old[2]['bindings']):
            for key in ('times','translations','quaternions'):self.assertEqual(b[key],previous[key])
        for target in contract['targets']:
            mesh=assets[target['asset_id']]['scene']['meshes'][0]
            verts=np.asarray(mesh['vertices']);normals=np.asarray(mesh['normals'])
            np.testing.assert_allclose(np.linalg.norm(normals,axis=2),1,atol=1e-10)
            for q in target['rotation_symmetries']:
                transformed=verts@rotation(q).T
                self.assertLess(np.max(np.min(np.linalg.norm(transformed[:,None]-verts[None,:],axis=2),axis=1)),1e-10)
        self.assertEqual(len(contract['context']['lights']),3)

    def test_closer_cameras_keep_every_target_in_frame(self):
        assets,contract,capture,times,_=specification()
        for t in times:
            for i in range(2):
                cam=camera_at(i,t,512);m=np.asarray(cam['world_from_camera'])
                for target in world(capture,assets,t)['targets'].values():
                    verts=np.asarray(target['vertices']);p=(verts-m[:3,3])@m[:3,:3]
                    self.assertGreater(p[:,2].min(),.01)
                    xy=p[:,:2]/p[:,2,None]*cam['fx']+256
                    self.assertGreater(xy.min(),12);self.assertLess(xy.max(),500)

    def test_hidden_evaluation_uses_case_calibration(self):
        records=[dict(time=.24,camera=camera_at(i,.24,512)) for i in range(2)]
        reference=dict(hidden_cameras=records)
        self.assertEqual(evaluation_camera(reference,1,.24,512),records[1]['camera'])
        with self.assertRaises(ValueError):evaluation_camera(reference,0,.61,512)
        from caesrbench.tasks.d2_1_single_object_motion.data import camera_at as legacy
        self.assertEqual(evaluation_camera({},0,.24,512),legacy(0,.24,512))


if __name__=='__main__':unittest.main()

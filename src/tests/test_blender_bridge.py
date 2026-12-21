"""Blender bridge: model description without Blender; live render only when explicitly enabled."""
import os
import unittest

try:
    import mujoco
except ImportError:  # the maintainer C3 runtime venv has MuJoCo; the base interpreter may not
    mujoco = None

XML = """
<mujoco>
  <worldbody>
    <geom name="floor" type="plane" size="1 1 0.1" rgba="0.5 0.5 0.5 1"/>
    <body name="tray" pos="0 0 0.3">
      <joint name="pitch" type="hinge" axis="1 0 0"/>
      <geom name="plate" type="box" size="0.25 0.2 0.005" rgba="0.3 0.3 0.3 1"/>
      <geom name="hidden" type="box" size="0.01 0.01 0.01" rgba="0 0 0 0" contype="0" conaffinity="0"/>
    </body>
    <body name="ball" pos="0 0 0.33"><freejoint/><geom name="ball" type="sphere" size="0.015" rgba="0.8 0.8 0.8 1"/></body>
    <camera name="overhead" pos="0 0 1.2" xyaxes="1 0 0 0 1 0" fovy="40"/>
  </worldbody>
</mujoco>
"""


@unittest.skipIf(mujoco is None, 'MuJoCo not installed in this interpreter')
class DescriptionTests(unittest.TestCase):
    def test_visual_geoms_bodies_and_cameras_are_described(self):
        from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
        model = mujoco.MjModel.from_xml_string(XML)
        renderer = BlenderRenderer.__new__(BlenderRenderer)
        renderer.model, renderer.cameras, renderer._mujoco = model, {'overhead': (320, 240)}, mujoco
        description = renderer._describe(None, None)
        self.assertEqual([b['name'] for b in description['bodies']], ['world', 'tray', 'ball'])
        names = [g['name'] for g in description['geoms']]
        self.assertEqual(names, ['floor', 'plate', 'ball'])  # alpha-zero geom is not a visual
        plate = description['geoms'][1]
        self.assertEqual(plate['type'], 'box')
        self.assertEqual(plate['body'], 'tray')
        self.assertEqual(description['cameras'], [{'name': 'overhead', 'fovy': 40.0, 'width': 320, 'height': 240}])
        with self.assertRaises(KeyError):
            renderer.cameras = {'missing': (1, 1)}
            renderer._describe(None, None)


@unittest.skipUnless(os.environ.get('CAESRBENCH_BLENDER_LIVE_TESTS') == '1' and mujoco is not None,
                     'set CAESRBENCH_BLENDER_LIVE_TESTS=1 with a GPU, EGL and Blender 4.5.3 to run')
class LiveRenderTests(unittest.TestCase):
    def test_render_returns_rgb_and_axial_depth(self):
        import numpy as np
        from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
        model = mujoco.MjModel.from_xml_string(XML)
        data = mujoco.MjData(model)
        mujoco.mj_forward(model, data)
        with BlenderRenderer(model, {'overhead': (320, 240)}) as renderer:
            renderer.sync(data)
            rgb, depth = renderer.render()['overhead']
        self.assertEqual(rgb.shape, (240, 320, 3))
        self.assertEqual(depth.shape, (240, 320))
        self.assertEqual(depth.dtype, np.float32)
        centre = depth[120, 160]
        self.assertTrue(0.8 < centre < 0.95, centre)  # ball top at z=0.345 seen from z=1.2


if __name__ == '__main__':
    unittest.main()

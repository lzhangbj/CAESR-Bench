"""Support-aware depth/silhouette checks and opt-in actual Blender regression."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import numpy as np
from caesrbench.tasks.d1_common.render_metrics import compare_depth,compare_silhouette


class RenderMetricsTests(unittest.TestCase):
    def test_silhouette_missing_and_extra_are_penalized(self):
        ref=np.array([[1,1],[0,0]])
        self.assertEqual(compare_silhouette(ref,ref)['silhouette_iou'],1)
        self.assertEqual(compare_silhouette(ref,1-ref)['silhouette_iou'],0)
        self.assertEqual(compare_silhouette(ref,np.ones((2,2)))['silhouette_iou'],.5)
        self.assertEqual(compare_silhouette(ref,np.zeros((2,2)))['silhouette_iou'],0)

    def test_reference_mask_controls_support(self):
        self.assertEqual(compare_silhouette([[1,0]],[[1,1]],[[1,0]])['silhouette_iou'],1)
        with self.assertRaises(ValueError): compare_silhouette([[1]],[[1]],[[0]])
        with self.assertRaises(ValueError): compare_silhouette([[1]],[[np.nan]])

    def test_depth_missing_cannot_reduce_loss(self):
        result=compare_depth([[2,4]],[[2,0]])
        self.assertEqual(result['depth_reference_pixels'],2)
        self.assertEqual(result['depth_prediction_coverage'],.5)
        self.assertEqual(result['depth_capped_abs_rel'],.5)
        self.assertEqual(result['depth_mae'],2)
        self.assertEqual(result['depth_delta_1_25'],.5)
        self.assertEqual(compare_depth([[2,4]],[[0,np.nan]])['depth_capped_abs_rel'],1)

    def test_depth_reference_support_and_global_scale(self):
        result=compare_depth([[2,np.nan,0]],[[1,100,100]],scale=2)
        self.assertEqual(result['depth_reference_pixels'],1)
        self.assertEqual(result['depth_mae'],0)
        with self.assertRaises(ValueError): compare_depth([[0]],[[1]])
        with self.assertRaises(ValueError): compare_depth([[2]],[[1]],scale=0)

    @unittest.skipUnless(os.environ.get('CAESRBENCH_BLENDER'),'Set CAESRBENCH_BLENDER for real pass regression')
    def test_blender_axial_depth_warp_occlusion_and_rgb_preservation(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            script=Path(folder)/'check.py'
            script.write_text('''import sys
sys.path.insert(0,ROOT)
import bpy,numpy as np
from pathlib import Path
from caesrbench.domains.mesh_renderer import render_camera
bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
bpy.ops.mesh.primitive_plane_add(size=2,location=(0,0,3));bpy.context.object.pass_index=1
c=dict(fx=30,fy=35,cx=31,cy=25,skew=0,distortion=[0]*5,world_from_camera=np.eye(4).tolist())
f=Path(FOLDER)
def run(name,camera,passes=True):
 render_camera(bpy.context.scene,camera,f/(name+'.png'),width=64,height=48,samples=1,auxiliary_output=f/(name+'.npz') if passes else None)
 if passes:
  a=np.load(f/(name+'.npz'));z=a['depth'];m=a['silhouette'];assert m.shape==(48,64);assert np.all(z[~m]==0);return z,m
z,m=run('base',c)
assert np.allclose(z[m],3,atol=1e-5),(z[m].min(),z[m].max())
assert not m[0].any() and m[24,30]
# Analytic plane projection has x edges21,41 and y edges13.333,36.667.
y,x=np.mgrid[:48,:64];expected=(x+.5>21)&(x+.5<41)&(y+.5>13.334)&(y+.5<36.666)
assert np.array_equal(m,expected)
run('rgb_only',c,False)
a=bpy.data.images.load(str(f/'base.png'));b=bpy.data.images.load(str(f/'rgb_only.png'))
assert np.array_equal(np.array(a.pixels[:]),np.array(b.pixels[:]))
z,m=run('warped',dict(c,skew=4,distortion=[.06,0,0,0,0]))
assert np.allclose(z[m],3,atol=1e-5)
bpy.ops.mesh.primitive_plane_add(size=.3,location=(0,0,2));bpy.context.object.pass_index=2
z,m=run('occluded',c);assert abs(z[24,30]-2)<1e-5;assert abs(z[18,24]-3)<1e-5
indices=np.load(f/'occluded.npz')['instance_index'];assert indices[24,30]==2;assert indices[18,24]==1;assert indices[0,0]==0
z,m=run('occluded_warped',dict(c,skew=4,distortion=[.06,0,0,0,0]));indices=np.load(f/'occluded_warped.npz')['instance_index'];assert indices[24,30]==2;assert indices[18,24]==1
bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
z,m=run('empty',c);assert not m.any() and not z.any()
print('TRUSTED_RENDER_PASSES_OK')
'''.replace('ROOT',repr(str(root))).replace('FOLDER',repr(folder)))
            result=subprocess.run([os.environ['CAESRBENCH_BLENDER'],'-b','-t','4','--python-exit-code','1','--python',str(script)],capture_output=True,text=True,timeout=120)
            self.assertEqual(result.returncode,0,result.stdout[-6000:]+result.stderr[-3000:])
            self.assertIn('TRUSTED_RENDER_PASSES_OK',result.stdout)

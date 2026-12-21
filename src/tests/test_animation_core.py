"""Boundary, continuous playback and articulated geometry regression tests."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import numpy as np
from caesrbench.domains.animation_capture import asset_digest, canonical_bytes, parse_capture, validate_capture, validate_assets, load_capture, write_capture_directory
from caesrbench.domains.animation_sdk import Animation
from caesrbench.domains.animated_scene import evaluate_animation


def fixture():
    scene={'version':'mesh-capture-v1-dev','meshes':[{'vertices':[[0,0,0],[1,0,0],[0,1,0]],
        'triangles':[[0,1,2]],'materials':[0],'normals':[[[0,0,1]]*3]}],
        'materials':[{'color':[1,0,0],'roughness':.5,'metallic':0}],
        'lights':[],'environment':{'color':[1,1,1],'strength':1},'cameras':[]}
    asset={'scene':scene}; asset['sha256']=asset_digest(asset)
    assets={'shape':asset}; contract={'interval':[0,2],'targets':[{'target_id':'a','asset_id':'shape'}]}
    capture=Animation([0,2],assets).register_rigid_motion('a','shape',[0,2],[[0,0,0],[2,0,0]],[[1,0,0,0],[0,0,0,1]]).to_capture()
    return assets,contract,capture


class AnimationTests(unittest.TestCase):
    def test_continuous_pose_and_query_order(self):
        assets,contract,capture=fixture(); validate_capture(capture,contract,assets)
        mid=evaluate_animation(capture,assets,1)
        np.testing.assert_allclose(mid['targets']['a']['vertices'],[[1,0,0],[1,1,0],[0,0,0]],atol=1e-12)
        for t in [2,0,.2,1.8]:
            evaluate_animation(capture,assets,t)
        self.assertEqual(mid,evaluate_animation(capture,assets,1))
        with self.assertRaises(ValueError): evaluate_animation(capture,assets,-.1)

    def test_nonfinite_time_and_unrepresentable_geometry(self):
        assets,contract,capture=fixture()
        for t in [float('nan'),float('inf'),True,'1']:
            with self.assertRaises(ValueError):evaluate_animation(capture,assets,t)
        capture['bindings'][0]['translations']=[[1e300,1e300,1e300]]*2
        # Finite roots are accepted without an arbitrary world-coordinate quota;
        # evaluation rejects loss of representable triangle geometry explicitly.
        validate_capture(capture,contract,assets)
        with self.assertRaisesRegex(ValueError,'nonrepresentable'):
            evaluate_animation(capture,assets,1)

    def test_quaternion_sign_equivalence(self):
        assets,contract,capture=fixture()
        capture['bindings'][0]['quaternions']=[[1,0,0,0],[-1,0,0,0]]
        validate_capture(capture,contract,assets)
        self.assertEqual(evaluate_animation(capture,assets,1)['targets']['a']['quaternion'],[1,0,0,0])

    def test_hostile_capture(self):
        assets,contract,capture=fixture()
        mutations=[lambda b:b.update(times=[0,0]),lambda b:b.update(times=[0,1]),
            lambda b:b.update(quaternions=[[2,0,0,0],[1,0,0,0]]),
            lambda b:b.update(translations=[[float('nan'),0,0],[0,0,0]]),
            lambda b:b.update(asset_sha256='0'*64),lambda b:b.update(target_id='unknown'),
            lambda b:b.update(extra='payload'),lambda b:b.update(joints={'invented':[0,1]})]
        for mutate in mutations:
            c=deepcopy(capture); mutate(c['bindings'][0])
            with self.assertRaises(ValueError): validate_capture(c,contract,assets)
        with self.assertRaises(ValueError): parse_capture(b'{"version":1,"version":2}',contract,assets)
        assets['shape']['scene']['meshes'][0]['vertices'][1][0]=2
        with self.assertRaises(ValueError): validate_capture(capture,contract,assets)

    def test_skinning_and_hard_joint_limits(self):
        assets,contract,capture=fixture(); asset=assets['shape']
        identity=np.eye(4).tolist()
        asset['rig']={'backend':'linear-blend-skinning-v1','joints':[
            {'name':'hinge','parent':-1,'rest':identity,'kind':'revolute','axis':[0,0,1],'limits':[0,math.pi]}],
            'weights':[[1],[1],[1]]}
        asset['sha256']=asset_digest(asset)
        b=capture['bindings'][0]; b['asset_sha256']=asset['sha256']; b['quaternions']=[[1,0,0,0]]*2
        b['joints']={'hinge':[0,math.pi]}
        validate_capture(capture,contract,assets)
        state=evaluate_animation(capture,assets,1)['targets']['a']
        np.testing.assert_allclose(state['vertices'],[[1,0,0],[1,1,0],[0,0,0]],atol=1e-12)
        np.testing.assert_allclose(state['joint_positions']['hinge'],[1,0,0])
        b['joints']['hinge']=[0,4]
        with self.assertRaises(ValueError):validate_capture(capture,contract,assets)
        asset['rig']['backend']='MANO'
        asset['sha256']=asset_digest(asset)
        with self.assertRaisesRegex(ValueError,'Unsupported trusted rig'):validate_assets(assets)

    def test_pose_corrective_before_skinning(self):
        assets,contract,capture=fixture(); asset=assets['shape']
        basis=np.zeros((3,3,9)); basis[:,2,0]=.1
        asset['rig']={'backend':'pose-corrective-lbs-v1','joints':[
            {'name':'finger','parent':-1,'rest':np.eye(4).tolist(),'kind':'rotation','axis':[0,0,1],'limits':None}],
            'weights':[[1],[1],[1]],'pose_correctives':{'finger':basis.tolist()}}
        asset['sha256']=asset_digest(asset)
        b=capture['bindings'][0];b['asset_sha256']=asset['sha256']
        b['quaternions']=[[1,0,0,0]]*2;b['translations']=[[0,0,0]]*2
        b['joints']={'finger':[[1,0,0,0],[0,0,0,1]]}
        validate_capture(capture,contract,assets)
        state=evaluate_animation(capture,assets,1)['targets']['a']
        np.testing.assert_allclose(np.asarray(state['vertices'])[:,2],[-.1]*3,atol=1e-12)
        asset['rig']['pose_correctives']['finger'][0][0]=[0]*8
        asset['sha256']=asset_digest(asset)
        with self.assertRaises(ValueError):validate_assets(assets)

    def test_parent_local_rest_and_skin_weights(self):
        assets,contract,capture=fixture();asset=assets['shape']
        rest=np.eye(4);rest[0,3]=1
        asset['rig']={'backend':'linear-blend-skinning-v1','joints':[
            {'name':'root','parent':-1,'rest':np.eye(4).tolist(),'kind':'fixed','axis':[0,0,1],'limits':None},
            {'name':'child','parent':0,'rest':rest.tolist(),'kind':'revolute','axis':[0,0,1],'limits':[-math.pi,math.pi]}],
            'weights':[[0,1],[0,1],[0,1]]}
        asset['sha256']=asset_digest(asset)
        b=capture['bindings'][0];b['asset_sha256']=asset['sha256']
        b['translations']=[[0,0,0]]*2;b['quaternions']=[[1,0,0,0]]*2;b['joints']={'child':[0,math.pi]}
        validate_capture(capture,contract,assets)
        state=evaluate_animation(capture,assets,2)['targets']['a']
        np.testing.assert_allclose(state['vertices'],[[2,0,0],[1,0,0],[2,-1,0]],atol=1e-12)
        self.assertEqual(state['joint_positions']['child'],[1,0,0])
        asset['rig']['joints'][0]['parent']=1;asset['sha256']=asset_digest(asset)
        with self.assertRaises(ValueError):validate_assets(assets)

    @unittest.skipUnless(os.environ.get('CAESRBENCH_TEST_BLENDER'), 'Set CAESRBENCH_TEST_BLENDER for real Blender parity')
    def test_blender_playback_parity(self):
        assets,contract,capture=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'assets.json').write_text(json.dumps(assets));(root/'contract.json').write_text(json.dumps(contract))
            submission=root/'source';submission.mkdir()
            (submission/'setup_build.py').write_text('assert __name__ == "__main__"\nimport bpy\nassert bpy.app.version == (4,5,3)\n')
            (submission/'build_animation.py').write_text('def build_animation(asset_dir):\n return '+repr(capture)+'\n')
            script=root/'parity.py'
            script.write_text("import sys;sys.path.insert(0,"+repr(str(Path(__file__).resolve().parents[1]))+")\n"+"""
from pathlib import Path
import json
import numpy as np
import bpy
from caesrbench.domains.animation_build import build
from caesrbench.domains.animation_capture import parse_capture, load_capture
from caesrbench.domains.animated_scene import evaluate_animation
from caesrbench.domains.mesh_renderer import load_scene
root=Path(__file__).parent
assets=json.loads((root/'assets.json').read_text());contract=json.loads((root/'contract.json').read_text())
build(root/'source',root/'assets.json',root/'contract.json',root/'capture/capture.json')
capture=load_capture(root/'capture/capture.json',contract,assets)
world=evaluate_animation(capture,assets,1)
load_scene(world['scene'])
objects=sorted((o for o in bpy.data.objects if o.type=='MESH'),key=lambda o:o.name)
for obj,mesh in zip(objects,world['scene']['meshes']):
    np.testing.assert_allclose([list(obj.matrix_world@v.co) for v in obj.data.vertices],mesh['vertices'],atol=1e-6)
from caesrbench.domains.animation_capture import asset_digest,validate_capture
asset=assets['shape']
asset['rig']={'backend':'linear-blend-skinning-v1','joints':[{'name':'hinge','parent':-1,
    'rest':np.eye(4).tolist(),'kind':'revolute','axis':[0,0,1],'limits':[-4,4]}], 'weights':[[1],[1],[1]]}
asset['sha256']=asset_digest(asset)
b=capture['bindings'][0];b['asset_sha256']=asset['sha256'];b['quaternions']=[[1,0,0,0]]*2
b['joints']={'hinge':[0,float(np.pi)]}
validate_capture(capture,contract,assets)
world=evaluate_animation(capture,assets,1);load_scene(world['scene'])
obj=next(o for o in bpy.data.objects if o.type=='MESH')
np.testing.assert_allclose([list(obj.matrix_world@v.co) for v in obj.data.vertices],[[1,0,0],[1,1,0],[0,0,0]],atol=1e-6)
""")
            result=subprocess.run([os.environ['CAESRBENCH_TEST_BLENDER'],'--background','--factory-startup',
                '--python-exit-code','1','--python',str(script)],capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_binary_roundtrip_and_hostile_descriptors(self):
        assets,contract,capture=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);write_capture_directory(capture,root)
            self.assertEqual(load_capture(root,contract,assets),capture)
            original=json.loads((root/'capture.json').read_text())
            mutations=[lambda d:d.update(shape=[2**62,3]),lambda d:d.update(dtype='object'),
                lambda d:d.update(path='../outside'),lambda d:d.update(bytes=1),
                lambda d:d.update(sha256='0'*64),lambda d:d.update(extra=1)]
            for mutate in mutations:
                metadata=deepcopy(original);mutate(metadata['bindings'][0]['translations'])
                (root/'capture.json').write_text(json.dumps(metadata))
                with self.assertRaises(ValueError):load_capture(root,contract,assets)
            (root/'capture.json').write_text(json.dumps(original))
            first=root/original['bindings'][0]['times']['path']
            saved=first.read_bytes();first.write_bytes(saved+b'\0')
            with self.assertRaises(ValueError):load_capture(root,contract,assets)
            first.write_bytes(saved)
            (root/'undeclared').write_bytes(b'')
            with self.assertRaises(ValueError):load_capture(root,contract,assets)
            (root/'undeclared').unlink()
            first.unlink();first.symlink_to(root/'capture.json')
            with self.assertRaises(ValueError):load_capture(root,contract,assets)

    def test_binary_articulated_roundtrip(self):
        assets,contract,capture=fixture();asset=assets['shape']
        asset['rig']={'backend':'linear-blend-skinning-v1','joints':[
            {'name':'r','parent':-1,'rest':np.eye(4).tolist(),'kind':'rotation','axis':[0,0,1],'limits':None}],
            'weights':[[1],[1],[1]]}
        asset['sha256']=asset_digest(asset)
        capture['bindings'][0]['asset_sha256']=asset['sha256']
        capture['bindings'][0]['joints']={'r':[[1,0,0,0],[0,0,0,1]]}
        with tempfile.TemporaryDirectory() as tmp:
            write_capture_directory(capture,tmp)
            self.assertEqual(load_capture(tmp,contract,assets),capture)

    def test_builder_calls_once_and_runs_setup(self):
        assets,contract,capture=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp); (p/'assets.json').write_text(json.dumps(assets)); (p/'contract.json').write_text(json.dumps(contract))
            submission=p/'submission'; submission.mkdir()
            (submission/'setup_build.py').write_text('import os\nos.environ["ANIMATION_SETUP_TEST"]="ready"\n')
            (submission/'build_animation.py').write_text('import os\ndef build_animation(asset_dir):\n assert os.environ["ANIMATION_SETUP_TEST"]=="ready"\n return '+repr(capture)+'\n')
            subprocess.run([sys.executable,'-m','caesrbench.domains.animation_build','--submission',str(submission),
                '--assets',str(p/'assets.json'),'--contract',str(p/'contract.json'),'--output',str(p/'capture/capture.json')],check=True)
            self.assertEqual(load_capture(p/'capture/capture.json',contract,assets),capture)


if __name__=='__main__':unittest.main()

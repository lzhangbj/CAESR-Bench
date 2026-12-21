"""Current judge/counterexamples and branch/protocol checks. No controller solutions."""
import unittest,uuid,tempfile,json
from pathlib import Path
import numpy as np,mujoco
from scipy.spatial.transform import Rotation
from caesrbench.tasks.d9_1_inhand.interface import World,PROFILE,public_spec
from caesrbench.tasks.d9_1_inhand.task import Case,case_names,contract
from caesrbench.tasks.d9_1_inhand.scene import PALM_R
from caesrbench.tasks.c3_common.wave1_profiles import build_gateway,policy_module,budget_metadata
from caesrbench.tasks.c3_common.wave1_policy_outer import run_case

class Tests(unittest.TestCase):
 def setUp(self):
  self.w=World(renderer=None);self.g=build_gateway(PROFILE,self.w,session_id='test')
 def tearDown(self):self.w.close()
 def call(self,op,**kwargs):
  return self.g.handle({**dict(op=op,session_id='test',request_id=uuid.uuid4().hex,episode_id=self.g.episode_id,expected_tick=self.g.tick),**kwargs})
 def action(self):return dict(joint_targets_rad=self.w.task.world.target.tolist())
 def pose(self,yaw=0):
  c=self.w.task;w=c.world
  w.d.qpos[w.oq:w.oq+3]=[-.025,0,.28608]
  q=np.empty(4);mujoco.mju_mat2Quat(q,Rotation.from_euler('z',yaw,degrees=True).as_matrix().ravel());w.d.qpos[w.oq+3:w.oq+7]=q
  w.d.qvel[:]=0;mujoco.mj_forward(w.m,w.d)
  return c
 def test_six_initial_states(self):
  self.assertEqual(len(case_names()),6)
  for n in case_names():
   c=Case(n);s=c.sample();self.assertTrue(s['held']);self.assertGreater(s['normal_error_deg'],80)
   self.assertEqual(c.score()['score'],0);self.assertEqual(c.stable_substeps,0)
 def test_flip_turn_window_and_efficiency(self):
  c=self.pose(45);self.assertEqual(c.score()['score'],20)
  c=self.pose(0);self.assertEqual(c.score()['score'],40)
  c.stable_substeps=19999;self.assertEqual(c.score()['score'],40)
  c.stable_substeps=20000;c.world.ticks=400;self.assertEqual(c.score()['score'],100)
  c.world.ticks=800;self.assertEqual(c.score()['score'],80)
  c=self.pose(45);c._substep(c.world);self.assertEqual(c.score()['score'],20)
 def test_external_failure_does_not_stop_and_rewind_restores(self):
  c=self.w.task;c.invalid_reason='external_contact';self.assertEqual(c.score()['score'],0)
  self.assertTrue(self.call('step',action=self.action())['ok']);self.assertFalse(c.terminated)
  self.call('rewind',n=1);self.assertIsNone(c.invalid_reason)
 def test_airborne_and_envelope_recoverable(self):
  c=self.pose();w=c.world;w.d.qpos[w.oq+2]=1.;mujoco.mj_forward(w.m,w.d);c._substep(w)
  self.assertFalse(c.sample()['held']);self.assertIsNone(c.invalid_reason)
 def test_batch_atomic_rewind_and_dedup(self):
  a=self.action();bad=dict(joint_targets_rad=[9]*16)
  r=self.call('execute',actions=[a,bad]);self.assertFalse(r['ok']);self.assertEqual(r['error']['batch_index'],1);self.assertEqual(self.g.tick,0)
  request=dict(op='execute',actions=[a]*7,session_id='test',request_id='repeat',episode_id=self.g.episode_id,expected_tick=0)
  r=self.g.handle(request);self.assertNotIn('observations',r);self.assertEqual(r['executed_actions'],7)
  self.g.handle(request);self.assertEqual(self.g.tick,7)
  state=self.w.task.world.snapshot()['state'].copy()
  self.call('rewind',n=7);self.call('execute',actions=[a]*7)
  np.testing.assert_array_equal(state,self.w.task.world.snapshot()['state'])
  self.assertEqual(self.g.tick,7)
 def test_final_anonymity_and_horizon_clipping(self):
  self.g=build_gateway(PROFILE,self.w,session_id='test',stage='evaluation')
  for n in case_names():
   self.g=build_gateway(PROFILE,self.w,session_id='test',stage='evaluation')
   r=self.call('__reset_case',case=n);self.assertEqual(r['observation']['case'],'evaluation');self.assertEqual(r['case_file']['name'],'evaluation')
   self.assertEqual(set(r['observation']['budget']),{'episode_ticks_remaining'})
  self.g.budget.horizon=3;r=self.call('execute',actions=[self.action()]*5)
  self.assertEqual(r['executed_actions'],3);self.assertEqual(r['stop_reason'],'horizon')
  self.assertFalse(self.call('rewind',n=1)['ok'])
 def test_current_state_policy_caps_whole_batch(self):
  self.call('execute',actions=[self.action()]*4);a=self.action();seen=[]
  class Mailbox:
   def wait_ready(self,d):pass
   def close(self):pass
   def request(self,msg,timeout):
    if msg['op']=='init':return {'ready':True}
    seen.append(msg['observation']);return {'action':[a]*20}
  report=run_case(lambda op,**kw:self.call(op,**kw),Mailbox(),case='dev_1',limits=dict(init_s=60,callback_s=10,lifetime_s=6000),current_state=True,max_steps=3,batch_max_actions=20)
  self.assertEqual(seen[0]['tick'],4);self.assertIn('score',seen[0]['feedback'])
  self.assertEqual(self.g.tick,7);self.assertEqual(report['executed_steps'],3)
  self.assertEqual(report['status'],'max_steps');self.assertIsNone(self.g.terminal)
 def test_stop_run_retains_current_state(self):
  from caesrbench.tasks.c3_common.wave1_policy_outer import PolicyStopped
  self.call('execute',actions=[self.action()]*4)
  class Mailbox:
   def wait_ready(self,d):pass
   def close(self):pass
   def request(self,msg,timeout):
    if msg['op']=='init':return {'ready':True}
    raise PolicyStopped('user_stop')
  r=run_case(lambda op,**kw:self.call(op,**kw),Mailbox(),case='dev_1',limits=dict(init_s=60,callback_s=10,lifetime_s=6000),current_state=True,max_steps=20)
  self.assertEqual(r['status'],'user_stop');self.assertEqual(self.g.tick,4)
  self.assertEqual(r['executed_steps'],0);self.assertIsNone(self.g.terminal)
  self.assertTrue(self.call('step',action=self.action())['ok'])
 def test_private_stop_marker_interrupts_mailbox(self):
  from caesrbench.tasks.c3_common.wave1_policy_outer import Mailbox,PolicyStopped
  import time
  with tempfile.TemporaryDirectory() as tmp:
   m=Mailbox(Path(tmp)/'mail',command_state=Path(tmp)/'missing')
   m.stop_file=Path(tmp)/'stop';m.stop_file.touch()
   try:
    with self.assertRaises(PolicyStopped):m.wait_ready(time.monotonic()+1)
    with self.assertRaises(PolicyStopped):m.request({'op':'act'},1)
   finally:m.close()
 def test_task_rollback_on_half_action_failure(self):
  c=self.w.task;before=c.world.snapshot()['state'].copy();original=c._substep
  def fail(w):raise RuntimeError('synthetic physics failure')
  c._substep=fail;r=self.call('step',action=self.action());c._substep=original
  self.assertFalse(r['ok']);self.assertEqual(r['error']['code'],'simulator_failure');self.assertEqual(self.g.tick,0)
  np.testing.assert_array_equal(before,c.world.snapshot()['state'])
 def test_profile_public_contract(self):
  self.assertEqual(policy_module(PROFILE).final_case_names(),case_names())
  b=budget_metadata(PROFILE);self.assertIsNone(b['development_total_ticks']);self.assertIsNone(b['development_trials']);self.assertIsNone(b['episode_ticks'])
  p=public_spec();self.assertNotIn('efficiency_max',p['scoring']);self.assertNotIn('reference_ticks',p['scoring'])
 def test_final_aggregate_includes_both_groups(self):
  from caesrbench.tasks.d9_1_inhand.policy_eval import aggregate
  rows=[dict(case=n,score=100 if n.startswith('dev') else 20,success=n.startswith('dev')) for n in case_names()]
  r=aggregate(rows);self.assertEqual(r['score'],60);self.assertEqual(r['success_rate'],.5)
  self.assertEqual(r['dev']['score'],100);self.assertEqual(r['hidden']['score'],20)
  with self.assertRaises(ValueError):aggregate(rows[:-1])
 def test_new_bundle_self_contained(self):
  from caesrbench.tasks.c3_common.session import wave1_simulator_tree
  import subprocess,sys,os
  with tempfile.TemporaryDirectory() as t:
   root,inventory=wave1_simulator_tree(t,PROFILE)
   code="from caesrbench.tasks.c3_common.wave1_profiles import build_world,build_gateway;w=build_world('d91-inhand-policy',renderer=None);g=build_gateway('d91-inhand-policy',w,session_id='x');assert g.tick==0"
   result=subprocess.run([sys.executable,'-c',code],env={**os.environ,'PYTHONPATH':str(root)},cwd=t,capture_output=True,text=True)
   self.assertEqual(result.returncode,0,result.stderr)

if __name__=='__main__':unittest.main()

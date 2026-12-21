"""V4 protocol and counterexample tests; no reference solution or model run."""
import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from caesrbench.tasks.d9_3_docking.interface import World,PROFILE,public_spec
from caesrbench.tasks.d9_3_docking.family import development_cases,held_out_cases
from caesrbench.tasks.d9_3_docking.task import DockingTask,MIN_USABLE_FUEL_KG
from caesrbench.tasks.c3_common.wave1_profiles import build_gateway,budget_metadata

ZERO={'pulse_s':[0.]*12,'lock':0}
class Contract(unittest.TestCase):
 def setUp(self):
  self.w=World(renderer=None);self.g=build_gateway(PROFILE,self.w,session_id='x');self.n=0
 def tearDown(self):self.w.close()
 def call(self,op,**kw):
  self.n+=1;return self.g.handle(dict(dict(session_id='x',request_id=str(self.n),op=op,episode_id=self.g.episode_id,expected_tick=self.g.tick),**kw))
 def test_feedback_serializable_after_action_and_rewind(self):
  from caesrbench.tasks.c3_common.transport import encode,decode
  for op,kw in [('step',dict(action=ZERO)),('execute',dict(actions=[ZERO]*3)),('rewind',dict(n=2)),('observe',{})]:
   r=self.call(op,**kw);self.assertTrue(r['ok']);self.assertTrue(decode(encode(r))['ok'])
 def test_public_feedback_schema(self):
  from caesrbench.tasks.d9_3_docking.interface import SPEC
  schema=SPEC.to_dict()['observation']['feedback']
  self.assertTrue({'success','subgoals','terminated','can_continue'}<=set(schema))
  self.assertFalse({'score','efficiency_score'} & set(schema))
 def test_initial_six(self):
  cases=development_cases()+held_out_cases();self.assertEqual(len(cases),6)
  for c in cases:
   self.w.select_case(c);self.assertEqual(self.w.task.score()['score'],0);self.assertFalse(self.w.terminated)
 def test_batch_atomic_and_dedup(self):
  bad=copy.deepcopy(ZERO);bad['pulse_s'][3]=.009
  r=self.call('execute',actions=[ZERO,bad]);self.assertFalse(r['ok']);self.assertEqual(r['error']['batch_index'],1);self.assertEqual(self.g.tick,0)
  req=dict(session_id='x',request_id='unique',op='step',episode_id=self.g.episode_id,expected_tick=0,action=ZERO)
  r=self.g.handle(req);self.assertTrue(r['ok']);self.g.handle(req);self.assertEqual(self.g.tick,1)
 def test_batch_only_terminal_and_limit(self):
  r=self.call('execute',actions=[ZERO]*20,run_remaining=3);self.assertEqual(r['executed_actions'],3);self.assertEqual(r['requested_actions'],20)
  self.assertNotIn('observations',r);self.assertNotIn('terminal',r);self.assertEqual(r['stop_reason'],'max_steps');self.assertEqual(self.g.tick,3)
 def test_rewind_exact_new_branch(self):
  a=copy.deepcopy(ZERO);a['pulse_s'][0]=.01
  self.call('step',action=a);before=self.w.task.snapshot()
  self.call('execute',actions=[a]*3);r=self.call('rewind',n=3);self.assertTrue(r['ok']);after=self.w.task.snapshot()
  np.testing.assert_array_equal(before['world']['state'],after['world']['state']);self.assertEqual(before['world']['fuel'],after['world']['fuel'])
  self.call('step',action=ZERO);self.assertEqual(self.g.tick,2);self.assertEqual(len(self.g.checkpoints),3)
 def test_fuel_failure_batch_stop(self):
  self.w.task.world.fuel=0.;r=self.call('execute',actions=[ZERO]*5)
  self.assertEqual(r['executed_actions'],1);self.assertEqual(r['stop_reason'],'fuel_exhausted_without_capture');self.assertEqual(self.g.tick,1)
  self.assertFalse(self.call('step',action=ZERO)['ok']);self.assertTrue(self.call('rewind',n=1)['ok']);self.assertFalse(self.w.terminated)
 def test_fuel_threshold_not_requested_cost(self):
  w=self.w.task.world;w.fuel=MIN_USABLE_FUEL_KG*2
  with patch.object(w,'predicates',return_value=(False,False,False)):
   self.w.task._substep(w)
  self.assertFalse(self.w.terminated)
 def test_captured_empty_fuel_can_wait_then_loss_fails(self):
  t=self.w.task;w=t.world;w.fuel=0
  with patch.object(w,'predicates',return_value=(True,True,True)):
   for _ in range(21):t.step([0.]*12,True)
   self.assertFalse(t.failure);self.assertTrue(t.score()['success']);self.assertEqual(w.last_pulses.sum(),0)
  with patch.object(w,'predicates',return_value=(True,False,False)):t.step([0.]*12,True)
  self.assertEqual(t.failure,'fuel_exhausted_without_capture');self.assertFalse(t.score()['success'])
 def test_window_reset_without_capture_loss(self):
  t=self.w.task;w=t.world;w.fuel=0
  with patch.object(w,'predicates',return_value=(True,True,False)):
   t.step([0.]*12,True);self.assertFalse(t.failure);self.assertEqual(w.stable,0)
 def test_failure_no_stability_or_efficiency(self):
  t=self.w.task;t.failure='structural_collision';t.world.stable=3
  with patch.object(t.world,'predicates',return_value=(True,True,True)):
   s=t.score();self.assertEqual(s['score'],40);self.assertFalse(s['success']);self.assertEqual(s['efficiency_score'],0)
 def test_efficiency_reference(self):
  t=self.w.task;t.world.stable=3
  with patch.object(t.world,'predicates',return_value=(True,True,True)):
   for n,expected in [(300,100),(600,80)]:t.world.ticks=n;self.assertEqual(t.score()['score'],expected)
 def test_no_distance_cutoff(self):
  t=self.w.task;t.world.d.qpos[t.world.vq]=100
  t.step([0.]*12,False);self.assertFalse(t.terminated)
 def test_success_does_not_stop_batch(self):
  with patch.object(self.w.task.world,'predicates',return_value=(True,True,True)):
   self.w.task.world.stable=3;r=self.call('execute',actions=[ZERO]*20)
  self.assertEqual(r['executed_actions'],20);self.assertNotIn('terminal',r)
 def test_failed_physics_action_rollback(self):
  t=self.w.task;before=t.snapshot();original=t.world.step
  def fail(*a,**k):original(*a,**k);raise RuntimeError('synthetic numerical fault')
  with patch.object(t.world,'step',side_effect=fail):r=self.call('step',action=ZERO)
  self.assertEqual(r['error']['code'],'simulator_failure');self.assertEqual(t.ticks,0);np.testing.assert_array_equal(before['world']['state'],t.snapshot()['world']['state'])
 def test_final_identity_horizon(self):
  g=build_gateway(PROFILE,self.w,session_id='y',stage='evaluation');g.budget.horizon=2
  r=g.handle(dict(session_id='y',request_id='1',op='__reset_case',case='dev_1'));self.assertEqual(r['case_file']['name'],'evaluation');self.assertEqual(r['case_file']['target_port'],'A')
  r=g.handle(dict(session_id='y',request_id='2',op='execute',episode_id=g.episode_id,expected_tick=0,actions=[ZERO]*3))
  self.assertEqual(r['executed_actions'],2);self.assertEqual(r['stop_reason'],'horizon');self.assertEqual(r['observation']['case'],'evaluation');self.assertEqual(r['terminal']['case'],'evaluation')
  self.assertFalse(g.handle(dict(session_id='y',request_id='3',op='rewind',n=1))['ok'])
 def test_public_no_hidden_parameters(self):
  p=public_spec();self.assertEqual(p['family']['held_out_case_count'],3);self.assertNotIn('heldout_1',json.dumps(p));self.assertIsNone(budget_metadata(PROFILE)['development_total_ticks'])
 def test_physical_collision_latches(self):
  import mujoco
  t=self.w.task;w=t.world;w.d.qpos[w.vq:w.vq+3]=[0,0,0];mujoco.mj_forward(w.m,w.d)
  self.assertTrue(t.structural_contact());t._substep(w);self.assertEqual(t.failure,'structural_collision')
 def test_rewind_contact_and_stability(self):
  t=self.w.task;w=t.world;w.ever_contact=True;w.stable=1.2;s=t.snapshot();w.ever_contact=False;w.stable=0;t.failure='structural_collision';t.restore(s)
  self.assertTrue(w.ever_contact);self.assertEqual(w.stable,1.2);self.assertIsNone(t.failure)
 def test_aggregate(self):
  from caesrbench.tasks.d9_3_docking.policy_eval import aggregate
  # Use actual base scorer records, not a presumed aggregate input schema.
  rows=[]
  for c in development_cases()+held_out_cases():
   t=DockingTask(c);rows.append(dict(case=c.name,status='ok',**t.score()))
  result=aggregate(rows);self.assertEqual(result['dev']['score'],0);self.assertEqual(result['hidden']['score'],0)
 def test_terminal_notification_and_current_state(self):
  from caesrbench.tasks.c3_common.wave1_policy_outer import run_case
  self.call('execute',actions=[ZERO]*4)
  class Mail:
   def __init__(self):self.events=[]
   def wait_ready(self,deadline):pass
   def close(self):pass
   def request(self,msg,timeout):
    self.events.append(msg)
    if msg['op']=='init':return {'ready':True}
    if msg['op']=='terminal':return {'ack':True}
    return {'action':[ZERO]*20}
  m=Mail();r=run_case(self.call,m,case='dev_1',limits=dict(init_s=60,callback_s=10,lifetime_s=120),current_state=True,max_steps=3,batch_max_actions=20,terminal_notification=True)
  self.assertEqual(r['start_tick'],4);self.assertEqual(r['executed_steps'],3);self.assertTrue(r['terminal_notification_delivered']);self.assertEqual(m.events[-1]['observation']['tick'],7);self.assertEqual(self.g.tick,7)
 def test_terminal_notification_on_failure(self):
  from caesrbench.tasks.c3_common.wave1_policy_outer import run_case
  self.w.task.world.fuel=0
  class Mail:
   def wait_ready(self,d):pass
   def close(self):pass
   def request(self,msg,timeout):
    if msg['op']=='init':return {'ready':True}
    if msg['op']=='terminal':
     assert msg['observation']['tick']==1
     assert msg['result']['task_failure']=='fuel_exhausted_without_capture'
     return {'ack':True}
    return {'action':ZERO}
  r=run_case(self.call,Mail(),case='dev_1',limits=dict(init_s=60,callback_s=10,lifetime_s=120),current_state=True,terminal_notification=True)
  self.assertTrue(r['terminal_notification_delivered']);self.assertEqual(r['terminal']['termination_reason'],'fuel_exhausted_without_capture')
 def test_source_boundary(self):
  from caesrbench.tasks.c3_common.session import wave1_simulator_tree
  with tempfile.TemporaryDirectory() as tmp:
   source,inventory=wave1_simulator_tree(tmp,PROFILE)
   names=[x for x in inventory if 'd9_3_docking' in x]
   self.assertTrue(any(x.endswith('task.py') for x in names))
   self.assertTrue(any(x.endswith('blender_style.py') for x in names))
   for texture in ('foil_normal.png','foil_rough.png'):
    self.assertTrue(any(x.endswith('/assets/'+texture) for x in names))
   self.assertFalse(any(x.endswith(('reference.py','release.py')) or 'baseline' in x for x in names))
 def test_action_time_and_fault_state(self):
  self.call('step',action=ZERO);t=self.g.tick;self.call('get_time');self.call('observe');self.assertEqual(self.g.tick,t)
  r=self.call('end_episode');self.assertTrue(r['ok']);self.assertTrue(self.call('step',action=ZERO)['ok'])
if __name__=='__main__':unittest.main()

"""Non-model regressions: actual task/gateway and policy-runner protocol."""
import copy,json,unittest
from unittest.mock import patch
import numpy as np
from caesrbench.tasks.d9_4_slung_load.interface import World,PROFILE,public_spec
from caesrbench.tasks.d9_4_slung_load.family import CASES
from caesrbench.tasks.c3_common.wave1_profiles import build_gateway,budget_metadata

class Contract(unittest.TestCase):
 def setUp(self):
  self.w=World(renderer=None);self.g=build_gateway(PROFILE,self.w,session_id='x');self.n=0
  self.a=dict(motor_rpm=self.w.task.world.rpm.tolist(),release=0)
 def tearDown(self):self.w.close()
 def call(self,op,**kw):
  self.n+=1
  return self.g.handle(dict(dict(session_id='x',request_id=str(self.n),op=op,episode_id=self.g.episode_id,expected_tick=self.g.tick),**kw))
 def test_six_initial_states(self):
  for case in CASES:
   self.w.select_case(case);self.assertEqual(self.w.task.score()['score'],0);self.assertFalse(self.w.terminated)
 def test_feedback_and_wall_only(self):
  r=self.call('step',action=self.a);self.assertTrue(r['ok']);json.dumps(r)
  self.assertIn('score_delta',r['observation']['feedback']);self.assertGreater(r['observation']['budget']['remaining_seconds'],0)
  self.assertIsNone(budget_metadata(PROFILE)['development_total_ticks']);self.assertIsNone(self.g.budget.horizon)
  self.assertGreater(self.call('get_time')['remaining_seconds'],0)
 def test_atomic_validation_dedup(self):
  bad=copy.deepcopy(self.a);bad['motor_rpm'][2]=10000
  r=self.call('execute',actions=[self.a,bad]);self.assertFalse(r['ok']);self.assertEqual(r['error']['batch_index'],1);self.assertEqual(self.g.tick,0)
  q=dict(session_id='x',request_id='dup',op='step',episode_id=self.g.episode_id,expected_tick=0,action=self.a)
  self.assertTrue(self.g.handle(q)['ok']);self.g.handle(q);self.assertEqual(self.g.tick,1)
 def test_rewind_exact_deterministic_continuation(self):
  self.call('execute',actions=[self.a]*10);s=self.w.task.snapshot()
  self.call('execute',actions=[self.a]*10);expected=self.w.task.snapshot()
  self.call('rewind',n=10);actual=self.w.task.snapshot()
  for key in ('state','qacc','sensors','rpm'):np.testing.assert_array_equal(s[key],actual[key])
  self.call('execute',actions=[self.a]*10);actual=self.w.task.snapshot()
  for key in ('state','qacc','sensors','rpm'):np.testing.assert_array_equal(expected[key],actual[key])
  self.assertEqual(len(self.g.checkpoints),21)
 def test_release_failure_stops_and_rewind_restores_latch(self):
  a=dict(self.a,release=1);r=self.call('execute',actions=[a]*10)
  self.assertEqual(r['executed_actions'],1);self.assertEqual(r['stop_reason'],'release_before_valid_route_and_supported_placement')
  self.assertTrue(self.w.task.world.released);self.assertFalse(self.call('step',action=self.a)['ok'])
  self.call('rewind',n=1);self.assertFalse(self.w.task.world.released);self.assertEqual(self.w.model.tendon_limited[0],1)
  self.assertFalse(self.w.task.judge.invalid);self.assertTrue(self.call('step',action=self.a)['ok'])
 def test_fault_rolls_back_complete_action(self):
  before=self.w.task.snapshot();original=self.w.task.world.step
  def fail(*a,**kw):original(*a,**kw);raise RuntimeError('injected physics error')
  with patch.object(self.w.task.world,'step',side_effect=fail):r=self.call('step',action=self.a)
  self.assertEqual(r['error']['code'],'simulator_failure');self.assertEqual(self.g.tick,0)
  np.testing.assert_array_equal(before['state'],self.w.task.snapshot()['state'])
 def test_current_state_policy_batch(self):
  from caesrbench.tasks.c3_common.wave1_policy_outer import run_case
  self.call('execute',actions=[self.a]*4);action=self.a
  class Mail:
   def __init__(self):self.events=[]
   def wait_ready(self,d):pass
   def close(self):pass
   def request(self,msg,timeout):
    self.events.append(msg)
    if msg['op']=='init':return {'ready':True}
    if msg['op']=='terminal':return {'ack':True}
    return {'action':[action]*20}
  mail=Mail();r=run_case(self.call,mail,case='dev_1',limits=dict(init_s=60,callback_s=10,lifetime_s=120),current_state=True,max_steps=3,batch_max_actions=20,terminal_notification=True)
  self.assertEqual(r['start_tick'],4);self.assertEqual(r['executed_steps'],3);self.assertEqual(self.g.tick,7)
  self.assertTrue(r['terminal_notification_delivered']);self.assertEqual(mail.events[-1]['observation']['tick'],7)
 def test_final_anonymous_horizon(self):
  g=build_gateway(PROFILE,self.w,session_id='y',stage='evaluation');g.budget.horizon=2
  r=g.handle(dict(session_id='y',request_id='1',op='__reset_case',case='test_2'))
  self.assertEqual(r['case_file']['name'],'evaluation');self.assertEqual(r['observation']['case'],'evaluation')
  r=g.handle(dict(session_id='y',request_id='2',op='execute',episode_id=g.episode_id,expected_tick=0,actions=[self.a]*3))
  self.assertEqual(r['executed_actions'],2);self.assertEqual(r['stop_reason'],'horizon')
  self.assertEqual(r['terminal']['case'],'evaluation');self.assertNotIn('test_2',json.dumps(r))
 def test_checkpoint_formula_and_later_failure(self):
  t=self.w.task;j=t.judge;w=t.world;j.checkpoints=[True]*3;j.progress={w.drone:3,w.load:3}
  j.window=[(0,True,True,True),(2,True,True,True)];w.released=True;j.release_valid=True
  for ticks,expected in [(1000,100),(2000,80)]:
   t.ticks=w.tick=ticks;self.assertEqual(t.score()['score'],expected)
  j.fail('gate_contact');self.assertEqual(t.score()['score'],30);self.assertFalse(t.score()['success'])
  j.invalid=[];j.window[-1]=(2,False,False,False);self.assertEqual(t.score()['score'],30)
 def test_only_returned_sensor_sample_rendered(self):
  class Renderer:
   def __init__(self):self.calls=[]
   def sync(self,data):pass
   def render(self,names):
    self.calls.append(names);return {n:(np.zeros((360,640,3),dtype=np.uint8),None) for n in names}
   def close(self):pass
  self.w.renderer_kind='blender';renderer=Renderer();self.w._renderer=renderer
  r=self.call('execute',actions=[self.a]*20)
  self.assertEqual(len(renderer.calls),1);self.assertEqual(r['observation']['cameras']['forward']['tick'],20)
  self.call('observe');self.assertEqual(len(renderer.calls),1)
  self.call('step',action=self.a);self.assertEqual(len(renderer.calls),1)
  self.call('rewind',n=2);self.assertEqual(len(renderer.calls),2)
  self.assertEqual(self.w._frames['forward']['tick'],10)
 def test_aggregate_and_public_bounds(self):
  from caesrbench.tasks.d9_4_slung_load.policy_eval import aggregate
  rows=[dict(case=c,status='ok',**self.w.task.score()) for c in CASES]
  r=aggregate(rows);self.assertEqual(r['dev']['score'],0);self.assertEqual(r['hidden']['score'],0)
  rows[0]['status']='simulator_failure'
  with self.assertRaises(ValueError):aggregate(rows)
  self.assertEqual(public_spec()['family']['development_cases'],['dev_1','dev_2','dev_3'])
  self.assertNotIn('20261029',json.dumps(public_spec()))
  self.assertNotIn('odometry_bias_fixed_m',public_spec()['sensors'])
  from caesrbench.tasks.d9_4_slung_load.interface import public_robot_model
  self.assertNotIn('pos_in_parent_m',public_robot_model()['bodies']['drone'])

 def test_geometry_boundary_all_cases(self):
  import mujoco as mj
  from caesrbench.tasks.d9_4_slung_load.evaluation import Judge
  for case in CASES:
   self.w.select_case(case);w=self.w.task.world;c=w.c
   for i in range(3):
    z=c.gate_bottom[i]+(c.gate_height[i]+c.length+.382)/2
    for dy,legal in ((0,True),(c.gate_width[i]/2,False)):
     w.data.qpos[:3]=[c.gate_x[i],c.gate_y[i]+dy,z];w.data.qpos[3:7]=[1,0,0,0]
     w.data.qpos[7:10]=[c.gate_x[i],c.gate_y[i]+dy,z-.18-c.length-.15];w.data.qpos[10:14]=[1,0,0,0]
     w.data.qvel[:]=0;mj.mj_forward(w.model,w.data)
     j=Judge(w);j.observe(w);self.assertEqual(not bool(j.invalid),legal)
 def test_success_does_not_stop(self):
  original=self.w.task.score
  def success():
   r=original();r['success']=True;r['score']=100;return r
  with patch.object(self.w.task,'score',side_effect=success):r=self.call('execute',actions=[self.a]*20)
  self.assertEqual(r['executed_actions'],20);self.assertNotIn('terminal',r)
 def test_none_preserves_current_state(self):
  from caesrbench.tasks.c3_common.wave1_policy_outer import run_case
  self.call('step',action=self.a)
  class Mail:
   def wait_ready(self,d):pass
   def close(self):pass
   def request(self,msg,timeout):
    return {'ready':True} if msg['op']=='init' else {'action':None}
  r=run_case(self.call,Mail(),case='dev_1',limits=dict(init_s=60,callback_s=10,lifetime_s=120),current_state=True,max_steps=3,batch_max_actions=20)
  self.assertEqual(r['executed_steps'],0);self.assertEqual(self.g.tick,1)
  self.assertTrue(self.call('step',action=self.a)['ok'])
 def test_staged_package_excludes_solvers(self):
  import tempfile
  from caesrbench.tasks.c3_common.session import wave1_simulator_tree
  with tempfile.TemporaryDirectory() as tmp:
   _,names=wave1_simulator_tree(tmp,PROFILE)
   task=[n for n in names if 'd9_4_slung_load' in n]
   self.assertFalse(any('witness' in n or 'reference' in n for n in task))
   self.assertTrue(any(n.endswith('assets/surface.png') for n in task))

 def test_renderer_preparation_tick_zero_and_reset_identity(self):
  from caesrbench.tasks.d9_4_slung_load.preflight import check_renderer
  class Renderer:
   def sync(self,data):pass
   def render(self,names):return {n:(np.zeros((360,640,3),dtype=np.uint8),None) for n in names}
   def close(self):pass
  self.w.renderer_kind='blender';self.w._renderer=Renderer()
  before=self.w.data.qpos.copy();r=check_renderer(self.w)
  self.assertEqual(r['status'],'passed');self.assertTrue(r['before_active_budget'])
  self.assertEqual(self.w.tick,0);np.testing.assert_array_equal(before,self.w.data.qpos)

if __name__=='__main__':unittest.main()

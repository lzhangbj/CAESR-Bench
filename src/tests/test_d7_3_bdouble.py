"""Model-free D7.3 geometry, state boundary, scoring and lifecycle regressions."""
import json
import uuid
from pathlib import Path

import mujoco
import numpy as np
import pytest

from caesrbench.tasks.d7_3_bdouble import interface as api
from caesrbench.tasks.d7_3_bdouble.scene import TruckWorld,SceneSpec
from caesrbench.tasks.d7_3_bdouble.task import D73Task,contract,inside,footprint
from caesrbench.tasks.c3_common.interface_spec import spec_from_dict
from caesrbench.tasks.d7_3_bdouble.gateway import Gateway
from caesrbench.tasks.c3_common.wave1_package import build_public,verify_manifest

HOLD={'steering_wheel_target_rad':0,'throttle':0,'brake':1,'gear':0}

@pytest.mark.parametrize('gear',[.1,True,None,'1',2,float('nan')])
def test_gear_rejected_by_sdk_and_server_schema(gear):
 for spec in (api.SPEC,spec_from_dict(json.loads(api.SPEC.to_json()))):
  with pytest.raises(ValueError):spec.validate_action({**HOLD,'gear':gear})

@pytest.mark.parametrize('gear',[-1,0,1])
def test_gear_valid(gear):
 assert api.SPEC.validate_action({**HOLD,'gear':gear})[-1]==gear


def test_public_package_no_pose_or_solution(tmp_path):
 build_public(tmp_path,api.PROFILE,write_initial=False)
 assert verify_manifest(tmp_path)
 model=json.loads((tmp_path/'robot_model.json').read_text())
 assert 'pos_in_parent_m' not in model['bodies']['tractor']
 assert 'quat_in_parent_wxyz' not in model['bodies']['tractor']
 cams=json.loads((tmp_path/'camera_calibration.json').read_text())['cameras']
 assert set(cams)=={'front','mirror_left','mirror_right'}
 assert all('world_pose_at_reset' not in v for v in cams.values())
 assert all(not c.depth for c in api.SPEC.cameras)
 scene=json.loads((tmp_path/'scene.json').read_text())
 assert 'start_x' not in json.dumps(scene)
 assert not any('witness' in p.name for p in tmp_path.rglob('*'))


def test_initial_nonpenetrating_and_noop_zero():
 t=D73Task()
 assert not [c for c in t.world.data.contact if c.dist < -.001]
 for _ in range(40):t.step([0,0,1,0])
 assert t.score()['score']==0
 assert abs(t.world.speed())<.001


def test_gearing_interlock_and_stationary_switch():
 w=TruckWorld(SceneSpec(start_y=0,start_yaw=0,lead_angle=0,rear_angle=0,yard=False))
 for _ in range(60):w.step([0,.5,0,1])
 assert w.speed()>.15
 w.step([0,0,1,-1]);assert w.gear==1
 for _ in range(30):w.step([0,0,1,-1])
 assert w.gear==-1


def test_footprint_not_centre_point():
 t=D73Task(SceneSpec(start_x=18.9,start_y=.6,start_yaw=0,lead_angle=0,rear_angle=0))
 assert -1.75<t.world.pose('rear')[1]<1.75
 assert not inside(footprint(t.world,'rear'),(-1.4,12,-1.75,1.75))
 assert not t.sample()['rear_in_bay']


def test_stopped_tractor_with_moving_trailer_not_settled():
 t=D73Task(SceneSpec(start_x=18.9,start_y=0,start_yaw=0,lead_angle=0,rear_angle=0))
 for _ in range(10):t.step([0,0,1,0])
 assert t.sample()['settled']
 t.world.data.joint('rear_articulation').qvel[0]=.1
 mujoco.mj_forward(t.world.model,t.world.data)
 assert not t.sample()['settled']


def test_online_transaction_reset_retry_timeout_and_finish():
 w=api.World(renderer=None);now=[0.]
 g=Gateway(w,'D7.3',mode='online',session_id='s',clock=lambda:now[0],stage_seconds=30)
 def req(op,**kw):return dict(op=op,session_id='s',request_id=uuid.uuid4().hex,**kw)
 assert not g.handle(req('reset'))['ok']
 q=w.data.qpos.copy()
 bad=req('execute',episode_id=g.episode_id,expected_tick=0,actions=[HOLD,{**HOLD,'gear':.5}])
 assert not g.handle(bad)['ok'];assert w.tick==0;assert np.array_equal(q,w.data.qpos)
 good=req('step',episode_id=g.episode_id,expected_tick=0,action=HOLD)
 assert g.handle(good)['ok'];assert g.handle(good)['ok'];assert w.tick==1
 now[0]=31
 assert g.handle(req('observe'))['ok'];assert g.finished
 assert not g.handle(req('step',episode_id=g.episode_id,expected_tick=1,action=HOLD))['ok']
 w.close()



def test_connected_trailers_do_not_bypass_body_collision():
 # Deliberate invalid overlap in a maintainer fixture must produce contacts,
 # even though the two bodies share a coupling joint.
 t=D73Task(SceneSpec(start_x=25,start_y=0,start_yaw=0,lead_angle=0,rear_angle=0,yard=False))
 w=t.world;w.model.body_pos[w.bids['rear'],0]=-5.
 mujoco.mj_forward(w.model,w.data)
 pairs=[{w.model.geom(c.geom1).name,w.model.geom(c.geom2).name} for c in w.data.contact if c.dist<0]
 assert {'lead_box','rear_box'} in pairs


@pytest.mark.parametrize('lead,rear',[(-1.05,-1.05),(-1.05,1.05),(1.05,-1.05),(1.05,1.05),(0,0)])
def test_coupling_platform_and_tires_clear_at_articulation_limits(lead,rear):
 t=D73Task(SceneSpec(start_x=25,start_y=0,start_yaw=0,lead_angle=lead,rear_angle=rear,yard=False))
 assert all(c.dist>=-1e-6 for c in t.world.data.contact)


def test_task_budget_matches_public_package_and_gateway(tmp_path,monkeypatch):
 from caesrbench.tasks.c3_common.wave1_profiles import build_gateway
 monkeypatch.setattr(api,'ACTIVE_STAGE_SECONDS',123,raising=False)
 monkeypatch.setattr(api,'BUDGET_STATUS','development-frozen',raising=False)
 build_public(tmp_path,api.PROFILE,write_initial=False)
 published=json.loads((tmp_path/'budget.json').read_text())
 assert published['active_stage_seconds']==123
 assert published['status']=='development-frozen'
 now=[0.];world=api.World(renderer=None)
 try:
  gateway=build_gateway(api.PROFILE,world,session_id='budget-check',clock=lambda:now[0])
  assert gateway.budget.horizon is None
  now[0]=123.01
  reply=gateway.handle({'op':'observe','request_id':'expired','session_id':'budget-check'})
  assert reply['terminal']['termination_reason']=='stage_timeout'
  assert gateway.result()['termination_reason']=='stage_timeout'
  assert gateway.result()['control_ticks']==0
 finally:world.close()


def test_open_apron_has_paint_but_no_perimeter_collision():
 from caesrbench.tasks.d7_3_bdouble.yard import PAINT,LANDMARKS
 w=TruckWorld();names={w.model.geom(i).name for i in range(w.model.ngeom)}
 assert not names.intersection({'apron_front','apron_side_0','apron_side_1'})
 assert {'dock_back','dock_pillar_0','dock_pillar_1'}<=names
 for name,_,_ in PAINT:
  g=w.model.geom(name)
  assert g.contype==0 and g.conaffinity==0
 assert len({m['id'] for m in LANDMARKS})==8
 assert api.public_spec()['yard']['landmarks']==LANDMARKS


def test_crossing_old_apron_does_not_end_or_clear_credit():
 t=D73Task(SceneSpec(start_x=18.9,start_y=0,start_yaw=0,lead_angle=0,rear_angle=0))
 t.step([0,0,1,0]);assert t.score()['completion_score']==50
 t.world.data.qpos[0]=100
 mujoco.mj_forward(t.world.model,t.world.data)
 t.step([0,0,1,0])
 assert not t.terminated and t.score()['completion_score']==50


def test_crossing_boundary_continues_through_gateway():
 w=api.World(renderer=None,spec=SceneSpec(start_x=45,start_y=0,start_yaw=0,lead_angle=0,rear_angle=0))
 g=Gateway(w,'D7.3',mode='online',session_id='boundary',stage_seconds=6000)
 for i in range(3):
  reply=g.handle(dict(op='step',session_id='boundary',request_id=str(i),episode_id=g.episode_id,expected_tick=w.tick,action=HOLD))
  assert reply['ok'] and not g.finished
 assert g.tick==3
 w.close()

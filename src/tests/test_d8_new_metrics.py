"""Metric boundary fixtures; not complete legal reference trajectories."""
from collections import deque
from unittest.mock import patch
import math
import numpy as np
import pytest
from caesrbench.tasks.d8_3_deadstick import evaluation as physics_v5, interface as interface_v4_qualified
from caesrbench.tasks.d8_4_beam_installation.evaluation import Judge
from caesrbench.tasks.d8_5_vestibule.task import Task, GOAL, envelope

@pytest.mark.parametrize('location,quality',[(True,True),(True,False),(False,True),(False,False)])
def test_first_touchdown_independent(location,quality):
    w=physics_v5.World(interface_v4_qualified.scene())
    s=w.state();s.update(t=1.,x=150. if location else 400.,y=0.,h=1.,vn=20.,ve=0.,vd=1. if quality else 3.,psi=0.,phi=0.,theta=0.,p=0.,q=0.,r=0.,wow=[False,True,True],wheel_loads_n=[0.,100.,100.],structure_force_n=[0.]*4)
    w.previous=dict(s)
    w.monitor(s,True,.5);w.was_contact=True
    assert w.position_credit==location and not w.quality_credit
    s['t']=1.099;w.monitor(s,True,.5);assert not w.quality_credit
    s['t']=1.1;w.monitor(s,True,.5)
    assert w.quality_credit==quality
    # A missed first event cannot be replenished by another contact.
    w.was_contact=False;s.update(t=1.2,x=150.,vd=0.);w.previous=dict(s);w.monitor(s,True,.5)
    assert w.position_credit==location and w.quality_credit==quality


def test_touchdown_structure_priority_and_overload_delay():
    w=physics_v5.World(interface_v4_qualified.scene());s=w.state()
    s.update(t=1.,x=150.,y=0.,h=1.,vn=20.,ve=0.,vd=1.,psi=0.,phi=0.,theta=0.,wow=[False,True,True],wheel_loads_n=[0.,100.,100.],structure_force_n=[2.,0.,0.,0.]);w.previous=dict(s)
    w.monitor(s,True,.5)
    assert not w.position_credit and not w.quality_credit and w.stop_reason=='structure_contact'
    w=physics_v5.World(interface_v4_qualified.scene());s['structure_force_n']=[0.]*4;w.previous=dict(s);w.monitor(s,True,.5);w.was_contact=True
    s['t']=1.05;w.monitor(s,True,3.01)
    s['t']=1.15;w.monitor(s,True,.5)
    assert w.position_credit and not w.quality_credit and w.stop_reason=='gear_overload'


def test_beam_full_two_second_window():
    j=Judge()
    with patch('caesrbench.tasks.d8_4_beam_installation.evaluation.predicates',return_value=([True]*4,{})):
        for _ in range(50):j.update(None)
        assert j.result(50)['completion_score']==0
        j.update(None);assert j.result(51)['score']==100
    with patch('caesrbench.tasks.d8_4_beam_installation.evaluation.predicates',return_value=([True,True,True,False],{})):
        j.update(None);assert j.result(102)['completion_score']==45


def test_tiago_window_independent_and_history_survives():
    t=Task();t.earned=dict(opened=True,door1=True,door2=True)
    t.samples=deque([dict(parked_closed=True,stowed=False,stopped=True)]*21,maxlen=21)
    assert t.score()['completion_score']==55 and not t.score()['success']
    t.terminated='safety_tilt';assert t.score()['completion_score']==40


def test_tiago_same_action_tilt_discards_new_event():
    t=Task();w=t.world;row=np.r_[w.base_target,w.target['left'],w.target['right'],.09,.09,w.torso_target,w.head_target].tolist()
    def fake(**kw):
        t.pending['opened']=True;t.pending['door1']=True;t.terminated='safety_tilt'
        w.data.time+=.05;w.tick+=1
    with patch.object(w,'step',side_effect=fake):t.step_row(row)
    assert not any(t.earned.values()) and t.score()['completion_score']==0


def test_tiago_envelope_requires_whole_chassis():
    lo,hi,ylo,yhi=envelope(GOAL[0]+.01,0,math.pi/4)
    assert lo<GOAL[0]

def test_beam_detachment_rejects_enclosed_pin():
    import json,mujoco
    from pathlib import Path
    from caesrbench.tasks.d8_4_beam_installation.interface import World
    from caesrbench.tasks.d8_4_beam_installation.evaluation import detached
    w=World(renderer=None)
    try:
        assert not detached(w.physics)  # initial pin mechanically inside the hook
    finally:w.close()


def test_rollout_stop_credit_independent_of_first_location():
    w=physics_v5.World(interface_v4_qualified.scene());s=w.state()
    s.update(t=1.,x=400.,y=0.,h=1.,vn=0.,ve=0.,vd=0.,psi=0.,phi=0.,theta=0.,p=0.,q=0.,r=0.,wow=[False,True,True],wheel_loads_n=[0.,100.,100.],structure_force_n=[0.]*4)
    w.previous=dict(s);w.monitor(s,True,.5);w.was_contact=True
    s['t']=2.999;w.monitor(s,True,.5);assert not w.stopped
    s['t']=3.;w.monitor(s,True,.5);r=w.result()
    assert r['completion_score']==40 and not r['success']
    s['p']=.03;w.monitor(s,True,.5);assert not w.stopped


def test_tiago_warning_classification():
    import mujoco
    t=Task();d=t.world.data
    d.warning.number[int(mujoco.mjtWarning.mjWARN_INERTIA)]=1
    t.monitor(t.world)  # numerical diagnostic alone does not imply reset
    d.warning.number[int(mujoco.mjtWarning.mjWARN_BADQACC)]=1
    with pytest.raises(RuntimeError,match='integration failure'):t.monitor(t.world)


def test_tiago_rotated_goal_margin_and_torso_units():
    # At goal centre the complete rectangle fits at every yaw, including 45°.
    for yaw in np.linspace(-math.pi,math.pi,361):
        lo,hi,ylo,yhi=envelope(3.2,0,yaw)
        assert lo>=GOAL[0] and hi<=GOAL[1] and ylo>=GOAL[2] and yhi<=GOAL[3]
    t=Task();w=t.world;t.earned['door2']=True
    with patch.object(w,'scoring_pose',return_value=(3.2,0,0)):
        dof=w.model.joint('torso_lift_joint').dofadr[0]
        w.data.qvel[:]=0
        w.data.qvel[dof]=.019999
        assert t.sample()['stopped']
        w.data.qvel[dof]=.02
        assert not t.sample()['stopped']

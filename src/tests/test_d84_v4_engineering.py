"""No reference solution or model runs: boundary fixtures and short protocol probes."""
from types import SimpleNamespace as NS
from unittest.mock import patch
import math
import numpy as np
import pytest
import mujoco
from caesrbench.tasks.d8_4_beam_installation import evaluation as ev, interface as api
from caesrbench.tasks.d8_4_beam_installation.physics import validate_substep, DT


def fixture(*, left='final_left_pad', right='final_right_pad', load=.5, other=0., normal=1., height=1.05):
    names=['beam_main',left,right,'hook_part']
    model=NS(body=lambda _:NS(id=0),body_mass=np.array([160.]),geom_bodyid=[0,1,1,2],geom=lambda i:NS(name=names[i]))
    contacts=[NS(geom=[i,0],frame=np.diag([1.,1.,normal])[[2,1,0]].flatten(),pos=np.array([0.,0.,height]),force=160*9.81*load) for i in (1,2)]
    if other:contacts.append(NS(geom=[3,0],frame=np.eye(3).flatten(),pos=np.zeros(3),force=other))
    beam=NS(xmat=np.eye(3).flatten(),xpos=np.array([0.,1.7,1.19]))
    hook=NS(xpos=np.array([0.,.95,2.1]))
    data=NS(contact=contacts,body=lambda n:beam if n=='beam' else hook,joint=lambda _:NS(qvel=np.zeros(6)))
    return NS(m=model,d=data),beam,hook


def pred(w):
    def force(m,d,i,out):out[0]=d.contact[i].force
    with patch.object(ev.mujoco,'mj_contactForce',side_effect=force),patch.object(ev,'detached',return_value=True):
        return ev.predicates(w)[0]


def test_support_faces_and_other_contact_boundaries():
    w,_,_=fixture();assert pred(w)==[True]*4
    w,_,_=fixture(left='final_left_leg',right='final_right_leg');assert pred(w)==[True]*4
    for kw in ({'normal':.99},{'height':1.07},{'left':'final_left_decoration'}):
        w,_,_=fixture(**kw);assert not all(pred(w))
    for value,expected in ((4.999,True),(5.,False),(5.001,False)):
        w,_,_=fixture(other=value);assert pred(w)[2]==expected
    for fraction,expected in ((.30,False),(.30001,True)):
        w,_,_=fixture(load=fraction);assert pred(w)[:2]==[expected]*2
    w,_,_=fixture(load=.475);assert pred(w)==[True,True,False,False]


def test_alignment_speed_clear_zone_and_current_credit():
    w,beam,hook=fixture();assert pred(w)==[True]*4
    hook.xpos[1]+=.00001;assert pred(w)==[True,True,True,False]
    for angle in (.1,math.pi):
        beam.xmat=np.array([[math.cos(angle),-math.sin(angle),0],[math.sin(angle),math.cos(angle),0],[0,0,1]]).flatten()
        assert pred(w)==[False]*4
    w,beam,_=fixture();w.d.joint=lambda _:NS(qvel=np.array([.02,0,0,0,0,0]));assert pred(w)==[False]*4
    w,beam,_=fixture();beam.xpos[2]+=.011;assert pred(w)==[False]*4


@pytest.mark.parametrize('n,score',[(1000,100),(2000,80),(4000,70)])
def test_efficiency_and_window(n,score):
    j=ev.Judge()
    with patch.object(ev,'predicates',return_value=([True]*4,{})):
        for _ in range(50):j.update(None)
        assert j.result(n)['score']==0
        j.update(None);assert j.result(n)['score']==score
    with patch.object(ev,'predicates',return_value=([True,True,True,False],{})):
        j.update(None);assert j.result(n+1)['score']==45
    with patch.object(ev,'predicates',return_value=([True]*4,{})):
        for _ in range(50):j.update(None)
        assert not j.result(n+51)['success']
        j.update(None);assert j.result(n+52)['success']


def test_detachment_real_geometry_without_reference():
    w=api.World(renderer=None)
    try:
        assert not ev.detached(w.physics)
        q=w.data.joint('beam_free').qpos
        q[0]+=10.;mujoco.mj_forward(w.model,w.data)
        assert ev.detached(w.physics)
    finally:w.close()


def test_same_physics_short_actions():
    from caesrbench.tasks.d8_4_beam_installation.interface import World as Old
    a=api.World(renderer=None);b=Old(renderer=None)
    try:
        rows=[list(vars(a.physics.command).values())]*12
        for row in rows:
            a.step(row);b.step(row)
            np.testing.assert_array_equal(a.data.qpos,b.data.qpos)
            np.testing.assert_array_equal(a.data.qvel,b.data.qvel)
    finally:a.close();b.close()


@pytest.mark.parametrize('fault',['qpos','qvel','qacc','time','warning'])
def test_substep_fault_rollback_and_dedup(fault):
    from caesrbench.tasks.c3_common.wave1_profiles import build_gateway
    w=api.World(renderer=None);g=build_gateway(api.PROFILE,w,session_id='fault-'+fault)
    row=list(vars(w.physics.command).values());a=api.SPEC.action_dict(row);original=mujoco.mj_step
    before=w.snapshot();calls=[0]
    def bad(m,d):
        original(m,d);calls[0]+=1
        if fault=='time':d.time=0.
        elif fault=='warning':d.warning.number[int(mujoco.mjtWarning.mjWARN_BADQACC)]+=1
        else:getattr(d,fault)[0]=np.nan
    request=dict(session_id=g.session_id,episode_id=g.episode_id,request_id='bad',expected_tick=0,op='step',action=a,include_images=False)
    try:
        with patch.object(mujoco,'mj_step',side_effect=bad):out=g.handle(request)
        assert not out['ok'] and out['executed_actions']==0 and g.tick==0 and calls[0]==1
        np.testing.assert_array_equal(w.snapshot()['physics']['state'],before['physics']['state'])
        assert not g.handle(request)['ok'] and g.tick==0
    finally:g.checkpoints.close();g._seen.close();w.close()


def test_diagnostic_warning_not_automatically_failure():
    w=api.World(renderer=None)
    try:
        before=w.data.warning.number.copy();w.data.time=DT
        w.data.warning.number[int(mujoco.mjtWarning.mjWARN_INERTIA)]+=1
        validate_substep(w.physics,0.,before)
    finally:w.close()


def test_window_rewind_restores_controller_and_dynamic_fields():
    from caesrbench.tasks.c3_common.wave1_profiles import build_gateway
    w=api.World(renderer=None);g=build_gateway(api.PROFILE,w,session_id='window')
    counter=[0]
    def call(op,**kw):
        counter[0]+=1
        return g.handle(dict(session_id=g.session_id,episode_id=g.episode_id,request_id=str(counter[0]),expected_tick=g.tick,op=op,include_images=False,**kw))
    a=api.SPEC.action_dict(list(vars(w.physics.command).values()))
    try:
        with patch.object(ev,'predicates',return_value=([True]*4,{})):
            
            for _ in range(5):assert call('execute',actions=[a]*10)['ok']
            assert not g.result()['success']
            before=w.snapshot();assert call('step',action=a)['ok'];assert g.result()['success']
            after=w.snapshot();assert call('rewind',n=1)['ok'];assert not g.result()['success']
            np.testing.assert_array_equal(w.model.actuator_biasprm,before['physics']['model']['actuator_biasprm'])
            assert call('step',action=a)['ok'];assert g.result()['success']
            np.testing.assert_array_equal(w.snapshot()['physics']['state'],after['physics']['state'])
    finally:g.checkpoints.close();g._seen.close();w.close()


def test_fixed_scene_rejects_case_reset():
    from caesrbench.tasks.c3_common.wave1_profiles import build_gateway
    w=api.World(renderer=None);g=build_gateway(api.PROFILE,w,session_id='case')
    try:
        r=g.handle(dict(session_id=g.session_id,request_id='case',episode_id=g.episode_id,expected_tick=0,op='reset',case='invented',include_images=False))
        assert not r['ok'] and r['error']['code']=='invalid_case' and g.tick==0
    finally:g.checkpoints.close();g._seen.close();w.close()


@pytest.mark.parametrize('enabled',[False,True])
def test_failure_explanations_are_categorical_and_permission_filtered(enabled):
    from caesrbench.tasks.c3_common.d8_feedback import visible,FeedbackConfig
    w=api.World(renderer=None)
    try:
        w.judge.update(w.physics);raw=w.public_result()
        raw['reasons']['clear_hook']+=['measured_distance=1.25']
        out=visible({'terminal':raw},FeedbackConfig(task_failure_details=enabled))['terminal']
        assert ('reasons' in out)==enabled
        if enabled:
            assert 'mechanical_detachment' in out['reasons']['clear_hook']
            assert 'measured_distance=1.25' not in str(out)
            assert 'completion_score' not in out and 'score' not in out
    finally:w.close()


def test_rewind_during_hoist_and_gate_motion():
    from caesrbench.tasks.c3_common.wave1_profiles import build_gateway
    w=api.World(renderer=None);g=build_gateway(api.PROFILE,w,session_id='moving')
    seq=[0]
    def call(op,**kw):
        seq[0]+=1
        return g.handle(dict(session_id=g.session_id,request_id=str(seq[0]),episode_id=g.episode_id,expected_tick=g.tick,op=op,include_images=False,**kw))
    row=list(vars(w.physics.command).values());row[2]+=.04;row[3]+=.05;row[4]=.08
    a=api.SPEC.action_dict(row)
    try:
        assert call('execute',actions=[a]*10)['ok'];before=w.snapshot()
        assert call('execute',actions=[a]*10)['ok'];after=w.snapshot()
        assert call('rewind',n=10)['ok']
        np.testing.assert_array_equal(w.model.actuator_biasprm,before['physics']['model']['actuator_biasprm'])
        assert w.physics.length==before['controller']['length']
        assert call('execute',actions=[a]*10)['ok']
        np.testing.assert_array_equal(w.snapshot()['physics']['state'],after['physics']['state'])
        np.testing.assert_array_equal(w.physics.targets,after['controller']['targets'])
        np.testing.assert_array_equal(w.physics.tensions,after['controller']['tensions'])
        assert vars(w.physics.command)==vars(after['controller']['command'])
    finally:g.checkpoints.close();g._seen.close();w.close()

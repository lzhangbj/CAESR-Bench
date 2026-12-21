"""New D8 contracts: physics-backed lifecycle and adversarial visibility tests."""
import importlib
import itertools
import json
from unittest.mock import patch
import numpy as np
import pytest
from caesrbench.tasks.c3_common.d8_feedback import FeedbackConfig,visible
from caesrbench.tasks.c3_common import wave1_profiles

PROFILES=['d81-cable-assembly-offline-dev-v7','d82-heavy-lift-offline-dev-v5',
 'd83-deadstick-offline-dev-v5','d84-beam-installation-offline-dev-v4','d85-tiago-vestibule-offline-dev-v4']

def request(g,op,rid,**kw):
    return dict(session_id=g.session_id,request_id=rid,op=op,episode_id=g.episode_id,expected_tick=g.tick,include_images=False,**kw)

@pytest.fixture(scope='module',params=PROFILES)
def candidate(request):
    mod=wave1_profiles.task_module(request.param);w=mod.World(renderer=None)
    yield mod,w
    w.close()

def action(mod,w):
    if mod.TASK_ID=='D8.1':return mod.SPEC.action_dict(np.clip(w.task.world.d.qpos[w.task.world.qadr],*w.model.actuator_ctrlrange.T).tolist())
    if mod.TASK_ID=='D8.2':return mod.SPEC.action_dict([.79,0,0,0,0,*w.task.world.home[12:].tolist()])
    if mod.TASK_ID=='D8.3':return mod.SPEC.action_dict(w.physics.actuator.tolist())
    if mod.TASK_ID=='D8.4':return mod.SPEC.action_dict(list(vars(w.physics.command).values()))
    return mod.SPEC.action_dict(w.instruments()['servo_targets'])

def fingerprint(w):
    if hasattr(w,'data'):return w.data.qpos.copy()
    s=w.physics.state();return np.array([s[k] for k in ('t','x','y','h','vn','ve','vd','phi','theta','psi')])

def test_lifecycle(candidate):
    mod,w=candidate;w.reset();g=wave1_profiles.build_gateway(mod.PROFILE,w,session_id='t')
    a=action(mod,w)
    bad=g.handle(request(g,'execute','bad',actions=[a,{}]))
    assert not bad['ok'] and g.tick==0 and bad['error']['batch_index']==1
    req=request(g,'execute','a',actions=[a]*2);out=g.handle(req)
    assert out['ok'],out
    assert out['executed_actions']==2 and 'observations' not in out
    assert 'score' not in out['observation']['feedback'] and 'completion_score' not in out['observation']['feedback']
    state=fingerprint(w);score=g.result()['score']
    assert g.handle(req)['executed_actions']==2 and g.tick==2
    assert g.handle(request(g,'step','b',action=a))['ok']
    assert g.handle(request(g,'rewind','r',n=1))['ok']
    np.testing.assert_array_equal(fingerprint(w),state)
    assert g.result()['score']==score and g.tick==2
    assert g.handle(request(g,'end_episode','end'))['terminal']['execution_stopped']
    assert not g.handle(request(g,'step','stopped',action=a))['ok']
    assert g.handle(request(g,'export_actions','export'))['actions']['rows']==2
    assert g.handle(request(g,'observe','obs'))['ok']
    assert g.handle(request(g,'rewind','recover',n=1))['ok']
    assert g.handle(request(g,'step','continue',action=a))['ok']
    np.testing.assert_array_equal(fingerprint(w),state)
    g.feedback_config=FeedbackConfig(allow_rewind=False)
    assert not g.handle(request(g,'rewind','disabled',n=1))['ok']
    assert g.handle(request(g,'reset','reset'))['ok']
    assert g.tick==0

@pytest.mark.parametrize('flags',list(itertools.product((False,True),repeat=4)))
def test_visibility(flags):
    config=FeedbackConfig(*flags)
    raw=dict(ok=True,secret={'score':99},terminal=dict(score=99,efficiency_score=39,success=True,completion_score=60,
        subgoals={'a':dict(credit=1,weight=1,points=60,achieved_time_s=.003,private={'force':9})},
        violations=[dict(reason='fallen',actual_height=.32,first_time_s=.023)],termination_reason='fallen',
        reasons={'guide_A':['insufficient_cable_inside_slot','private_depth=.004'], 'private_xyz':[1,2,3]}),
        error=dict(code='infrastructure_invalid',message='penetration .009 m; private xyz [1,2,3]',nested={'score':99}))
    raw['previous_terminal']=raw['terminal'];raw['observation']=dict(feedback=raw['terminal'],force_sensor=[9.])
    out=visible(raw,config,instruments=['force_sensor']);text=json.dumps(out)
    assert all(x not in text for x in ('actual_height','first_time_s','achieved_time_s','efficiency_score','penetration','private','"score"','secret'))
    assert 'completion_score' not in text and 'weight' not in text and 'points' not in text
    assert ('subgoals' in text)==flags[1]
    assert ('"success"' in text)==flags[0]
    assert ('fallen' in text)==flags[2]
    assert ('insufficient_cable_inside_slot' in text)==flags[2]
    assert out['observation']['force_sensor']==[9.]

def test_fault_rollback_and_dedup(candidate):
    mod,w=candidate;w.reset();g=wave1_profiles.build_gateway(mod.PROFILE,w,session_id='fault')
    a=action(mod,w);before=fingerprint(w)
    original=w.step
    def broken(row):
        original(row)
        raise RuntimeError('private_force=123.45 at time .001')
    req=request(g,'step','fault',action=a)
    with patch.object(w,'step',side_effect=broken):out=g.handle(req)
    assert not out['ok'] and out['executed_actions']==0 and g.tick==0
    assert 'private_force' not in json.dumps(out)
    np.testing.assert_array_equal(fingerprint(w),before)
    assert g.handle(req)['executed_actions']==0 and g.tick==0
    assert not g.handle(request(g,'step','needs-recovery',action=a))['ok']
    assert g.handle(request(g,'rewind','recover-fault',n=0))['ok']
    assert g.handle(request(g,'step','after-fault',action=a))['ok']


def test_completed_action_survives_render_error(candidate):
    mod,w=candidate;w.reset();g=wave1_profiles.build_gateway(mod.PROFILE,w,session_id='render')
    a=action(mod,w);req=request(g,'step','render',action=a)
    with patch.object(g,'_sample_cameras',side_effect=RuntimeError('secret pose 2.53')):
        out=g.handle(req)
    assert not out['ok'] and out['executed_actions']==1 and g.tick==1
    after=fingerprint(w)
    assert g.handle(req)['executed_actions']==1
    np.testing.assert_array_equal(fingerprint(w),after)
    assert g.handle(request(g,'rewind','render-recover',n=0))['ok']
    assert g.handle(request(g,'export_actions','render-export'))['actions']['rows']==1


def test_internal_score_invariant_and_independent_replay(candidate):
    mod,w=candidate;w.reset();g=wave1_profiles.build_gateway(mod.PROFILE,w,session_id='replay')
    a=action(mod,w);assert g.handle(request(g,'execute','replay-a',actions=[a]*3))['ok']
    state=fingerprint(w);score=g.result()['score']
    g.feedback_config=FeedbackConfig(False,True,True,False)
    assert g.handle(request(g,'observe','alternate'))['observation']['feedback']['subgoals']=={name:{'credit':v['credit']} for name,v in g.result()['subgoals'].items()}
    np.testing.assert_array_equal(fingerprint(w),state)
    w.reset()
    for row in g.actions:w.step(row)
    np.testing.assert_array_equal(fingerprint(w),state)
    assert w.public_result()['score']==score

def test_submission_freeze_integrity_and_limits(candidate,tmp_path):
    mod,w=candidate;w.reset();service=wave1_profiles.submission_module(mod.PROFILE)
    row=mod.SPEC.validate_action(action(mod,w));source=tmp_path/'submission';source.mkdir()
    (source/'submission.json').write_text(json.dumps(dict(schema_version='c3-plan-v2',profile=mod.PROFILE,actions='actions.json')))
    plan=dict(control_dt_s=mod.SPEC.control_dt_s,columns=mod.SPEC.action_columns,actions=[row])
    (source/'actions.json').write_text(json.dumps(plan))
    assert service.validate(source)==[row]
    dest=tmp_path/'frozen';manifest=service.freeze(source,dest)
    assert manifest['rows']==1
    (dest/'actions.json').write_text(json.dumps(plan)+' ')
    with pytest.raises(ValueError):service.replay_directory(dest)
    plan['actions']=[row[:-1]];(source/'actions.json').write_text(json.dumps(plan))
    with pytest.raises(ValueError):service.validate(source)
    # Rejection does not poison subsequent corrected submission.
    plan['actions']=[row];(source/'actions.json').write_text(json.dumps(plan));assert service.validate(source)==[row]
    (source/'actions.json').unlink();(source/'actions.json').symlink_to(dest/'actions.json')
    with pytest.raises(ValueError):service.validate(source)


def test_deadline_and_final_recovery_forbidden(candidate):
    mod,w=candidate;w.reset();now=[0.]
    g=wave1_profiles.build_gateway(mod.PROFILE,w,session_id='time',clock=lambda:now[0],stage_seconds=5)
    a=action(mod,w);g.handle(request(g,'step','time-a',action=a));now[0]=3.
    assert g.handle(request(g,'rewind','time-r',n=1))['ok']
    assert g.get_time()['elapsed_seconds']==3.
    now[0]=5.
    assert not g.handle(request(g,'step','expired',action=a))['ok'] and g.tick==0
    w.reset();final=wave1_profiles.build_gateway(mod.PROFILE,w,session_id='final',stage='evaluation')
    for op in ('reset','rewind'):assert not final.handle(request(final,op,'final-'+op,n=0))['ok']

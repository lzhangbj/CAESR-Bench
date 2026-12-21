"""D7.3 batching must preserve sampled poses without rendering discarded RGB."""
import hashlib
import uuid
import numpy as np
import pytest
from caesrbench.tasks.d7_3_bdouble.interface import World
from caesrbench.tasks.c3_common.wave1_profiles import build_gateway

class PoseRenderer:
    def __init__(self): self.calls=[]
    def sync(self,data):
        self.pose=b''.join(getattr(data,k).tobytes() for k in ('xpos','xquat','cam_xpos','cam_xmat'))
    def render(self,names):
        self.calls.append(tuple(names))
        pixel=np.frombuffer(hashlib.sha256(self.pose).digest()[:3],dtype=np.uint8)
        return {n:(np.broadcast_to(pixel,(672,896,3)).copy(),None) for n in names}
    def close(self): pass

def setup(deferred=True, cls=World):
    w=cls(renderer='blender');w.defer_blender_frames=deferred;w._renderer=PoseRenderer()
    return w,build_gateway(w.spec.profile,w,session_id='test')

def call(g,op,**kw):
    r=g.handle(dict(session_id='test',request_id=uuid.uuid4().hex,op=op,
                    episode_id=g.episode_id,expected_tick=g.tick,**kw))
    assert r['ok'],r
    return r

def equal_observation(a,b):
    for key in ('tick','time_s','road_speed_m_s','steering_wheel_angle_rad','gear','feedback'):
        assert a[key]==b[key]
    for n in a['cameras']:
        assert a['cameras'][n].keys()==b['cameras'][n].keys()
        for key in a['cameras'][n]:np.testing.assert_equal(a['cameras'][n][key],b['cameras'][n][key])

@pytest.mark.parametrize('end',[19,20])
def test_batch_sensor_pose_and_repeated_observe(end):
    assert World.defer_blender_frames
    eager,g=setup(False);lazy,h=setup()
    try:
        equal_observation(call(g,'observe')['observation'],call(h,'observe')['observation'])
        for w in (eager,lazy):w._renderer.calls.clear()
        actions=[lazy.spec.action_dict([.3,.4,0,-1])]*end
        a=call(g,'execute',actions=actions);b=call(h,'execute',actions=actions)
        equal_observation(a['observation'],b['observation'])
        assert len(eager._renderer.calls)==end//2
        assert len(lazy._renderer.calls)==1
        assert all(f['tick']==end-end%2 for f in b['observation']['cameras'].values())
        equal_observation(call(g,'observe')['observation'],call(h,'observe')['observation'])
        assert len(lazy._renderer.calls)==1
        # A subsequent single action must refresh or retain exactly the proper sample.
        equal_observation(call(g,'step',action=actions[0])['observation'],call(h,'step',action=actions[0])['observation'])
        np.testing.assert_array_equal(eager.data.qpos,lazy.data.qpos)
        np.testing.assert_array_equal(eager.data.qvel,lazy.data.qvel)
    finally:eager.close();lazy.close()

@pytest.mark.parametrize('stop',[5,6])
def test_terminal_mid_batch_returns_latest_sensor_sample(stop):
    eager,g=setup(False);lazy,h=setup(True)
    clocks=[]
    for w,gateway in ((eager,g),(lazy,h)):
        now=[0.];clocks.append(now);gateway.budget.clock=lambda now=now:now[0];gateway.budget.start=0
        original=w.step
        def step(row, w=w, now=now, original=original):
            original(row)
            if w.tick==stop:now[0]=gateway.budget.stage_seconds+1
        w.step=step
    try:
        for gateway in (g,h):call(gateway,'observe')
        actions=[lazy.spec.action_dict([0,.4,0,-1])]*20
        a=call(g,'execute',actions=actions);b=call(h,'execute',actions=actions)
        assert b['executed_actions']==stop and b['requested_actions']==20
        equal_observation(a['observation'],b['observation'])
        assert b['terminal']['termination_reason']==a['terminal']['termination_reason']=='stage_timeout'
        assert all(f['tick']==stop-stop%2 for f in b['observation']['cameras'].values())
    finally:eager.close();lazy.close()

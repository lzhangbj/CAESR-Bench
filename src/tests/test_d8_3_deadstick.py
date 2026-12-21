"""Model-free unit checks of the shared aircraft dynamics; current task scoring is tested separately."""
import numpy as np
import pytest
pytest.importorskip('jsbsim')
from caesrbench.tasks.d8_3_deadstick.flight_dynamics import World, Scene, TRIM, CONTROL_DT



def test_initial_state_and_wind():
    w=World();s=w.initial
    assert s['h']==pytest.approx(120,abs=1e-6)
    assert s['v']==pytest.approx(34,abs=1e-8)
    assert w.f['atmosphere/wind-east-fps']*.3048==pytest.approx(4)
    assert s['alpha']==pytest.approx(np.deg2rad(5.34357586))
    assert not any(s['wow'])
    assert w.result()['score']==0

@pytest.mark.parametrize('bad',[[0]*5,[0]*7,[float('nan')]*6,[0,0,0,-.1,0,0],[1.01,0,0,0,0,0]])
def test_invalid_action_is_atomic(bad):
    w=World();before=w.state()
    with pytest.raises(ValueError):w.step(bad)
    assert w.state()==before and w.tick==0

def test_actuator_bounds_and_clock():
    w=World();s=w.step([1,1,1,1,1,1])
    assert s['t']==pytest.approx(CONTROL_DT)
    assert np.max(np.asarray(s['actuator'][:3])-TRIM[:3])<=.10000000001
    assert s['flap_deg']<1

def test_fresh_world_reset():
    a=World();initial=a.state();a.step([.2,-.2,.1,0,0,0])
    b=World();assert b.state()==initial
    assert b.first_contact is None and b.invalid==[]




def test_observation_does_not_advance_or_leak():
    w=World();before=w.state();o=w.observe()
    assert w.state()==before
    assert not {'alpha','beta','first_contact','invalid','score','touchdown_error'} & o.keys()
    assert o['gnss']['north_m']==pytest.approx(-900)
    assert len(o['wheel_loads_n'])==3

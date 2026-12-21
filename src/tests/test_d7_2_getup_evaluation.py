from dataclasses import replace
import pytest
from caesrbench.tasks.d7_2_getup.evaluation import StandingSample, StandingWindow

GOOD=StandingSample(.63,1.,1.,(150.,150.),.05,0.,0.,0.,0.)


def test_complete_window_and_lost_success():
    w=StandingWindow(mass=30.,reference_height=.63,physics_dt=.01)
    for _ in range(199):w.add(GOOD)
    assert not w.terminal()['success']
    w.add(GOOD);assert w.terminal()['success']
    w.add(replace(GOOD,height=.1));assert w.terminal()['persistent_fraction']==0


@pytest.mark.parametrize('change', [dict(foot_loads=(0.,0.)),dict(foot_loads=(300.,0.)),dict(nonsole_clearance=.004),dict(nonsole_force=1.),dict(linear_speed=.051),dict(angular_speed=.101),dict(joint_speed=.201),dict(height=.5),dict(pelvis_up=.9)])
def test_negative_controls(change):
    w=StandingWindow(mass=30.,reference_height=.63,physics_dt=.01,window_s=.02)
    w.add(GOOD);w.add(replace(GOOD,**change))
    assert not w.terminal()['success']


def test_thresholds_and_read_only():
    w=StandingWindow(mass=30.,reference_height=.63,physics_dt=.01,window_s=.01)
    w.add(replace(GOOD,height=.85*.63,nonsole_clearance=.005,linear_speed=.05,angular_speed=.1,joint_speed=.2))
    assert w.terminal()['success']
    assert w.terminal()==w.terminal()

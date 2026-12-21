"""Model-free tests for actuator legality, without policy/model assets."""
import mujoco as mj
import numpy as np
import pytest
from caesrbench.tasks.d7_2_getup.actuation import JointServo,MotorParameters,ActuationWorld


def fixture():
    m=mj.MjModel.from_xml_string('''<mujoco><option timestep=".002" gravity="0 0 0"/><worldbody>
      <body pos="0 0 1"><freejoint/><geom type="sphere" size=".1" mass="2"/>
       <body pos=".2 0 0"><joint name="hinge" type="hinge" axis="0 1 0" range="-60 60"/>
        <geom type="capsule" fromto="0 0 0 .2 0 0" size=".02" mass="1"/>
       </body></body></worldbody></mujoco>''')
    d=mj.MjData(m);mj.mj_forward(m,d)
    p=MotorParameters(*(np.array([x]) for x in (100.,2.,3.,9.,5.,1.)))
    servo=JointServo(m,['hinge'],p);servo.initialize([0.])
    return ActuationWorld(m,d,servo)


@pytest.mark.parametrize('bad',[[float('nan')],[2.],[],[[0.]]])
def test_invalid_action_does_not_mutate(bad):
    w=fixture();before=(w.data.qpos.copy(),w.data.qvel.copy(),w.servo.target.copy(),w.data.time,w.ticks)
    with pytest.raises(ValueError):w.step(bad)
    after=(w.data.qpos,w.data.qvel,w.servo.target,w.data.time,w.ticks)
    for a,b in zip(before,after):np.testing.assert_array_equal(a,b)


def test_slew_and_force_bounds_without_base_support():
    w=fixture();previous=w.servo.target.copy()
    for _ in range(100):
        w.step([1.])
        assert np.all(np.abs(w.servo.target-previous)<=w.servo.parameters.slew*w.control_dt+1e-12)
        assert np.all(np.abs(w.servo.last_torque)<=w.servo.parameters.effort+1e-12)
        assert not np.any(w.data.qfrc_applied[:6])
        assert not np.any(w.data.xfrc_applied)
        previous=w.servo.target.copy()
    assert w.model.neq==0
    assert w.data.qpos[7]>.1  # Motion actually occurs through the servo.


def test_overspeed_motor_brakes_and_stays_finite_effort():
    w=fixture();w.data.qvel[w.servo.vadr]=20.
    w.servo.apply(w.data,np.array([1.]),w.model.opt.timestep)
    assert w.servo.last_torque[0]<0
    assert abs(w.servo.last_torque[0])<=3.
    assert w.servo.saturated[0]


def test_replay_is_identical():
    a,b=fixture(),fixture()
    for v in np.linspace(-.7,.7,35):
        a.step([v]);b.step([v])
        np.testing.assert_array_equal(a.data.qpos,b.data.qpos)
        np.testing.assert_array_equal(a.data.qvel,b.data.qvel)


def test_nonintegral_control_period_rejected():
    w=fixture()
    with pytest.raises(ValueError):ActuationWorld(w.model,w.data,w.servo,.003)

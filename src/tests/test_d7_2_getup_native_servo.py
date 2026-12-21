import mujoco as mj
import numpy as np
from caesrbench.tasks.d7_2_getup.g1_candidate import NativeServo
from caesrbench.tasks.d7_2_getup.actuation import ActuationWorld


def test_native_force_limits_and_independent_slew():
    model=mj.MjModel.from_xml_string('''<mujoco><compiler angle="radian"/><option timestep=".001" gravity="0 0 0"/><worldbody><body><freejoint/><geom type="sphere" size=".1" mass="1"/><body pos="0 0 .2"><joint name="body_joint" range="-1 1" actuatorfrcrange="-1 1"/><geom type="sphere" size=".05" mass=".2"/><body pos="0 0 .2"><joint name="hand_joint" range="-1 1" actuatorfrcrange="-.1 .1"/><geom type="sphere" size=".04" mass=".1"/></body></body></body></worldbody><actuator><position joint="body_joint" kp="500" kv="1"/><position joint="hand_joint" kp="500" kv="1"/></actuator></mujoco>''')
    data=mj.MjData(model);servo=NativeServo(model);servo.initialize([0.,0.])
    world=ActuationWorld(model,data,servo)
    target=np.array([.8,.2])
    rows=world.step(target,sample=lambda:servo.last_torque.copy())
    assert np.all(np.abs(rows)<=servo.parameters.effort+1e-9)
    assert np.any(servo.saturated)
    np.testing.assert_array_equal(data.qfrc_applied,np.zeros(model.nv))
    np.testing.assert_array_equal(data.xfrc_applied,np.zeros_like(data.xfrc_applied))
    np.testing.assert_allclose(servo.target,[.03,.04])

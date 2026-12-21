import mujoco as mj
import numpy as np
import pytest

from caesrbench.tasks.d7_2_getup.actuation import JointServo, MotorParameters
from caesrbench.tasks.d7_2_getup.observations import ContactPatch, Proprioception


def fixture():
    m = mj.MjModel.from_xml_string('''<mujoco><worldbody><geom type="plane" size="1 1 .1"/><body name="base" pos="0 0 .1"><freejoint/><geom type="box" size=".1 .1 .1" mass="1"/><site name="imu"/><body name="arm" pos="0 0 .2"><joint name="j" range="-90 90"/><geom type="sphere" size=".01" mass=".01"/></body></body></worldbody><sensor><gyro name="imu_ang_vel" site="imu"/><accelerometer name="imu_lin_acc" site="imu"/></sensor></mujoco>''')
    d = mj.MjData(m)
    params = MotorParameters(*(np.ones(1) for _ in range(6)))
    servo = JointServo(m, ['j'], params); servo.initialize([0.])
    for _ in range(1000): mj.mj_step(m, d)
    mj.mj_forward(m, d)
    return m, d, servo


def test_raw_sensors_read_only_and_allowlist():
    m, d, servo = fixture(); reader = Proprioception(m, servo)
    before = np.r_[d.qpos, d.qvel, d.time].copy()
    obs = reader.read(d, 10)
    np.testing.assert_array_equal(before, np.r_[d.qpos, d.qvel, d.time])
    assert set(obs) == {'tick', 'simulation_time_s', 'joints', 'imu', 'tactile'}
    np.testing.assert_allclose(obs['imu']['specific_force_m_s2'], [0, 0, 9.81], atol=.01)
    np.testing.assert_allclose(obs['imu']['angular_velocity_rad_s'], 0., atol=1e-5)


def test_local_patch_force_and_spatial_restriction():
    m, d, servo = fixture()
    reader = Proprioception(m, servo, [ContactPatch('sole', 'base', (-.2,-.2,-.12), (.2,.2,-.08)), ContactPatch('top', 'base', (-.2,-.2,.08), (.2,.2,.12))])
    tactile = reader.read(d, 0)['tactile']
    assert tactile['sole']['contact']
    np.testing.assert_allclose(tactile['sole']['force_N'], [0, 0, 1.01*9.81], atol=.02)
    assert not tactile['top']['contact']
    assert tactile['top']['force_N'] == [0., 0., 0.]


def test_reject_invalid_patch():
    m, d, servo = fixture()
    with pytest.raises(ValueError):
        Proprioception(m, servo, [ContactPatch('bad', 'base', (0,0,0), (0,1,1))])

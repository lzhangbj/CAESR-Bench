"""Model-free engineering checks, deliberately not docking solutions."""
from types import SimpleNamespace
from unittest.mock import patch
import math
import mujoco
import numpy as np
import pytest
from caesrbench.tasks.d9_3_docking.scene import Case, MASS, INERTIA, THRUST, WRENCH
from caesrbench.tasks.d9_3_docking.task import DockingTask, contract, MIN_USABLE_FUEL_KG, FUEL_TOLERANCE_KG
from caesrbench.tasks.d9_3_docking.interface import World, public_spec, public_camera_calibration, public_robot_model
from caesrbench.tasks.d9_3_docking.family import development_cases, held_out_cases

@pytest.mark.parametrize('case', development_cases()+held_out_cases(), ids=lambda c:c.name)
def test_physical_initialization_and_instruments(case):
    w=World(case=case,renderer=None)
    try:
        m,d=w.model,w.data
        for bid in range(1,m.nbody):
            if m.body_mass[bid] == 0: continue  # massless fixed mount frames
            inertia=m.body_inertia[bid]
            assert np.all(inertia>0)
            assert 2*max(inertia)<=sum(inertia)+1e-10
        assert m.opt.timestep == .002
        np.testing.assert_array_equal(m.opt.gravity,[0,0,0])
        assert m.body('vehicle').mass[0]==MASS
        np.testing.assert_array_equal(m.body('vehicle').inertia,INERTIA)
        assert not w.task.structural_contact()
        calibration=public_camera_calibration()['cameras']
        for name,c in calibration.items():
            cam=m.camera(name)
            np.testing.assert_allclose(cam.pos,c['position_body_m'])
            assert cam.fovy[0]==60
            R=d.xmat[w.task.world.vehicle].reshape(3,3)
            np.testing.assert_allclose(-d.cam_xmat[cam.id].reshape(3,3)[:,2],R@[-1,0,0],atol=1e-12)
        for _ in range(20):w.task.step([0.]*12,False)
        assert not d.warning.number.any()
        assert not w.terminated
        sensors=w.instruments()
        assert len(sensors['ranges_m'])==9
        assert all(x == -1 or (0<=x<=20 and abs(x*1000-round(x*1000))<1e-8) for x in sensors['ranges_m'])
        np.testing.assert_allclose(sensors['angular_rate_rad_s'],0,atol=1e-12)
        np.testing.assert_allclose(sensors['specific_force_m_s2'],0,atol=1e-12)
        assert np.linalg.norm(sensors['attitude_wxyz'])==pytest.approx(1)
    finally:w.close()

@pytest.mark.parametrize('axis',range(3))
@pytest.mark.parametrize('sign',[-1,1])
@pytest.mark.parametrize('duration',[.01,.1])
def test_analytic_translation_and_fuel(axis,sign,duration):
    t=DockingTask(Case(yaw=0,rotation=0));w=t.world
    jets=[4*axis+(0 if sign==-1 else 1),4*axis+(2 if sign==-1 else 3)]
    u=np.zeros(12);u[jets]=duration
    t.step(u,False)
    expected=np.zeros(3);expected[axis]=sign*2*THRUST*duration/MASS
    np.testing.assert_allclose(w.d.qvel[w.vv:w.vv+3],expected,atol=1e-12)
    np.testing.assert_allclose(w.d.qvel[w.vv+3:w.vv+6],0,atol=1e-12)
    assert w.fuel==pytest.approx(1.5-2*THRUST*duration/(220*9.80665),abs=1e-13)
    np.testing.assert_allclose(w.last_pulses,u,atol=1e-12)
    assert w.d.time==pytest.approx(.1)

@pytest.mark.parametrize('axis',range(3))
def test_analytic_pure_torque(axis):
    t=DockingTask(Case(yaw=0,rotation=0));w=t.world
    u=np.zeros(12);u[4*axis]=u[4*axis+3]=.01
    torque=WRENCH@ (u/.01)
    t.step(u,False)
    np.testing.assert_allclose(w.d.qvel[w.vv:w.vv+3],0,atol=1e-12)
    np.testing.assert_allclose(w.d.qvel[w.vv+3:w.vv+6],torque[3:]*.01/INERTIA,atol=1e-10)
    assert np.linalg.matrix_rank(WRENCH)==6

@pytest.mark.parametrize('bad',[-.002,.002,.009,.011,.102,float('nan'),float('inf')])
def test_bad_action_atomic(bad):
    t=DockingTask();before=t.snapshot();u=[0.]*12;u[0]=bad
    with pytest.raises(ValueError):t.step(u,False)
    np.testing.assert_array_equal(t.snapshot()['world']['state'],before['world']['state'])
    assert t.ticks==0 and t.world.fuel==1.5

@pytest.mark.parametrize('offset,failed',[(-2e-12,True),(0,False),(2e-12,False)])
def test_exhaustion_tolerance(offset,failed):
    t=DockingTask();t.world.fuel=MIN_USABLE_FUEL_KG-FUEL_TOLERANCE_KG+offset
    t.step([0.]*12,False)
    assert bool(t.failure)==failed
    assert t.ticks==1

@pytest.mark.parametrize('vehicle,station,dist,failed',[
    ('flange_0','seat_A_0',0,False),('collar_0','tunnel_B_0',-.001,False),
    ('vehicle_neck','guide_A_0',-.001,False),('flange_0','jaw_B_0',-.001,False),
    ('vehicle_bus','seat_A_0',0,True),('flange_0','marker_plate_A',0,True),
    ('thruster_0','solar_1',-.001,True),('vehicle_bus','habitat',.0001,False)])
def test_contact_classification(vehicle,station,dist,failed):
    t=DockingTask();w=t.world
    contact=SimpleNamespace(geom1=w.m.geom(vehicle).id,geom2=w.m.geom(station).id,dist=dist)
    fake=SimpleNamespace(m=w.m,vehicle=w.vehicle,d=SimpleNamespace(contact=[contact]))
    with patch.object(t,'world',fake):assert t.structural_contact()==failed

@pytest.mark.parametrize('axial,lateral,angle,speed,jaw,expected',[
    (.159,.069,6.99,.01,.09,(True,False,False)),
    (.16,0,0,.01,.09,(False,False,False)),
    (0,.07,0,.01,.09,(False,False,False)),
    (0,0,7,.01,.09,(False,False,False)),
    (.044,.039,0,.079,.056,(True,True,False)),
    (.045,0,0,.01,.09,(True,False,False)),
    (0,0,0,.08,.09,(True,False,False)),
    (0,0,0,.01,.055,(True,False,False)),
    (0,0,0,.025,.09,(True,True,False)),
    (0,0,0,.01,.088,(True,True,False)),
    (0,0,0,.024,.089,(True,True,True)),
])
def test_predicate_thresholds(axial,lateral,angle,speed,jaw,expected):
    w=DockingTask().world;w.ever_contact=True
    with patch.object(w,'relative',return_value=(np.array([axial,lateral,0]),math.radians(angle),speed,0)), patch.object(w,'jaws',return_value=np.full(3,jaw)):
        assert w.predicates()==expected
        w.ever_contact=False
        assert not w.predicates()[1]

def test_substep_window_resets_and_failure_is_latched():
    t=DockingTask();w=t.world
    with patch.object(w,'predicates',return_value=(True,True,True)):
        for _ in range(20):t.step([0.]*12,False)
        assert t.score()['score']==100
    with patch.object(w,'predicates',return_value=(True,True,False)):
        t.step([0.]*12,False)
        assert t.score()['score']==40
    with patch.object(w,'predicates',return_value=(False,False,False)), patch.object(t,'structural_contact',side_effect=[True]+[False]*49):
        t.step([0.]*12,False)
    assert t.failure=='structural_collision' and t.ticks==22
    assert t.score()['score']==0

def test_scoring_metadata_and_public_mechanics():
    rules=public_spec();meta=contract().metadata()
    from caesrbench.tasks.c3_common.scoring_disclosure import specification
    assert rules['scoring']==specification({'scoring':meta})['scoring']
    assert '40*G' in meta['formula'] and '20*G +' not in meta['formula']
    assert meta['collision_terminates_execution']
    assert meta['success_bonus']==0 and meta['efficiency_max']==40
    assert rules['robot']==public_robot_model()
    assert DockingTask().score()['score']==0

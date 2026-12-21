"""D8.5 vestibule scene: mobile manipulator, two doors with closers, latches and an interlock, control runtime.

Robot (primitives with published kinematics; meshes belong to the visual upgrade):
  base   differential-drive platform in the Ridgeback/Fetch size class: two driven wheels on the
         centre axle, two frictionless casters, 110 kg
  arm    seven-revolute-joint chain with the Franka Panda link offsets, joint ranges, velocity and
         torque limits; gravity-compensated position servos (first-order target filter + PD)
  hand   parallel gripper in the 2F-85 class: two finger slides, 0–80 mm opening, 70 N grip
  cameras base front-left-mast forward RGB (640x480) and wrist RGB (320x240); no depth channel

World frame: x forward (direction of travel), y left, z up. Door 1 (pull, deadlatch lever
handle, closer) sits in wall 1 at x = 0, hinged at y = +0.45, opening toward -x. The vestibule
spans x in [0.05, 1.10], y in [-0.60, 0.60]. Door 2 (push bar, stronger closer) sits in wall 2
at x = 1.15, hinged at y = -0.45, opening toward +x. The interlock (published rule) retracts the
door-2 latch only while door 1 is fully closed.

Closer preload torques are bounded, published-range unknowns fixed per instance (C3 Section 1);
the instance values live in `PrivateInstance` and never reach the public package.
Numbers follow doc/release/task_spec/D8.5/SCENE.md and are design targets until the mechanism
checks freeze them.
"""
import math
from dataclasses import dataclass, field

import numpy as np

CONTROL_DT = 0.05
PHYSICS_DT = 0.002
SUBSTEPS = int(round(CONTROL_DT / PHYSICS_DT))
G = 9.81

# -- base -------------------------------------------------------------------------------
BASE_HALF = (0.35, 0.275, 0.135)        # chassis half extents (m); bottom at z = 0.08, top at 0.35
BASE_Z = 0.215
BASE_MASS = 90.0
WHEEL_RADIUS = 0.10
WHEEL_HALF_WIDTH = 0.025
WHEEL_Y = 0.30                            # half track
CASTER_RADIUS = 0.05
CASTER_X = 0.28
CASTER_LIFT = 0.0                         # casters touch the ground (frictionless): four-point support, the driven axle under the mass centre carries the weight
WHEEL_FRICTION = (0.9, 0.005, 0.0001)
WHEEL_KP = 150.0                          # N*m/rad: wheel position servo tracking the integrated velocity target (holds the base when stopped)
WHEEL_KV = 10.0                           # N*m per rad/s
WHEEL_WINDUP = 0.30                       # rad: the integrated target never leads the wheel by more than this when the base is blocked
WHEEL_TORQUE = 25.0                       # N*m per wheel
BASE_V_MAX = 0.60                         # m/s
BASE_W_MAX = 1.50                         # rad/s
BASE_A_MAX = 0.80                         # m/s^2 slew applied to the linear target
BASE_ALPHA_MAX = 3.00                     # rad/s^2 slew applied to the angular target
ARM_MOUNT = (0.15, 0.0, 0.75)             # arm base on top of the column (Fetch-class torso height), in the base frame
MAST_CAMERA = (0.30, 0.22, 1.55)          # base camera on a front-left sensor mast, above and ahead of the stowed arm, looking forward and 30 deg down
MAST_PITCH_DEG = 30.0

# -- arm: Franka Panda link offsets and limits (published) --------------------------------------
ARM_JOINTS = ('j1', 'j2', 'j3', 'j4', 'j5', 'j6', 'j7')
ARM_RANGE = ((-2.8973, 2.8973), (-1.7628, 1.7628), (-2.8973, 2.8973), (-3.0718, -0.0698),
             (-2.8973, 2.8973), (-0.0175, 3.7525), (-2.8973, 2.8973))
ARM_RATE = (2.175, 2.175, 2.175, 2.175, 2.61, 2.61, 2.61)         # rad/s
ARM_TORQUE = (87.0, 87.0, 87.0, 87.0, 12.0, 12.0, 12.0)           # N*m
ARM_KP = (600.0, 600.0, 600.0, 600.0, 250.0, 150.0, 50.0)
ARM_KV = (20.0, 20.0, 20.0, 20.0, 8.0, 6.0, 3.0)                   # low damping ratio keeps the tracking lag small
ARM_TAU = 0.03
ARM_MASS = (4.97, 0.65, 3.23, 3.59, 1.23, 1.67, 0.74)
HAND_MASS = 0.73
STOW = (0.0, -1.40, 0.0, -2.90, 0.0, 1.50, 0.785)                 # folded over the base; the hand stays inside the chassis footprint
HOME = (0.0, -0.785, 0.0, -2.356, 0.0, 1.571, 0.785)
FINGER_MAX = 0.04                         # per finger (m); opening = 2 * finger
GRIP_FORCE = 70.0                         # N per finger
GRIP_KP = 6000.0                         # saturates at the 70 N bound within 12 mm of travel
PAD_FRICTION = 1.5                       # rubber pads on steel
PAD_SOLREF = '0.005 1'                   # stiff pad and lever contacts: a 70 N pinch penetrates well under a millimetre
PAD_SOLIMP = '0.99 0.999 0.0005'
GRIP_KV = 120.0
FINGER_RATE = 0.10                        # m/s per finger

# -- building ---------------------------------------------------------------------------
WALL_T = 0.10
WALL_H = 2.40
DOOR_W = 0.90
DOOR_H = 2.05
DOOR_T = 0.04
DOOR_MASS = 35.0
LINTEL_Z = 2.10
WALL1_X = 0.0
WALL2_X = 1.15
VEST_Y = 0.60                             # inner half width of the vestibule
HINGE1_Y = 0.45                           # door 1 hinge (left), opens toward -x
HINGE2_Y = -0.45                          # door 2 hinge (right), opens toward +x
DOOR1_X = WALL1_X - WALL_T / 2 - DOOR_T / 2 - 0.005    # door 1 hangs on the pull face of wall 1 (5 mm clearance)
DOOR2_X = WALL2_X + WALL_T / 2 + DOOR_T / 2 + 0.005    # door 2 hangs on the push face of wall 2
DOOR_MAX = math.radians(110.0)
HANDLE_Z = 1.00
HANDLE_FROM_EDGE = 0.09                   # lever pivot distance from the free edge
HANDLE_LEVER = 0.14                       # lever length, pointing toward the hinge
HANDLE_RADIUS = 0.012
HANDLE_STANDOFF = 0.06                    # pivot axis stands off the pull face by this much
HANDLE_RANGE = math.radians(45.0)
HANDLE_PRESS = math.radians(25.0)         # latch retracted beyond this press angle
HANDLE_K = 3.0                            # N*m/rad return spring
HANDLE_PRELOAD_RAD = 0.30                 # spring reference below the stop: 0.9 N*m holds the lever up against its own weight
BAR_TRAVEL = 0.03
BAR_PRESS = 0.015
BAR_K = 600.0                             # N/m
BAR_RADIUS = 0.02
LATCH_ANGLE = math.radians(0.5)           # a door below this angle is 'at the strike'
CLOSED_ANGLE = math.radians(1.0)          # 'fully closed' for the interlock and the sub-goal
CLOSER_K = {'door1': 8.0, 'door2': 10.0}            # N*m/rad, published
CLOSER_C = {'door1': 300.0, 'door2': 320.0}         # N*m*s/rad while CLOSING below the delay zone (sweep valve): about 6 deg/s
CLOSER_C_DELAY = {'door1': 1800.0, 'door2': 1900.0}  # N*m*s/rad while CLOSING above CLOSER_DELAY_ANGLE (delayed-action valve): about 1.2 deg/s
CLOSER_DELAY_ANGLE = math.radians(70.0)             # delayed-action zone: an accessible-vestibule closer sweeps slowly near full open
CLOSER_C_OPEN = {'door1': 15.0, 'door2': 20.0}      # N*m*s/rad while OPENING (check valve): a hydraulic closer barely resists opening
CLOSER_T0_RANGE = {'door1': (15.0, 35.0), 'door2': (25.0, 45.0)}   # N*m preload at closed, published range
GOAL_X = 2.45                             # base centre beyond this x is outside door 2's swing
GOAL_HALF_Y = 1.0
TIP_RAD = math.radians(45.0)
START_POSE = (-1.30, -0.15, 0.0)          # base x, y, yaw at reset (public)


@dataclass(frozen=True)
class PrivateInstance:
    """Per-instance values inside the published ranges. Never exported (C3 Section 1)."""
    closer_t0: dict = field(default_factory=lambda: {'door1': 24.0, 'door2': 38.0})


@dataclass
class SceneSpec:
    doors: bool = True
    cameras: bool = True
    private: PrivateInstance = field(default_factory=PrivateInstance)
    start_pose: tuple = START_POSE
    # Opt-in review candidate. Historical v1/default physics remains reproducible.
    self_collision: bool = False
    enclosed: bool = False

    @staticmethod
    def review_candidate():
        """Unadmitted 2026-10-27 greybox; not yet a public agent profile."""
        return SceneSpec(self_collision=True, enclosed=True)

    @staticmethod
    def full():
        return SceneSpec()

    @staticmethod
    def minimal():
        """Robot on open ground plus door 1 alone (no wall 2, no vestibule), for the mechanism checks."""
        return SceneSpec(doors=True, cameras=False)


def _quat_z(yaw):
    return (math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2))


def _box(name, half, pos, rgba, extra=''):
    return (f'<geom name="{name}" type="box" size="{half[0]:.4f} {half[1]:.4f} {half[2]:.4f}" '
            f'pos="{pos[0]:.4f} {pos[1]:.4f} {pos[2]:.4f}" rgba="{rgba}" {extra}/>')


def _closer(door, private):
    """Joint spring giving torque -(T0 + K*theta) toward closed; the direction-dependent damping is set each substep."""
    k = CLOSER_K[door]
    t0 = private.closer_t0[door]
    return f'stiffness="{k}" damping="{CLOSER_C_OPEN[door]}" springref="{-t0 / k:.6f}"'


def _arm_xml(robot, review=False):
    """Panda-offset chain with capsule links; joint axes z in each link frame (Menagerie layout)."""
    r = ARM_RANGE
    j = [f'<joint name="{n}" type="hinge" axis="0 0 1" range="{lo} {hi}" damping="1.0"/>' for n, (lo, hi) in zip(ARM_JOINTS, r)]
    m = ARM_MASS
    paint = '0.92 0.92 0.93 1'
    dark = '0.15 0.15 0.17 1'
    cap = lambda name, fromto, rad, mass: (f'<geom name="{name}" type="capsule" fromto="{fromto}" size="{rad}" mass="{mass}" rgba="{paint}" {robot}/>')
    return f'''
        <body name="link1" pos="{ARM_MOUNT[0]} {ARM_MOUNT[1]} {ARM_MOUNT[2] + 0.333}" gravcomp="1">
          {j[0]}
          {cap('link1', '0 0 -0.27 0 0 0', 0.06, m[0])}
          <body name="link2" quat="1 -1 0 0" gravcomp="1">
            {j[1]}
            {cap('link2', '0 0 0 0 -0.316 0', 0.04 if review else 0.06, m[1])}
            <body name="link3" pos="0 -0.316 0" quat="1 1 0 0" gravcomp="1">
              {j[2]}
              {cap('link3', '0 0 0 0.0825 0 0', 0.05, m[2])}
              <body name="link4" pos="0.0825 0 0" quat="1 1 0 0" gravcomp="1">
                {j[3]}
                {cap('link4', '0 0 0 -0.061875 0.288 0' if review else '0 0 0 -0.0825 0.384 0', 0.04 if review else 0.05, m[3])}
                <body name="link5" pos="-0.0825 0.384 0" quat="1 -1 0 0" gravcomp="1">
                  {j[4]}
                  {cap('link5', '0 0 -0.08 0 0 0', 0.045, m[4])}
                  <body name="link6" quat="1 1 0 0" gravcomp="1">
                    {j[5]}
                    {cap('link6', '0 0 0 0.088 0 0', 0.045, m[5])}
                    <body name="link7" pos="0.088 0 0" quat="1 1 0 0" gravcomp="1">
                      {j[6]}
                      {cap('link7', '0 0 0 0 0 0.107', 0.04, m[6])}
                      <body name="hand" pos="0 0 0.107" quat="0.9238795 0 0 -0.3826834" gravcomp="1">
                        <inertial pos="0 0 0.04" mass="{HAND_MASS}" diaginertia="0.002 0.002 0.001"/>
                        <site name="wrist" pos="0 0 0" size="0.01"/>
                        {_box('palm', (0.02, 0.10, 0.03), (0.0, 0.0, 0.03), dark, robot)}
                        <camera name="wrist" pos="0.05 0 0.02" xyaxes="0 -1 0 -1 0 0" fovy="75"/>
                        <site name="tcp" pos="0 0 0.095" size="0.005"/>
                        <body name="finger_left" pos="0 0 0.06">
                          <joint name="finger_left" type="slide" axis="0 1 0" range="0 {FINGER_MAX}" damping="5"/>
                          {_box('pad_left', (0.012, 0.008, 0.03), (0.0, 0.008, 0.03), dark, robot + f' friction="{PAD_FRICTION} 0.02 0.0005" condim="4" solref="{PAD_SOLREF}" solimp="{PAD_SOLIMP}"')}
                        </body>
                        <body name="finger_right" pos="0 0 0.06">
                          <joint name="finger_right" type="slide" axis="0 -1 0" range="0 {FINGER_MAX}" damping="5"/>
                          {_box('pad_right', (0.012, 0.008, 0.03), (0.0, -0.008, 0.03), dark, robot + f' friction="{PAD_FRICTION} 0.02 0.0005" condim="4" solref="{PAD_SOLREF}" solimp="{PAD_SOLIMP}"')}
                        </body>
                      </body>
                    </body>
                  </body>
                </body>
              </body>
            </body>
          </body>
        </body>'''


def mjcf(spec):
    robot = f'contype="2" conaffinity="{3 if spec.self_collision else 1}"'
    env = 'contype="1" conaffinity="3"'          # building, doors, ground collide with everything
    wall_rgba = '0.78 0.76 0.72 1'
    door_rgba = '0.55 0.36 0.22 1'
    steel = '0.70 0.71 0.73 1'
    chassis = '0.20 0.22 0.26 1'
    mast_x = -0.25 if spec.self_collision else MAST_CAMERA[0]
    mast_boom = (f'<geom name="mast_boom" type="capsule" fromto="{mast_x} {MAST_CAMERA[1]} {MAST_CAMERA[2] - 0.10} {MAST_CAMERA[0]} {MAST_CAMERA[1]} {MAST_CAMERA[2] - 0.10}" size="0.02" mass="0.5" rgba="0.3 0.3 0.32 1" {robot}/>'
                 if spec.self_collision else '')
    p = spec.private
    hw, hh = DOOR_W / 2, DOOR_H / 2
    # door 1: hinge body at (DOOR1_X, HINGE1_Y) on the pull face of the wall; the panel extends toward -y; axis -z so that positive opens toward -x
    door1 = f'''
    <body name="door1" pos="{DOOR1_X} {HINGE1_Y} 0">
      <joint name="door1" type="hinge" axis="0 0 -1" range="0 {DOOR_MAX}" {_closer('door1', p)}/>
      <inertial pos="0 {-hw} {hh}" mass="{DOOR_MASS}" diaginertia="{DOOR_MASS * (DOOR_W ** 2 + DOOR_H ** 2) / 12:.3f} {DOOR_MASS * DOOR_H ** 2 / 12:.3f} {DOOR_MASS * DOOR_W ** 2 / 12:.3f}"/>
      {_box('door1_panel', (DOOR_T / 2, hw - 0.005, hh), (0.0, -hw, hh + 0.01), door_rgba, env)}
      <body name="handle1" pos="{-DOOR_T / 2 - HANDLE_STANDOFF} {-(DOOR_W - HANDLE_FROM_EDGE)} {HANDLE_Z}">
        <joint name="handle1" type="hinge" axis="-1 0 0" range="0 {HANDLE_RANGE}" stiffness="{HANDLE_K}" springref="{-HANDLE_PRELOAD_RAD}" damping="0.3"/>
        <geom name="handle1_boss" type="cylinder" fromto="0 0 0 {HANDLE_STANDOFF} 0 0" size="{HANDLE_RADIUS}" mass="0.3" rgba="{steel}" {env}/>
        <geom name="handle1_lever" type="capsule" fromto="0 0 0 0 {HANDLE_LEVER} 0" size="{HANDLE_RADIUS}" mass="0.3" rgba="{steel}" {env} friction="1.0 0.02 0.0005" condim="4" solref="{PAD_SOLREF}" solimp="{PAD_SOLIMP}"/>
        <site name="handle1_tip" pos="0 {HANDLE_LEVER} 0" size="0.005"/>
        <site name="handle1_grip" pos="0 {HANDLE_LEVER - 0.03} 0" size="0.005"/>
      </body>
      <site name="door1_edge" pos="0 {-DOOR_W} {HANDLE_Z}" size="0.005"/>
    </body>'''
    # door 2: hinge at (DOOR2_X, HINGE2_Y) on the push face of wall 2; the panel extends toward +y; axis -z so that positive opens toward +x
    door2 = f'''
    <body name="door2" pos="{DOOR2_X} {HINGE2_Y} 0">
      <joint name="door2" type="hinge" axis="0 0 -1" range="0 {DOOR_MAX}" {_closer('door2', p)}/>
      <inertial pos="0 {hw} {hh}" mass="{DOOR_MASS}" diaginertia="{DOOR_MASS * (DOOR_W ** 2 + DOOR_H ** 2) / 12:.3f} {DOOR_MASS * DOOR_H ** 2 / 12:.3f} {DOOR_MASS * DOOR_W ** 2 / 12:.3f}"/>
      {_box('door2_panel', (DOOR_T / 2, hw - 0.005, hh), (0.0, hw, hh + 0.01), door_rgba, env)}
      <body name="bar2" pos="{-DOOR_T / 2 - 0.05} {hw} {HANDLE_Z}">
        <joint name="bar2" type="slide" axis="1 0 0" range="0 {BAR_TRAVEL}" stiffness="{BAR_K}" damping="20"/>
        <geom name="bar2_rail" type="capsule" fromto="0 {-hw + 0.10} 0 0 {hw - 0.10} 0" size="{BAR_RADIUS}" mass="1.5" rgba="{steel}" {env}/>
        <geom name="bar2_post_l" type="cylinder" fromto="0 {-hw + 0.12} 0 0.05 {-hw + 0.12} 0" size="0.012" mass="0.2" rgba="{steel}" {env}/>
        <geom name="bar2_post_r" type="cylinder" fromto="0 {hw - 0.12} 0 0.05 {hw - 0.12} 0" size="0.012" mass="0.2" rgba="{steel}" {env}/>
        <site name="bar2_mid" pos="0 0 0" size="0.005"/>
      </body>
      <site name="door2_edge" pos="0 {DOOR_W} {HANDLE_Z}" size="0.005"/>
    </body>'''
    walls = []
    if spec.enclosed:
        # Visible outer shell joins both partition walls: no path around their ends.
        # Inner bounds x [-3.2, 4.2], y [-2, 2] leave the existing pull arc intact.
        for name, half, pos in (
            ('outer_north', (3.75, 0.05, WALL_H / 2), (0.5, 2.05, WALL_H / 2)),
            ('outer_south', (3.75, 0.05, WALL_H / 2), (0.5, -2.05, WALL_H / 2)),
            ('outer_start', (0.05, 2.10, WALL_H / 2), (-3.25, 0, WALL_H / 2)),
            ('outer_goal', (0.05, 2.10, WALL_H / 2), (4.25, 0, WALL_H / 2)),
        ):
            walls.append(_box(name, half, pos, wall_rgba, env))
    # wall 1 around the doorway: left and right piers, lintel
    pier = (WALL_T / 2, (2.0 - HINGE1_Y) / 2, WALL_H / 2)
    walls.append(_box('wall1_left', pier, (WALL1_X, HINGE1_Y + pier[1], WALL_H / 2), wall_rgba, env))
    walls.append(_box('wall1_right', pier, (WALL1_X, -HINGE1_Y - pier[1], WALL_H / 2), wall_rgba, env))
    walls.append(_box('wall1_lintel', (WALL_T / 2, HINGE1_Y, (WALL_H - LINTEL_Z) / 2), (WALL1_X, 0.0, (WALL_H + LINTEL_Z) / 2), wall_rgba, env))
    if spec.doors:
        walls.append(_box('wall2_left', pier, (WALL2_X, HINGE1_Y + pier[1], WALL_H / 2), wall_rgba, env))
        walls.append(_box('wall2_right', pier, (WALL2_X, -HINGE1_Y - pier[1], WALL_H / 2), wall_rgba, env))
        walls.append(_box('wall2_lintel', (WALL_T / 2, HINGE1_Y, (WALL_H - LINTEL_Z) / 2), (WALL2_X, 0.0, (WALL_H + LINTEL_Z) / 2), wall_rgba, env))
        side = ((WALL2_X - WALL1_X) / 2, WALL_T / 2, WALL_H / 2)
        walls.append(_box('vest_left', side, ((WALL1_X + WALL2_X) / 2, VEST_Y + WALL_T / 2, WALL_H / 2), wall_rgba, env))
        walls.append(_box('vest_right', side, ((WALL1_X + WALL2_X) / 2, -VEST_Y - WALL_T / 2, WALL_H / 2), wall_rgba, env))
        walls.append(_box('goal_mark', (0.5, GOAL_HALF_Y, 0.002), (GOAL_X + 0.5, 0.0, 0.002), '0.30 0.70 0.90 0.35', 'contype="0" conaffinity="0" group="2"'))
    sx, sy, syaw = spec.start_pose
    q = _quat_z(syaw)
    cams = ''
    if spec.cameras:
        sp, cp = math.sin(math.radians(MAST_PITCH_DEG)), math.cos(math.radians(MAST_PITCH_DEG))
        cams = (f'<camera name="base" pos="{MAST_CAMERA[0]} {MAST_CAMERA[1]} {MAST_CAMERA[2]}" '
                f'xyaxes="0 -1 0 {sp:.4f} 0 {cp:.4f}" fovy="70"/>')
    act = []
    for i, n in enumerate(ARM_JOINTS):
        act.append(f'<general name="{n}" joint="{n}" dyntype="filterexact" dynprm="{ARM_TAU}" gaintype="fixed" gainprm="{ARM_KP[i]}" '
                   f'biastype="affine" biasprm="0 {-ARM_KP[i]} {-ARM_KV[i]}" ctrlrange="{ARM_RANGE[i][0]} {ARM_RANGE[i][1]}" '
                   f'forcerange="{-ARM_TORQUE[i]} {ARM_TORQUE[i]}"/>')
    for n in ('finger_left', 'finger_right'):
        act.append(f'<general name="{n}" joint="{n}" gaintype="fixed" gainprm="{GRIP_KP}" biastype="affine" biasprm="0 {-GRIP_KP} {-GRIP_KV}" '
                   f'ctrlrange="0 {FINGER_MAX}" forcerange="{-GRIP_FORCE} {GRIP_FORCE}"/>')
    for n in ('wheel_left', 'wheel_right'):
        act.append(f'<general name="{n}" joint="{n}" gaintype="fixed" gainprm="{WHEEL_KP}" biastype="affine" biasprm="0 {-WHEEL_KP} {-WHEEL_KV}" '
                   f'forcerange="{-WHEEL_TORQUE} {WHEEL_TORQUE}"/>')
    sensors = ''.join(f'<jointpos name="{n}_pos" joint="{n}"/><jointvel name="{n}_vel" joint="{n}"/>' for n in ARM_JOINTS + ('finger_left', 'finger_right', 'wheel_left', 'wheel_right'))
    sensors += '<force name="wrist_force" site="wrist"/><torque name="wrist_torque" site="wrist"/>'
    sensors += '<framequat name="base_quat" objtype="body" objname="base"/><gyro name="base_gyro" site="imu"/>'
    # wheel collision is an ellipsoid (wheel radius across the rolling plane, half the tread width along the axle): one contact
    # point under the axle. A cylinder-plane contact puts points on both rim edges, which scrub against each other whenever the
    # base turns and made the wheels slip and lift (odometry 23 % short in yaw); a sphere would stick 7.5 cm out past the tread.
    wheel = lambda name, y: (f'<body name="{name}" pos="0 {y} {WHEEL_RADIUS}"><joint name="{name}" type="hinge" axis="0 1 0" damping="0.5"/>'
                             f'<geom name="{name}" type="ellipsoid" size="{WHEEL_RADIUS} {WHEEL_HALF_WIDTH} {WHEEL_RADIUS}" mass="3.0" rgba="0.1 0.1 0.1 1" '
                             f'{robot} friction="{WHEEL_FRICTION[0]} {WHEEL_FRICTION[1]} {WHEEL_FRICTION[2]}" condim="3"/></body>')
    return f"""
<mujoco model="d8_5_vestibule">
  <compiler angle="radian"/>
  <option timestep="{PHYSICS_DT}" integrator="implicitfast" cone="elliptic" impratio="10"/>
  <default>
    <geom condim="3" friction="0.8 0.005 0.0001" solref="0.01 1" solimp="0.95 0.99 0.001"/>
    <!-- pair friction is the maximum over the two geoms: the ground carries none so that the casters roll free and the wheels set the traction -->
  </default>
  <worldbody>
    <light pos="0 -2 5" dir="0 0.3 -1" diffuse="0.9 0.9 0.9"/>
    <geom name="ground" type="plane" size="8 8 0.5" rgba="0.50 0.50 0.52 1" friction="0.0001 0 0" {env}/>
    {''.join(walls)}
    {door1 if spec.doors else ''}
    {door2 if spec.doors else ''}
    <!-- reviewer camera: maintainer renders only, never an agent sensor -->
    <camera name="review" pos="-1.5 -4.5 3.2" xyaxes="0.95 0.32 0 -0.17 0.5 0.85" fovy="50"/>
    <body name="base" pos="{sx} {sy} 0" quat="{q[0]:.6f} {q[1]:.6f} {q[2]:.6f} {q[3]:.6f}">
      <freejoint name="base"/>
      <inertial pos="0 0 {BASE_Z}" mass="{BASE_MASS}" diaginertia="4.0 5.5 7.5"/>
      <site name="imu" pos="0 0 {BASE_Z}" size="0.01"/>
      <site name="base_ref" pos="0 0 0" size="0.01"/>
      {_box('chassis', BASE_HALF, (0.0, 0.0, BASE_Z), chassis, robot)}
      {_box('column', (0.08, 0.08, (ARM_MOUNT[2] - BASE_Z - BASE_HALF[2]) / 2), (ARM_MOUNT[0], 0.0, (ARM_MOUNT[2] + BASE_Z + BASE_HALF[2]) / 2), chassis, robot)}
      <geom name="mast" type="cylinder" fromto="{mast_x} {MAST_CAMERA[1]} {BASE_Z + BASE_HALF[2]} {mast_x} {MAST_CAMERA[1]} {MAST_CAMERA[2] - 0.10}" size="0.02" mass="2.0" rgba="0.3 0.3 0.32 1" {robot}/>
      {mast_boom}
      <geom name="caster_front" type="sphere" size="{CASTER_RADIUS}" pos="{CASTER_X} 0 {CASTER_RADIUS + CASTER_LIFT}" mass="1.0" rgba="0.1 0.1 0.1 1" {robot} condim="1" friction="0.0001 0 0"/>
      <geom name="caster_rear" type="sphere" size="{CASTER_RADIUS}" pos="{-CASTER_X} 0 {CASTER_RADIUS + CASTER_LIFT}" mass="1.0" rgba="0.1 0.1 0.1 1" {robot} condim="1" friction="0.0001 0 0"/>
      {cams}
      {wheel('wheel_left', WHEEL_Y)}
      {wheel('wheel_right', -WHEEL_Y)}
      {_arm_xml(robot, review=spec.self_collision)}
    </body>
  </worldbody>
  <actuator>
    {''.join(act)}
  </actuator>
  <sensor>
    {sensors}
  </sensor>
</mujoco>
"""


def build_model(spec, xml_override=None):
    import mujoco
    return mujoco.MjModel.from_xml_string(xml_override or mjcf(spec))


class VestibuleWorld:
    """Control-tick runtime: base velocity targets, arm joint targets, gripper opening; latch logic each substep."""

    def __init__(self, spec=None, xml_override=None):
        import mujoco
        self.mj = mujoco
        self.spec = spec or SceneSpec.full()
        self.model = build_model(self.spec, xml_override)
        self.data = mujoco.MjData(self.model)
        m = self.model
        jid = lambda n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n)
        self.arm_q = [m.jnt_qposadr[jid(n)] for n in ARM_JOINTS]
        self.arm_v = [m.jnt_dofadr[jid(n)] for n in ARM_JOINTS]
        self.arm_act = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_ACTUATOR, n) for n in ARM_JOINTS]
        self.finger_q = [m.jnt_qposadr[jid(n)] for n in ('finger_left', 'finger_right')]
        self.finger_act = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_ACTUATOR, n) for n in ('finger_left', 'finger_right')]
        self.wheel_q = [m.jnt_qposadr[jid(n)] for n in ('wheel_left', 'wheel_right')]
        self.wheel_v = [m.jnt_dofadr[jid(n)] for n in ('wheel_left', 'wheel_right')]
        self.wheel_act = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_ACTUATOR, n) for n in ('wheel_left', 'wheel_right')]
        self.base_body = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, 'base')
        base_j = jid('base')
        self.base_q, self.base_v = m.jnt_qposadr[base_j], m.jnt_dofadr[base_j]
        self.hand_body = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, 'hand')
        self.tcp_site = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, 'tcp')
        self.wrist_site = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, 'wrist')
        self.doors = {}
        if self.spec.doors:
            for d in ('door1', 'door2'):
                j = jid(d)
                self.doors[d] = {'joint': j, 'q': m.jnt_qposadr[j], 'v': m.jnt_dofadr[j], 'body': mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, d)}
            self.handle_q = m.jnt_qposadr[jid('handle1')]
            self.bar_q = m.jnt_qposadr[jid('bar2')]
            self.sites = {n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, n) for n in ('handle1_tip', 'handle1_grip', 'door1_edge', 'bar2_mid', 'door2_edge')}
        self.robot_geoms = [g for g in range(m.ngeom) if m.geom_contype[g] == 2]
        self.ground_geom = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, 'ground')
        sid = lambda n: mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SENSOR, n)
        self.force_adr = m.sensor_adr[sid('wrist_force')]
        self.torque_adr = m.sensor_adr[sid('wrist_torque')]
        self.gyro_adr = m.sensor_adr[sid('base_gyro')]
        self.quat_adr = m.sensor_adr[sid('base_quat')]
        self.reset()

    # -- lifecycle -------------------------------------------------------------------------
    def reset(self):
        self.mj.mj_resetData(self.model, self.data)
        for q, a, v in zip(self.arm_q, self.arm_act, STOW):
            self.data.qpos[q] = v
            self.data.ctrl[a] = v
            self.data.act[a] = v
        for q, a in zip(self.finger_q, self.finger_act):
            self.data.qpos[q] = FINGER_MAX
            self.data.ctrl[a] = FINGER_MAX
        self.arm_target = np.array(STOW, dtype=float)
        self.grip_target = FINGER_MAX
        self.base_target = np.zeros(2)          # (v, w) after slew
        self.wheel_ctrl = np.array([self.data.qpos[q] for q in self.wheel_q])   # integrated wheel angle targets
        for a, c in zip(self.wheel_act, self.wheel_ctrl):
            self.data.ctrl[a] = c
        self.odom = np.array(self.spec.start_pose, dtype=float)   # dead-reckoned from the wheel encoders
        self._last_wheels = np.array([self.data.qpos[q] for q in self.wheel_q])
        self.latched = {'door1': True, 'door2': True}
        self.tick = 0
        self._apply_latches()
        self.mj.mj_forward(self.model, self.data)

    # -- latches and interlock (published mechanical rules) ----------------------------------
    def door_angle(self, name):
        return float(self.data.qpos[self.doors[name]['q']])

    def handle_pressed(self):
        return float(self.data.qpos[self.handle_q]) > HANDLE_PRESS

    def bar_pressed(self):
        return float(self.data.qpos[self.bar_q]) > BAR_PRESS

    def door1_closed(self):
        return self.door_angle('door1') < CLOSED_ANGLE

    def _apply_latches(self):
        if not self.doors:
            return
        m = self.model
        a1, a2 = self.door_angle('door1'), self.door_angle('door2')
        # deadlatch: holds at the strike unless the lever is pressed; relatches automatically at the strike. A latched door
        # stays latched until the lever is pressed (hysteresis), whatever the soft joint limit lets the angle do under load.
        self.latched['door1'] = bool((self.latched['door1'] or a1 < LATCH_ANGLE) and not self.handle_pressed())
        # door 2: latch retracted by the push bar only while door 1 is fully closed (interlock); same hysteresis
        self.latched['door2'] = bool((self.latched['door2'] or a2 < LATCH_ANGLE) and not (self.bar_pressed() and self.door1_closed()))
        for name in ('door1', 'door2'):
            j = self.doors[name]['joint']
            m.jnt_range[j] = (0.0, LATCH_ANGLE) if self.latched[name] else (0.0, DOOR_MAX)
            # closer valves: heavy damping only while the door is closing (angle decreasing); heavier still in the delayed-action zone
            angle = a1 if name == 'door1' else a2
            if self.data.qvel[self.doors[name]['v']] < 0.0:
                m.dof_damping[self.doors[name]['v']] = CLOSER_C_DELAY[name] if angle > CLOSER_DELAY_ANGLE else CLOSER_C[name]
            else:
                m.dof_damping[self.doors[name]['v']] = CLOSER_C_OPEN[name]

    # -- state helpers ---------------------------------------------------------------------------
    def base_pose(self):
        """True base x, y, yaw (private; the agent gets odometry)."""
        q = self.data.qpos[self.base_q:self.base_q + 7]
        yaw = math.atan2(2 * (q[3] * q[6] + q[4] * q[5]), 1 - 2 * (q[5] ** 2 + q[6] ** 2))
        return float(q[0]), float(q[1]), float(yaw)

    def base_speed(self):
        return float(np.linalg.norm(self.data.qvel[self.base_v:self.base_v + 3]))

    def base_tilt(self):
        R = self.data.xmat[self.base_body].reshape(3, 3)
        return float(math.atan2(R[2, 1], R[2, 2])), float(-math.asin(max(-1.0, min(1.0, R[2, 0]))))

    def tipped(self):
        roll, pitch = self.base_tilt()
        return abs(roll) > TIP_RAD or abs(pitch) > TIP_RAD

    def arm_angles(self):
        return [float(self.data.qpos[q]) for q in self.arm_q]

    def arm_rates(self):
        return [float(self.data.qvel[v]) for v in self.arm_v]

    def gripper_opening(self):
        return float(sum(self.data.qpos[q] for q in self.finger_q))

    def grip_force(self):
        return float(sum(abs(self.data.actuator_force[a]) for a in self.finger_act) / 2)

    def wrist_ft(self):
        f = self.data.sensordata[self.force_adr:self.force_adr + 3]
        t = self.data.sensordata[self.torque_adr:self.torque_adr + 3]
        return [float(v) for v in f], [float(v) for v in t]

    def wheel_rates(self):
        return [float(self.data.qvel[v]) for v in self.wheel_v]

    def imu(self):
        """Base IMU: body-frame angular rates [x, y, z] and accelerometer-grade tilt [roll, pitch] (from the frame quaternion sensor)."""
        g = self.data.sensordata[self.gyro_adr:self.gyro_adr + 3]
        qw, qx, qy, qz = self.data.sensordata[self.quat_adr:self.quat_adr + 4]
        roll = math.atan2(2 * (qw * qx + qy * qz), 1 - 2 * (qx * qx + qy * qy))
        pitch = math.asin(max(-1.0, min(1.0, 2 * (qw * qy - qz * qx))))
        return [float(v) for v in g], [float(roll), float(pitch)]

    def tcp(self):
        return self.data.site_xpos[self.tcp_site].copy(), self.data.site_xmat[self.tcp_site].reshape(3, 3).copy()

    def site(self, name):
        return self.data.site_xpos[self.sites[name]].copy()

    def robot_x_extent(self):
        """Min and max world x over the robot's collision geoms (axis-aligned bound), for clearance checks."""
        m, d = self.model, self.data
        lo, hi = math.inf, -math.inf
        for g in self.robot_geoms:
            r = float(np.max(m.geom_size[g])) if m.geom_type[g] != 6 else float(np.linalg.norm(m.geom_size[g]))
            x = float(d.geom_xpos[g][0])
            lo, hi = min(lo, x - r), max(hi, x + r)
        return lo, hi

    def contacts(self, body_name):
        bid = self.mj.mj_name2id(self.model, self.mj.mjtObj.mjOBJ_BODY, body_name)
        out = []
        for i in range(self.data.ncon):
            c = self.data.contact[i]
            if self.model.geom_bodyid[c.geom1] == bid or self.model.geom_bodyid[c.geom2] == bid:
                out.append((self.mj.mj_id2name(self.model, self.mj.mjtObj.mjOBJ_GEOM, c.geom1),
                            self.mj.mj_id2name(self.model, self.mj.mjtObj.mjOBJ_GEOM, c.geom2), float(c.dist)))
        return out

    def robot_touching(self, body_name):
        """True when any robot geom touches any geom of the named body."""
        bid = self.mj.mj_name2id(self.model, self.mj.mjtObj.mjOBJ_BODY, body_name)
        for i in range(self.data.ncon):
            c = self.data.contact[i]
            b1, b2 = self.model.geom_bodyid[c.geom1], self.model.geom_bodyid[c.geom2]
            if (b1 == bid and c.geom2 in self.robot_geoms) or (b2 == bid and c.geom1 in self.robot_geoms):
                return True
        return False

    # -- kinematics (maintainer helpers; the public robot_model.json carries the same chain) -----------
    def jacobian_tcp(self):
        jacp = np.zeros((3, self.model.nv))
        jacr = np.zeros((3, self.model.nv))
        self.mj.mj_jacSite(self.model, self.data, jacp, jacr, self.tcp_site)
        return jacp[:, self.arm_v], jacr[:, self.arm_v]

    # -- control ------------------------------------------------------------------------------------
    def step(self, base_vw, arm_targets, grip_opening):
        """One control tick.

        base_vw: (linear m/s, angular rad/s) targets, slewed at the published accelerations;
        arm_targets: seven joint targets, clipped to range and slewed at the joint velocity limits;
        grip_opening: 0–0.08 m, slewed at the finger speed. 25 physics substeps.
        """
        v, w = float(np.clip(base_vw[0], -BASE_V_MAX, BASE_V_MAX)), float(np.clip(base_vw[1], -BASE_W_MAX, BASE_W_MAX))
        self.base_target[0] += float(np.clip(v - self.base_target[0], -BASE_A_MAX * CONTROL_DT, BASE_A_MAX * CONTROL_DT))
        self.base_target[1] += float(np.clip(w - self.base_target[1], -BASE_ALPHA_MAX * CONTROL_DT, BASE_ALPHA_MAX * CONTROL_DT))
        wl = (self.base_target[0] - self.base_target[1] * WHEEL_Y) / WHEEL_RADIUS
        wr = (self.base_target[0] + self.base_target[1] * WHEEL_Y) / WHEEL_RADIUS
        targets = np.asarray(arm_targets, dtype=float).reshape(7)
        for i in range(7):
            lo, hi = ARM_RANGE[i]
            t = min(hi, max(lo, targets[i]))
            d = ARM_RATE[i] * CONTROL_DT
            self.arm_target[i] += min(d, max(-d, t - self.arm_target[i]))
            self.data.ctrl[self.arm_act[i]] = self.arm_target[i]
        g = min(2 * FINGER_MAX, max(0.0, float(grip_opening))) / 2
        d = FINGER_RATE * CONTROL_DT
        self.grip_target += min(d, max(-d, g - self.grip_target))
        for a in self.finger_act:
            self.data.ctrl[a] = self.grip_target
        for _ in range(SUBSTEPS):
            # wheel velocity servo realised as a position servo on the integrated target (holds when stopped,
            # never winds up further than WHEEL_WINDUP when the base is blocked)
            for i, (q, a, rate) in enumerate(zip(self.wheel_q, self.wheel_act, (wl, wr))):
                self.wheel_ctrl[i] += rate * PHYSICS_DT
                actual = self.data.qpos[q]
                self.wheel_ctrl[i] = min(actual + WHEEL_WINDUP, max(actual - WHEEL_WINDUP, self.wheel_ctrl[i]))
                self.data.ctrl[a] = self.wheel_ctrl[i]
            self._apply_latches()
            self.mj.mj_step(self.model, self.data)
        # odometry from the wheel encoders (dead reckoning; slip is not corrected)
        wheels = np.array([self.data.qpos[q] for q in self.wheel_q])
        dl, dr = (wheels - self._last_wheels) * WHEEL_RADIUS
        self._last_wheels = wheels
        ds, dyaw = (dl + dr) / 2, (dr - dl) / (2 * WHEEL_Y)
        yaw_mid = self.odom[2] + dyaw / 2
        self.odom += (ds * math.cos(yaw_mid), ds * math.sin(yaw_mid), dyaw)
        self.odom[2] = math.atan2(math.sin(self.odom[2]), math.cos(self.odom[2]))
        self.tick += 1
        return self.tick

    def hold(self, ticks):
        for _ in range(ticks):
            self.step((0.0, 0.0), self.arm_target, 2 * self.grip_target)

# Interface — D10.1

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK end_episode or local helpers never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Service commands below describe service options; coordinate both ends within one command, or use a provided local_test helper.

## Your copy of the simulator

```sh
cp -r /public/src/caesrbench/tasks/d10_1_workbench /work/submission/sim   # edit the numbers/code in this copy
```

```python
import sys
sys.path.insert(0, '/work/submission')          # your copy is the package "sim"
from sim.replay import replay_record            # the public package stays importable as
result = replay_record('/public/records/01')    # caesrbench.tasks.d10_1_workbench
```

Every world is built from the source as it is when the module is imported; start a new Python
process (or a fresh import under another package name) after editing. The package finds the
robot, gripper and visual assets in /public/artifacts/d10_1_workbench/robot_assets_ur10e.

## Controls, calibration and replay


Controls are held for 0.02 s per row; six joint-position targets are radians.
The seventh column is the gripper position command in [0,255]. The optional eighth
is the angular fixed-tendon generalized drive cap in [0,5] N m, not fingertip force.
The supplied controls all have eight columns. The controller law, gains, limits
and compensation are specified by the original model and runtime source.

Integration step: 0.0005 s. Each camera: 960 x 720 lossless RGB at 50 fps.
Use frame_times.npy: frame 0 is at 0.01 s. Frame k is at 0.01 + 0.02*k s.
Records 01/02 contain 450 frames per view; record 03 contains 500. Each row of
commands is one executed interval; no extra endpoint command is executed.
Old/new share cameras, times and control arrays. A fixed mount is not a fixed
world pose for the wrist camera; its installation is public, its target trajectory
is not supplied. No depth or numeric target sensor channels are provided.

Configuration drawer_ballast_kg installs a rigid steel plate of width 0.40 m
and length 0.30 m. Its thickness is mass/(0.40*0.30*7870), using steel density
7870 kg/m3. Two visible clamps each weigh 0.08 kg. Record 01 uses 40 kg and
record 02 uses 1 kg. Loose tools are placed on the tabletop by the public reset
recipe to avoid intersection with the plate. Both worlds use exactly the same
record construction. Initial settling is included in the recorded controls.

The source uses SI units: lengths m, masses kg, time s, angles rad, forces N,
torques N m. Viscous joint coefficients have force or torque times seconds per
metre or radian; friction coefficients are dimensionless. Read the complete
source for each quantity's definition and any actuator transmission convention.


## Original-world SDK

For direct Client use, explicitly select timestep=0.0005 and the record reset/configuration;
replay_record already reads these settings from record.json.
Client offers execute/observe/inspect/reset/rewind/get_time. Local state
inspection is allowed. execute accepts 1–1000 actions at a time, with six joint
position targets, gripper command and optional drive cap. To try a hypothesis, edit
the source of your copy and build a new world from it. All original model data remain available.

`replay_record` replays a supplied record locally and can render selected frames.
Reset and rewind affect only the local hypothesis. New clients do not renew the
outer development deadline. Do not mistake local state arrays for target observations.

## Calls the evaluation uses (keep them)

The evaluation imports your directory /work/submission/sim as a Python package under a private
name (only files inside it; use relative imports such as `from .model import ...`; the runtime's
own packages such as numpy, scipy and mujoco are available, the robot assets are at the same
/public path) and uses only these calls, with these meanings:

```python
from <package>.runtime import World
w = World(timestep=0.0005, configuration=cfg)    # cfg: the sequence's public scene configuration
w.reset(arm_q, warmup=0.0, initial_joints=..., initial_bodies=...)   # the sequence's reset recipe
w.step(row, 0.02)        # row: 6 joint targets, gripper [0,255], drive cap [0,5]; 40 steps of 0.0005 s
w.model, w.data          # the mujoco.MjModel / mujoco.MjData of the world
```

After each control row it reads `w.data.qpos` and computes, with `mujoco.mj_kinematics`, the
world positions of points fixed to bodies of the model (among them `drawer`, `lid`, `latch_left`,
`latch_right`, `tray`, `staging_block`, `pliers`, `pliers_other`, `bearing_0`, `socket_0` and the
gripper finger pads); keep these body names. Rendering is not used. Each test sequence runs in its
own process with a wall-time limit of about 5 times what the original simulator needs for it (at
least 60 s); keep the simulation speed comparable to the original.

## Checking the package

```sh
public-check        # /work/submission/sim: structure and Python syntax; nothing is run
```

It does not run hidden cases or report accuracy.

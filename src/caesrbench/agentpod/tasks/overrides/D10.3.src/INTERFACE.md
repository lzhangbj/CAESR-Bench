# Interface — D10.3

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Service commands below describe service options; coordinate both ends within one command, or use a provided local_test helper.

## Local replay

```sh
cp -r /public/sim /work/submission/sim
python -m sdk.client --sim /work/submission/sim --experiment seq_01 --output /work/local-trial
```

`--sim` selects the simulator package directory (default `/public/sim`); the client imports it as the package `sim`, the same way the evaluation does.

## Local hypotheses

You may inspect, modify and simulate LOCAL models, author local controls, rewind
and render selected frames. There is NO live changed-world API, extra target
recording, correctness feedback, target pose/IMU/depth/mask/contact-label/actual
rotor-speed/wind trace. Local simulator outputs are hypothesis predictions.
Wind record time is [0,34] seconds; querying outside it raises an error. The
fixed spatial field decays to background wind away from its two local zones.

## Replay and rewind

sim.model.World exposes reset(initial), step(command), run(experiment), snapshot() and restore(snapshot) for local hypotheses. The public experiments.json contains complete known resets and controls. For local frame rendering, append --render --frames 0,50,100 to the client command. All outputs must be under /work. Use the provided Blender binary; its path is in RUNTIME.md.

To import a package copy in your own scripts:

```python
import importlib, importlib.util, sys
spec = importlib.util.spec_from_file_location('sim', '/work/submission/sim/__init__.py',
                                              submodule_search_locations=['/work/submission/sim'])
pkg = importlib.util.module_from_spec(spec); sys.modules['sim'] = pkg; spec.loader.exec_module(pkg)
model = importlib.import_module('sim.model')
```

## Calls the evaluation uses

The evaluation imports your package directory as the package `sim` (relative imports inside it work; nothing outside it is imported from /public) after writing the public wind record into it as `wind_record.json`, and then uses only:

- `sim.model.World()`: construction with no arguments.
- `World.reset(initial)`: `initial` is a dict with `position` (3, m, world), `quaternion_wxyz` (4, unit), `velocity_world_angular_body` (6: world linear m/s, body angular rad/s), `motor_rad_s` (4, actual rotor speeds) and `wind_time_origin` (s, the wind record time at simulation time 0), as in experiments.json.
- `World.step(command)`: advances the simulation by one 1 ms physics step; `command` is the list of four rotor target speeds in rad/s in [0, 650]. Each 50 Hz command is applied for 20 consecutive steps.
- `World.data.qpos[:7]`: the aircraft position (m, world) and unit quaternion (wxyz) after each step.

Everything else in the package may be edited. Keep these calls working with the same signatures and meanings; the evaluation reads the pose only between 20-step blocks.

## Submission check

```sh
public-check
```

It checks /work/submission/sim exactly as caesrbench-submit does: structure, file types, size and Python syntax. Nothing is imported or run, and no accuracy is reported.

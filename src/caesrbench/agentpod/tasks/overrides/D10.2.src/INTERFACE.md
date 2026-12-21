# Interface — D10.2

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands.

## Local replay

```sh
python -m caesrbench.tasks.d10_2_sweeper_v5.cli replay --sequence s01 --output /work/local-replay --render-every 25
```

## Working on your copy

```sh
mkdir -p /work/submission && cp -r /public/caesrbench/tasks/d10_2_sweeper_v5 /work/submission/sim
```

The evaluation imports `/work/submission/sim` as a package by itself, the same way as this example (use it to run your copy locally):

```python
import importlib, importlib.util, sys
pkg = '/work/submission/sim'
spec = importlib.util.spec_from_file_location('mysim', pkg + '/__init__.py', submodule_search_locations=[pkg])
mod = importlib.util.module_from_spec(spec); sys.modules['mysim'] = mod; spec.loader.exec_module(mod)
world = importlib.import_module('mysim.world')
w = world.World('s01')
w.step([3.0, 3.0, 11.0])
print(w.data.xpos[w.model.body('brush').id])
w.close()
```

Frozen calls (keep their signatures): `world.World(sequence)` for `"s01"`, `"s02"`, `"s03"`; `World.step(action)`; `World.model` / `World.data` with the bodies `brush` and `object_A` .. `object_J`; `World.close()`. Everything else may be edited.

## Actuation and timing

Commands are left wheel, right wheel, brush angular-speed targets in rad/s,
bounded by ±[5,5,20]. Positive equal wheels move along body +x; unequal wheels
turn; negative equal wheels reverse. World-sideways motion requires turning,
not a direct lateral force. Coordinate convention is right-handed, world +z up.
All motor commands act through finite torques and lag, never direct
velocity assignments.
Commands need not equal realized speeds. Full equations are in `world.py`.
MuJoCo 3.3.2, implicitfast, 1 ms physics step; 20 ms control/sample interval.

Only target RGB is provided: no target depth, masks, poses, camera-world paths,
forces, contact labels or numeric trajectories. Own local hypothetical states
are freely inspectable. Local experiments and model fitting are permitted.

## Reset and local state

`World.reset()` restores the fixed initial state and controller integral;
`rewind(n)` restores completed control steps, motor, solver and PI state.
None refunds the fixed deadline. Observation is
paused; execute returns only the final actual observation. The outer runner
must enforce the trusted deadline; this SDK clock alone is not an isolation boundary.

## Replay options

The replay CLI accepts --actions /work/actions.npz (an actions array of shape N×3). Omit --render-every for physics-only diagnostics. Local observe uses the supplied GPU renderer.

## Checking the package

```sh
public-check
```

It checks `/work/submission/sim` exactly as caesrbench-submit does (structure, file types, Python syntax). It does not run the simulator or report accuracy.

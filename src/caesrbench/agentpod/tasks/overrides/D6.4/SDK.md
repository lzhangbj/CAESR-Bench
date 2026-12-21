# Optional mechanics support and submission example

```python
import sys,json,numpy as np
sys.path.insert(0,'/public')
from support import simulate
# material=YourMaterial()
# result=simulate(material,json.load(open(control_path)))
# np.savez_compressed(output_path,time=result['time'],disp=result['disp'])
```

The material object defines:
- reset(section_scale, initial_stiffness): initialize48 independent rotational
  components. scale(48,) gives known relative section strength scaling, not an
  absolute strength. initial_stiffness is the known common initial slope(Nm/rad).
  Component order: story1..3, corner0..3, lower/uppercolumnend, worldX/worldYrotation.
- trial(theta): return moment(48,)Nm and tangent(48,)Nm/rad at trial rotation(rad).
  Always compute from the last committed history. Newton may call trial repeatedly
  with non-monotonic trial guesses; these are not physical loading reversals.
- commit(): accept the most recent trial state exactly once for a converged step.
- revert(): discard uncommitted trial state without changing committed history.

You own arbitrary latent state; no private representation is imposed. Initial
rotational strain is zero. Initial stiffness is public; subsequent backbone,
unloading/reloading and condition evolution must be inferred. No target engine
or hidden material implementation is installed. Support uses5ms Newmark integration
and saves at50ms. Default simulate call resolves mechanics.npz alongside support.py.
Copies of support.py require an explicit mechanics='/public/mechanics.npz' argument.

mechanics.npz contains M,C and K(excluding nonlinear springs), H(strain map),
B(nodal output map), G/Z(P–delta geometry), inertial load map, coordinates,
nodes, members,floors, u0 and known scales. These are working known mechanics,
not blank stubs. ControlsJSON fields are time_s and acceleration_xy.

For an engineering smoke test only, a material with moment=k*theta and tangent=k
is valid input. It will not reproduce the observed history response. No complete
solution or example target evolution is supplied. Inspect videos with ffmpeg and
your own image viewing, or run python3 /public/track_video.py DEMO_DIR OUT.npz.

Time limits for new runs: 3600 seconds total development, including model calls, tools and finalization; development tools and finalization may use the original remaining deadline; no separate per-tool or packaging quota. Frozen evaluation execution has 1200 seconds per case; subsequent independent scoring has 600 seconds per case. No additional model-request-count or cumulative-model-time cap applies. See `budget.json`.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.

# Development commands

Compile your contact layer (typically tens of seconds):

```
python /public/sdk/compile_plugin.py /work/submission/contact.cu /work/build
```

Run a short prefix with your own friction estimate (replace VALUE):

```
python /public/sdk/simulate.py --root /work/short --case D2_box_diagonal --plugin /work/build/candidate.so --friction VALUE --state stateless --duration .8
```

Short durations .04, .2 and .8 retain the fixed timestep, mesh and physics.
Default duration is 6 seconds. Use a fresh output root for each run. A short
trajectory cannot pass final scoring. Other cases are D3_cylinder_arc and
D4_ellipsoid_zigzag. For stateful code select --state stateful. Failure diagnostics
include the failed step and accepted lifecycle; no author fallback is used.

The six public demonstrations are /public/demos/<case>/oblique.mp4 and top.mp4.
Camera calibration and the material-fixed marker description are alongside them.
Use ffmpeg to extract frames into /work, then your own image viewing to view them:

```
ffmpeg -i /public/demos/D2_box_diagonal/top.mp4 -vf 'select=eq(n\,20)' -frames:v 1 /work/demo.png
```

Geometry/code: /public/sdk/design.py, /public/sdk/resets, /public/sdk/include.
Input material IDs are default=0, cloth=1, body=2, table=3. Each callback's table
contains the public contact stiffness kappa, the sentinel WB_WITHHELD = -1.0e30 for every withheld mu, and the
friction value YOU supplied to the driver for cloth–body mu. The following quantities are intentionally withheld: the friction coefficients of cloth–table, object–table, cloth–object and cloth self-contact. Where they would appear in files, the string "<withheld>" stands in their place; where the interface must pass a number to your plugin, the sentinel WB_WITHHELD = -1.0e30 is passed instead: in `contact_tabular` exactly -1.0e30 arrives as mu for the cloth–table, object–table and cloth self-contact pairs, and the cloth–object (cloth–body) entry carries the `friction` number from your own params.json — your estimate, not the true value (the table holds one entry per material pair; nothing is summed, multiplied or averaged). In this numeric interface a value whose absolute value is at least 1e29 (`WB_IS_WITHHELD(x)` in sdk/include/plugin_abi.h) is not a physical value; it marks that the quantity is withheld. Neither placeholder is a physical value; they only mark that the quantity is hidden. Determine these quantities yourself from the demonstrations and put your own values in your plugin (compiled constants or params.json). Using a placeholder as if it were a value is an error. The contact stiffness stays public (`contact_stiffness` in sdk/design.py): the fixed solver library reads it from `contact_tabular` for its own use (a negative value makes it substitute its own adaptive stiffness), so it is a property of the fixed component, not a withheld quantity. CUDA compiler is pinned to 12.9.86.

Energy callbacks write incrementally scaled energy (including dt²). Assembly
callbacks write local gradients and sparse Hessian blocks, respecting
`gradient_only`; the generic solver assembles global contributions. Keep default
CUDA stream ordering and do not retain borrowed trial views. Stateless code can
use previous-position buffers. Stateful code must keep committed history immutable
during trial evaluations and promote it only on commit.

Public checks validate submission files, not private trajectory correctness.
Write contact.cu, params.json and summary.md under /work/submission, then run
`caesrbench-submit`; it also builds contact.cu with the compile command above (into a fresh
temporary directory) and refuses the submission when the build fails. Build output may live
under /work/build; final scoring rebuilds your source. Keep temporary render, compiler and output files outside submission.

For every one of the six demonstrations read demos/<demo_id>/case.json. Its native_shape_id is one of the three SDK shapes; pass its explicit controls.json to sdk/simulate.py --case <native_shape_id> --control /public/demos/<demo_id>/controls.json. A second demo ID is not an additional SDK shape.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. The compiler subprocess has a 600-second ceiling. Public gate compile and rollout share one 1200-second scope, including wrapper overhead; rollout receives only its remaining time. Retries never renew that scope. After the public validity gate passes, the same fixed plugin serves all twelve serial probes. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.

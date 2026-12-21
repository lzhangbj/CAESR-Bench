# D4.1 — executable interface

The `free-displacement-v1` protocol uses stdin/stdout JSONL. Each request has
`request_id`, `method` and `payload`; echo the exact request ID (including type)
in the reply with `status: "ok"` and `output`. Send diagnostics to stderr.

## Initialization and state ownership

`init` supplies `public_root`, `case_root`, `protocol`, `initial_state`,
`controls` (the case-relative `control.json` path), and `output_times_s`.
`initial_state` contains full boundary `positions` and `velocities` (N×3),
`fixed_indices` and `free_indices`. Indices refer to the public boundary ordering.
The current cases start at the same rest geometry with zero velocity; fixed sites
are the sites with initial z < 1e-9 m. N = 9,883, with 183 fixed and 9,700 free sites.
Use these supplied values to reset all internal state; return `{"time_s": 0}`.
The evaluator records this exact initial frame itself. It does not request an
initial `export_state`, and the initial frame earns no score.

`advance` receives `dt_s`; advance continuously and acknowledge the new `time_s`.
`export_state` must not advance time. Return only `time_s`, `displacements` and
`velocities`: the latter two are F×3 finite numeric arrays in the supplied
`free_indices` order. Displacement is relative to the supplied initial position,
in metres; velocity is metres per second. Coordinates are world-space, Z-up.
The evaluator reconstructs full positions as initial positions + displacement,
and fills fixed sites with initial coordinates and zero velocity. Free-point
prediction errors are not corrected. Use full floating-point precision.

Required samples are t = 0, 0.04, …, 4 s: 100 future exports plus the framework's
initial frame. Timestamp absolute tolerance is 1e-6 s inclusive. Shape, index
order, finite values and protocol validity are required. The existing 100 m
absolute-coordinate and 1e6 m/s velocity-component guards reject catastrophic divergence. Missing/invalid
future output invalidates the case. Public self-tests use this same capture driver.

The reference simulator's numerical settings are not given. The following quantities are intentionally withheld: the reference simulator's time integrator, its internal step size, its solver tolerances (relative and absolute), its iteration and line-search limits and its solver history length (every entry of numerical.json; reference_integrator and reference_dt_s in evaluation.json; secondary_integrator in scene.json). Where they would appear in the files, the string "<withheld>" stands in their place. It is not a physical value; it only marks that the quantity is hidden. Choose your own numerical method and settings and reproduce the demonstrated response at the required output times. Using a placeholder as if it were a value is an error. The optional generic solver support (`sdk.serve` and `generic_solver.py`) is a tool, not a description of the reference simulator: it runs with its own default step and solver settings, which `sdk.serve` reads from `numerical_support.json`; you may change them or use another solver.
Internal mesh resolution is your
choice. Alternative solvers/steps are allowed; required output times are unchanged.
No hidden material values or future numerical reference states are supplied.

## Submission and output handling

Submit `submission.json`, executable files/assets and `summary.md` under
`/work/submission`, at most **5 GiB**. Paths cannot escape this directory; linked
files and path traversal are rejected. A minimal manifest is:

```json
{"schema_version":"1.0","command":["/opt/python/bin/python","/submission/main.py"]}
```

The optional `sdk.serve(make_model)` retains the generic model callback interface,
and converts its full boundary positions/velocities to the wire representation.
It contains no target physical model. Direct implementations may use JSON's
standard full-precision float serialization. Output is numeric arrays, not paths.

There is no independent JSON-message or 64 MiB trajectory quota. Responses are
spooled to temporary storage and parsed within the Pod's overall RAM allowance;
all writable scratch/output counts toward 50 GiB. Avoid unnecessary JSON padding.
Stderr is continuously drained; only its first 8 KiB is retained in the execution
summary, with `stderr_truncated` indicating truncation. Large logs do not alone
invalidate a simulation. NPZ readers reject unsafe/invalid array encodings but
have no separate 32-member or 64 MiB expanded-size quota.

## Public self-test

No `c2-public-test` executable exists in this session. To self-test, run your own program
against a public demo under /public (protocol as described in this document) and check what it
wrote with `python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]`; this reports
output validity only and never exposes reference accuracy. Self-tests share the one development
deadline. `python3 /public/c2_tools.py package-check` only checks submission packaging.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.

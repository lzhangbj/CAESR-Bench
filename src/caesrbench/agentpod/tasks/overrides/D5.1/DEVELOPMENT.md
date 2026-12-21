# D5.1 — development and resources

| Stage | CPU cores | RAM GiB | GPUs | Writable storage GiB | Active time |
| --- | ---: | ---: | ---: | ---: | --- |
| Agent development | 16 | 32 | 1 | 50 | 60 min |
| Submission simulation / case | 16 | 32 | 1 | 50 | 30 min |
| Private scoring / case | 16 | 32 | 0 | 50 | 10 min |

Submission size limit: 5 GiB. GPU model is fixed by the runtime; count is sufficient.
Readiness and qualification status are recorded in the reviewer README; these budgets are the implemented profile.
No extra build stage: compile during development or include startup cost in simulation.
All three stages execute in allocated cluster Pods. Queue/setup time is recorded
separately from active budgets. Output, scratch files and retained logs share the 50 GiB writable storage allowance. There is no independent small message or capture quota. Storage is enforced by monitoring and eviction, not a hard filesystem quota.

The agent controls its development workflow: inspect videos/assets, write code,
compile, train permitted models, test numerical ideas and profile performance.
Prefer GPU for suitable work, but CPU/hybrid remains allowed. No required solver,
mesh, fitting algorithm or experiment sequence. All helper/child-process work is
charged to the same allocation. Use only the frozen submission at evaluation;
temporary development files/caches do not transfer.

Network is disabled. Generic curated libraries are allowed; complete reference
engines, task-specific solved implementations, private source and test responses
are unavailable. Public self-tests may render the submission's own predictions
and report interface/runtime diagnostics, but not ground-truth numeric errors.
The agent may compare its own rendering to public video with its own tools.

Task-specific array counts, state persistence, storage/capture limits, output
schedules and control interpolation are fixed in the [interface](SDK.md).

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 2. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.

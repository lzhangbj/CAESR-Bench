# D5.4 bounded challenge pilot (P5)

Completed campaign: `artifacts/d5_4/challenge_20261022_r1`.
[Protocol](../../doc/release/task_spec/D5.4/P5_PROTOCOL.md) ·
[Results](../../doc/release/task_spec/D5.4/P5_RESULTS.md)

| Script | Purpose |
|---|---|
| `prepare.py` | Freeze two unloaded-authored controls, numerical gates and the host-only evaluation bundle |
| `launch.py` | Launch three independent contexts with recorded sources and disjoint CPU affinities |
| `pilot.py` | Explicit claude-local / claude-opus-5-5 route, allowlisted tools, budgeted development and frozen validation |
| `analyze.py` | Aggregate all attempts, development runs, final scores and time-window errors |
| `plot_errors.py` | Render the public-safe aggregate surface-error figure |

P5 is complete; maintenance does not launch more model calls. Completed roots
are protected from launch/preparation reuse. A separately authorized campaign
must select **both** `D54_CHALLENGE_ROOT` and `D54_CHALLENGE_PRIVATE_ROOT` with new
paths, define fresh controls and protocol, and retain the explicit model route.
The existing V1/V2 controls are used evidence, not fresh official tests; setting
a new directory alone does not make them unseen.

Model/provider logs, submitted programs and raw validation answers stay private.
Publish only reviewed aggregates and allowlisted observations to the existing
Site. The completed report and source hashes retain their original identities;
one-off report/document patchers have been retired. No D5.1 comparison or P6
production qualification is active.

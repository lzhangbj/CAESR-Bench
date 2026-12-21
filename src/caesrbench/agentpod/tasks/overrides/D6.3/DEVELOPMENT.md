# Development operations

Use the public scripts in /public (`python3 /public/c2_tools.py package-check|run-demo|output-check`, `python3 /public/self_check.py --task D6.3`), `caesrbench-time` and `caesrbench-submit`.
The complete submission directory is at most 5 GiB unfolded, with arbitrary regular auxiliary files and no file-count or source-size cap. Keep generated outputs/cache in /work outside the submission directory. Checks do not submit or establish accuracy. Formal development is 3600 seconds; an explicitly selected diagnostic is at most 900 seconds. Every action uses the original deadline.

Development has no cumulative token, request or public-demo count quota. Single-response limits are owned by the common model adapter. Commands run in an ordinary terminal; all time counts against the one deadline. Final checks and byte freezing consume that same deadline. `caesrbench-submit` is the explicit acceptance event; `caesrbench-finish` only ends the session and is not a submission. A failed check can be repaired.
Final submission runs finite ABI/state startup only, not the full 901-frame rollout. Run a public demo or contract_check.py --full-rollout for the full trajectory.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.

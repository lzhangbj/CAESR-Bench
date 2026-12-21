# Development operations

Read contract.json, TASK.md and the listed ABI documents.

Use the public scripts below, `caesrbench-time` and `caesrbench-submit`. Package checks do not execute a solution or establish accuracy. The submission is a complete self-contained directory, at most 5 GiB unfolded, without a file-count, extension or source-file limit. Put writable caches and outputs in /work outside the accepted read-only submission. Formal development is 3600 seconds; an explicit diagnostic is at most 900 seconds.

- package_check: `python3 /public/c2_tools.py package-check /work/submission`
- output_check: `python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]`
- preview: `python3 /public/c2_tools.py preview PATH --output /work/preview.json [--input PUBLIC_REQUEST]`
- public_run: no `c2-public-test` command exists in this session; run your own program on the public demo inputs under /public and validate the result with output_check
- feedback: `Own output validity/summary only; no hidden accuracy scores`

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.

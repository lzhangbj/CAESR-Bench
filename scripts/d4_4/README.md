# D4.4 current entry

Use `python scripts/d4_4/current.py check` for model-free package/controller/submission integrity checks. Add `--full-runtime` to hash the runtime and driver files. The authoritative selector is `doc/release/task_spec/D4.4/CURRENT.json`; there is no fallback to an older package.

For a separately requested pilot: `python scripts/d4_4/current.py pilot --execute --run-name NEW_UNIQUE_NAME`. This dispatches to the frozen `scripts/d4_4_pilot_v1/pilot.py` with explicit claude-local / claude-opus-5-5. It does not update the original attempt or silently retry.

`assets/appearance.json` and the SPlisHSPlasH license are retained because current D4.4/D5.5 media tools use them. The old rotor/open-basin controllers and SDK were removed. See [the task specification](../../doc/release/task_spec/D4.4/README.md).

# D6.2 current implementation

One maintained implementation of the fixed-discrete material-history task.
The [task documentation](../../doc/release/task_spec/D6.2/README.md) is authoritative.
See [implementation](../../doc/release/task_spec/D6.2/README.md) for the code map
and [handoff](../../doc/release/task_spec/D6.2/README.md) for runnable commands.

- `public/`: exact frozen SDK sources; the released copies drive actual rollouts.
- `private/`: reference law, maintainer-only; never publish as agent input.
- `media/`: current scene and clean three-view rendering pipeline.
- `pilot.py`, `evaluate.py`: bounded learning and frozen-submission evaluation.
- `common.py`: immutable release and current-code integrity checks.

Default pilot invocation makes no model calls. Explicit live calls use
`claude-local / claude-opus-5-5`. New rendering uses the exact Blender 4.5.3 LTS
launcher. Old candidate pipelines have been removed; original sealed source is
retained inside the release's `source_snapshot/` for audit, not as active code.

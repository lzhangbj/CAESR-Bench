# D5.4 implementation

Current physics: r3, 0.25 ms; P4 runtime and P5 bounded pilot complete.
[Task spec](../../../../doc/release/task_spec/D5.4/README.md) ·
[Maintainer commands](../../../../doc/implementation/tasks/D5.4.md) ·
[Public contract](TASK.md)

## Module boundary

| Files | Visibility and responsibility |
|---|---|
| `sdk.py`, `runner.py`, `validation.py`, `solution_template.py`, `zero_interactions.py`, `TASK.md` | Public interface, output contract, scaffold and deliberately incorrect baseline |
| `kernel.py`, `service.py` | Host-only contact-disabled components and bounded RPC |
| `pilot.py`, `pilot_session.py` | Host-only isolated execution and coding-agent tool surface |
| `scoring.py`, `evaluate.py` | Host-only corresponding-surface scoring |
| `reference.py`, `witness.py` | Host-only full reference and original-contact reconnection checks; never ship to the agent |

`TASK.md` is the single maintained agent contract. Packaging copies it; do not
maintain a second prompt in scripts. Completed artifact bundles retain their
exact original contracts and manifests as evidence.

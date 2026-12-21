# D4.3 maintained implementation

Current task: four RGB demos, 12 ordinary + 12 challenging cases, batch NPZ output.
See [contract](../../../../doc/release/task_spec/D4.3/PILOT_CONTRACT.md) and
[workflow](../../../../scripts/d4_3_pilot/README.md).

| Module | Responsibility |
| --- | --- |
| `protocol.py` | Standalone numeric NPZ validation and current phase/tail scoring; copied into the public and scoring sandboxes. |
| `config.py`, `corpus.py` | Current case identities, numerical settings, material grid and smooth controls. |
| `coordinates.py`, `contact_support.py`, `contact_example.py` | Public known support only; never task coefficients, mesh or reset. |
| `geometry.py` | Private sampled triangle/area/edge diagnostic. |
| `reference.py` | Maintainer-only native simulator with current tightened defaults; never public. |
| `session.py` | Bounded inert submission validation and current guide. |
| `runtime_build.py` | Verified offline runtime snapshot materialization, not host discovery. |
| `cluster_backend.py`, `cluster_tools.py` | Shared execution/transfer/file/image tools used by C2 and other task families. Retain their import paths. |
| `cluster_preview.py` | Shared media adapter retained with `scripts/d4_3/render_blender.py`; not a current D4.3 agent preview API. |

Current D4.3 uses `scripts/d4_3_pilot/`. Generic execution/media adapters remain for other tasks. Data and rebuild assets live in `artifacts/d4_3/current/`. Any new source requires fresh hosted admission before a pilot; local checks do not issue that admission.

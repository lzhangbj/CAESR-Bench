"""D5 profiles for the shared C2 submission, lifecycle and metric envelope."""
from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES
VERSION='d5-interface-v2'
PROFILES={
'D5.1':dict(kind='jsonl',title='Rigid-body interactions',quaternion='XYZW',origin='body pose origin defined by scene.json',frames=150,hz=30,
 known='Body geometry, mass/inertia, gravity/free motion, reset and kinematic controls; elementary geometric queries.',
 agent='Contact construction and release, modes/history, reciprocal forces/moments and joint response; equivalent complete simulators are allowed.',
 state='init resets the case; advance commits forward time; export_state is read-only. Evaluator supplies exact t=0. No general rollback/checkpoint guarantee.',
 tools='Isolated terminal, files and image tools; c2-public-test DEMO_ID executes your simulator with public inputs. Public accuracy is unavailable.',
 run='c2-public-test DEMO_ID',units='256 corresponding points per responsive body; fixed sample identity and whole-body symmetries',
 temporal='phase-weighted mean distance: 5% conditioning, 95% split equally over later control intervals',scale='5 mm',
 weight='Equal point weights; ceil(N*f) lower tail, stable object-ID/sample order; 12 equal-weight core cases; ordinary/challenge groups each contain six.',legacy='Equivalent at the primary 25% tail; adds whole mean and auxiliary tails.',max_bytes=MAX_SUBMISSION_BYTES,summary=True),
'D5.2':dict(kind='cuda_plugin',title='Cloth/object contact and transport',quaternion='world/native transforms defined by SDK',origin='world material-point positions',frames=151,hz=25,
 known='Fixed components, meshes, timestep and joint solver. Borrowed CUDA views/default stream and gradient/Hessian layouts are prescribed.',
 agent='Complete contact layer: simplex/point-plane normal and friction terms, reciprocal contributions, accepted-step history and SPD handling; cloth-body friction is hidden.',
 state='Declare stateless/stateful in params.json. Stateful reset/begin/commit/rollback follows SDK; commit history only on accepted steps. Native in-process code has no memory-isolation rollback.',
 tools='Shared isolated terminal/files/images. Compile with sdk/compile_plugin.py, execute sdk/simulate.py. No private accuracy feedback.',
 run='python /public/sdk/compile_plugin.py /work/submission/contact.cu /work/build; then use sdk/simulate.py as in DEVELOPMENT.md',
 units='Ungrasped cloth points and surface body vertices, excluding t=0 and internal nodes',temporal='mean future distance per point',scale='10 mm',
 weight='Cloth/body each 50%; equal points within each group; exact weighted tail with fractional boundary.',
 legacy='Keep equal-group mean <=10 mm and both P95 <=30 mm for all twelve core probes. Before private evaluation the public D2_box_diagonal demo must produce valid output (no accuracy threshold). If that public validity gate fails, all twelve private cases are not executed and each counts as zero; infrastructure failures remain incomplete instead.',max_bytes=MAX_SUBMISSION_BYTES,summary=True),
'D5.3':dict(kind='batch',title='Chain engagement and passive tensioning',quaternion='not applicable; unwrapped planar angles',origin='world planar (x,z), SI; angle +x toward +z',frames=385,hz=48,
 known='Fixed planar flexible connections, inertia, braking, linear control interpolation, complete conditioning initial state and optional Numba support.',
 agent='Roller-wheel interactions and reciprocal chain translation, roller rotation, shaft torque and idler translation. Optional contact_fn is not the only accepted implementation.',
 state='Each batch is a fresh process. Baseline callback is stateless; stateful alternatives must reset/serialize explicitly. Concatenated segments drop repeated initial frames.',
 tools='CPU-only isolated terminal, files/images and public structure check. Historical exposure and newly authored controls are recorded separately; this is not a newly sealed blind benchmark.',
 run='python3 /work/submission/main.py --initial INITIAL_NPZ --controls CONTROLS_JSON --output /work/prediction.npz',
 units='58 material chain nodes, input/output shaft markers (radius .13 m), idler center',
 temporal='per-unit maximum RMS across whole future trajectory, control-event +/-0.25 s windows and all 0.5 s rolling windows',scale='chain/shaft/shaft/idler: 5/4/4/2 mm',
 weight='Four groups each 25%; equal chain-node weights; exact weighted tail with fractional boundary.',
 legacy='Keep original full/event/rolling diagnostics, severity<=1 pass and geometry gate; old max-group squared curve is reported separately.',max_bytes=MAX_SUBMISSION_BYTES,summary=True),
'D5.4':dict(kind='component_service',title='Quadruped towing a passive cart',quaternion='WXYZ',origin='MuJoCo free-root origins; fixed atlas/world transforms',frames=121,hz=20,
 known='Component service geometry/point_jacobian/smooth_dynamics/step, contact-disabled response, internal constraints and necessary qacc_warmstart.',
 agent='Foot/wheel-ground contacts, slack/taut hitch switching, reciprocal hitch forces/moments and synchronized external forces. No complete contact resolver/native simulator is exposed.',
 state='Fresh service/process per case; support state and warm-start are environment-owned. Use the allowlisted Unix-socket API; no generic rollback is promised.',
 tools='Restricted Python package with solution.py and arbitrary package-local helpers/data; no shell/subprocesses, one process/thread, 500000 support calls per physical rollout and existing request size/time bounds; 64 MiB scratch is separate from the read-only 5 GiB submission. read_public reads delivered PNG frames. Existing public-development numerical feedback is preserved; private cases gain no feedback.',
 run='Use the existing development run tool with solution.py implementing rollout(task, support).',
 units='5248 fixed surface points; wheel spin quotiented by axisymmetry; qvel validity-only; t=0 excluded',
 temporal='future RMS distance per surface point',scale='10 mm',
 weight='Body/feet/cart/wheels each 25%; existing part balance and area weights within groups; exact weighted tail.',
 legacy='Keep four group RMS and old exponential group mean. New per-point rational tail differs from mapping the group RMS.',max_bytes=MAX_SUBMISSION_BYTES,summary=False),
'D5.5':dict(kind='fluid_contact_plugin',title='Fluid/floating-body reciprocal coupling',quaternion='XYZW',origin='Raw mesh origins are converted to scoring centers of mass; own raw previews retain mesh origins',frames=201,hz=20,
 known='Public water-internal and wall/piston support, geometry/reset/controls; public SDK source may be reused or overridden.',
 agent='Fluid/free-body reciprocal coupling and native rigid contact; Taichi sample/divergence/pressure/operator/viscosity/reaction callbacks and contact cache ABI.',
 state='New instance per case. Preserve warm-start and factor/reduction order; trial versus final reaction accumulation follows SDK. Fixed-iteration failures terminate; no generic rejected-step rollback.',
 tools='terminal accepts only run_demo PUBLIC_DEMO_ID [duration]; use the delivered public demo inventory; write submission or /work/memory notes; whole PNG inspection. Deadline-only development includes queue, compilation and tools; no request/demo count cap. No reference scores.',
 run='terminal argv: ["run_demo", "demo_surge", "0.05"] (choose up to 10 s explicitly)',
 units='Fixed body surface points plus 20 fixed x regions on each 80/160 mm deposited volume/velocity grid; no particle-ID matching',
 temporal='mean future raw errors before any clipping or curve; t=0 validated but excluded',scale='body 0.1 m; relative-volume 1; velocity 1 m/s',
 weight='Body/volume/velocity 50/25/25; bodies equal, grids equal, fixed regions equal; exact weighted tail.',
 legacy='v0.3 reference-only velocity denominators retained; false motion contributes nonnegative error. Report old per-frame clipped linear score separately.',max_bytes=MAX_SUBMISSION_BYTES,summary=False),
}


def metric_contract(task):
    p=PROFILES[task]
    return dict(metric_version='c2-observable-v1:'+task,core='c2-observable-v1',units=p['units'],
                temporal_operator=p['temporal'],scales=p['scale'],weights=p['weight'],
                curve='100/(1+error/scale)',primary_tail=.25,report_tails=[.1,.25,.5,1.],
                legacy=p['legacy'],invalid='whole case zero; trusted-reference/infrastructure failure has no complete overall',
                comparability='Shared score convention, not equal task difficulty; no scale fitted to pilot scores')


def make_contract(task,stages,cases):
    p=PROFILES[task]
    kind={'jsonl':'command','batch':'command'}.get(p['kind'],p['kind'])
    policy=dict(kind=kind,max_bytes=MAX_SUBMISSION_BYTES,require_summary=p['summary'])
    if task=='D5.1':policy['schema_version']='1.0'
    if task=='D5.2':policy.update(required_files=['contact.cu','params.json','summary.md'])
    if task=='D5.4':policy.update(required_files=['solution.py'])
    if task=='D5.5':policy.update(required_files=['fluid.py','contact.cpp'])
    import copy
    stages=copy.deepcopy(stages)
    if task=='D5.4':
        for key in ('max_model_calls','max_output_tokens_per_response','max_total_output_tokens','max_development_runs'):
            stages.get('development',{}).pop(key,None)
        for stage in stages.values():
            stage['storage_scope']='64 MiB writable rollout scratch; excludes the read-only submitted package (up to 5 GiB)'
            if 'support_calls' in stage:stage['support_calls_scope']='per physical rollout, not a cumulative development quota'
    native=dict(schema='c2-public-contract-1',task_id=task,task_version=VERSION,interface_profile=p['kind'],
                submission=dict(check_policy=policy,explicit_submit_required=True,check_is_submission=False),
                responsibilities=dict(provided=p['known'],agent=p['agent']),units_and_coordinates=dict(quaternion=p['quaternion'],origin=p['origin'],units='SI'),
                output_schema=dict(frames=p['frames'],output_hz=p['hz'],details='TASK_DETAILS.md'),
                state_lifecycle=p['state'],tools=dict(capabilities=p['tools'],public_run=p['run']),
                stages=stages,metric=metric_contract(task),evaluation_case_count=len(cases),
                lifecycle=dict(development_seconds=6000,finalization_inside_budget=True,network=False,
                               acceptance='freeze same checked files; no post-submit mutation; does not establish accuracy'))
    from caesrbench.tasks.c2_common.interface import normalize_contract
    return normalize_contract(native)


def instruction(c):
    p=PROFILES[c['task_id']]
    from caesrbench.tasks.c2_common.interface import instruction as common_instruction
    return common_instruction(c)+f'''# {c['task_id']} — {p['title']}

## 1. Objective
Predict the coupled response under supplied controls. Read TASK_DETAILS.md for the full physical/interface specification. Current scoring is defined exclusively by METRIC.md and metric.json; older scoring descriptions in TASK_DETAILS.md are historical comparisons.

## 2. Inputs and required reading
Read TASK_DETAILS.md, available SDK/interface/DEVELOPMENT files, contract.json, observations.json and METRIC.md. Use only the supplied public observations, controls, geometry and reset; no private reference trajectories or parameters.
Coordinates: {p['origin']}. Quaternion: {p['quaternion']}. Output: {p['frames']} frames, {p['hz']} Hz; prescribed observation playback and physical time remain as in source metadata.

## 3. Responsibilities
| Provided | Agent responsibility |
| --- | --- |
| {p['known']} | {p['agent']} |
{p['state']}

## 4. Minimal example and public execution
Use the existing SDK/starter examples in TASK_DETAILS.md; these illustrate the interface, not a correct interaction law.
{p['run']}

## 5. Self-check and preview
{c.get('tools',{}).get('capabilities',p['tools'])}
Delivered `c2_tools.py` supports inspect, package-check and output-check. On shell-enabled tasks use `python /public/c2_tools.py package-check /work/submission`; output-check requires --input with the public request for D5.1. Restricted tools expose only the operations listed above; the file is not permission to invoke a shell. Reports distinguish checked/not-checked; structure checks never score accuracy. Own output summaries/previews are not submission.

## 6. Submission
Use explicit submit in the controller (finish is a compatible alias on the restricted component service). Keep the task-specific entrypoint and files; limits and required files are in contract.json. The controller freezes checked bytes, verifies them again before execution, and starts each evaluation in a fresh process. Saving/checkpoint/checking is not submit. Acceptance ends development and does not imply accuracy.

## 7. Budget and process lifetime
Development is 6000 active seconds, including reasoning, compilation, public tests and finalization; model calls, accumulated tokens and public test counts are telemetry only, not stopping quotas; get_time reports the same fixed deadline. Actual stage limits are in contract.json. No network. Queuing is included for D5.5 deadline-only development; other controllers keep their declared phase accounting. Persistent work survives calls; background survival and /tmp behavior follow the declared native controller, not a new generic guarantee. Submissions contain every required non-runtime file.

## 8. Evaluation and feedback
{p['units']}. Temporal reduction: {p['temporal']}. Scales: {p['scale']}.
Map each aggregated normalized error r to 100/(1+r); primary score is the worst 25%, with whole mean and 10/50/100% reports. {c['metric']['weights']}
{p['legacy']}
Invalid output is a zero case in the fixed denominator. Broken references, environment or collection failures prevent a complete overall. No extra private accuracy feedback is provided. Equal scores across tasks do not imply equal difficulty.
'''

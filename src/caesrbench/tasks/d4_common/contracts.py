"""Task-specific semantics for the shared C2 delivery envelope (not new physics)."""
PROFILES = {
 'D4.1': dict(title='Plant response modeling',kind='jsonl',demos=8,cases=24,frames=101,seconds=4,hz=25,
   coordinates='World Z-up, metres and seconds; fixed public boundary ordering; free displacement relative to supplied reset.',
   known='External geometry, rest state and fixed supports, prescribed force controls, calibrated RGB cameras.',
   unknown='Internal discretization, material/mass law and response model; no hidden coefficients or numeric demo trajectories.',
   state='init resets all state; advance accepts dt; export_state is a read-only query. Generic rollback/checkpoint is not provided.',
   required=['TASK_DETAILS.md','SDK.md','LAWS.md','EVALUATION.md','challenge_envelope.json'],selftest='c2-public-test DEMO_ID',
   output='prediction_states.npz'),
 'D4.2': dict(title='Thermo-pneumatic platform',kind='batch',demos=4,cases=8,frames=151,seconds=6,hz=25,
   coordinates='Metres, pascals and seconds; world-frame platform pose; quaternion XYZW. Pressure demos use their supplied 100 Hz timestamps.',
   known='Structure, topology, reset, controls, calibrated RGB and three reservoir pressure observations.',
   unknown='Flow, heat and damping dynamics; numeric platform response and hidden parameters are private.',
   state='Each batch starts from its specified initial state in a fresh process. No commit/rollback API.',
   required=['TASK_DETAILS.md','INPUT_CONTRACT.md','evaluation_spec.json'],selftest='c2-public-test DEMO_ID',
   output='prediction.npz'),
 'D4.3': dict(title='Two-point cloth manipulation',kind='python_batch',demos=4,cases=24,frames=201,seconds=8,hz=25,
   coordinates='Public coordinates are Z-up metres; native coordinates require coordinates.py conversion. Output grid is 289 material points, not the private mesh.',
   known='Two attachment controls, generic contact support, calibrated RGB and material sample coordinates.',
   unknown='Rest/reset shape inferred from images, cloth response and internal discretization; private mesh and numeric reset are not supplied.',
   state='Independent batch trajectory; initial pose is predicted and scored. No trial/commit/rollback API.',
   required=['TASK_DETAILS.md','protocol.py','coordinates.py','contact_support.py'],selftest='python3 /work/submission/main.py --input /public/demos/D1_common/input.npz --output /work/prediction.npz',
   output='prediction.npz'),
 'D4.4': dict(title='Dual-piston water tank',kind='batch',demos=5,cases=4,frames=193,seconds=8,hz=24,
   coordinates='World coordinates in metres; volume weights in cubic metres; analytic piston controls in seconds. No particle correspondence.',
   known='Exact initial volume samples/zero velocities, geometry, numerical convention, controls and calibrated RGB.',
   unknown='A solver reproducing observed liquid response; future particles and private solver are not public.',
   state='Independent batch trajectory; exact initial water amount must be represented. No rollback or particle identity API.',
   required=['TASK_DETAILS.md','SDK.md','numerical.json'],selftest='python3 main.py --input /public/example_input.json --output /work/demo_output',
   output='output directory'),
 'D4.5': dict(title='Multi-gyro rigid-body modeling',kind='batch',demos=6,cases=12,frames=241,seconds=8,hz=30,
   coordinates='Metres and seconds; quaternion WXYZ; seven body origins in the supplied assembly convention.',
   known='Public assembly/geometry, kinematics, initial coordinates, torque controls and calibrated RGB.',
   unknown='Rigid-body inertias/mass model and resulting coupled response; no hidden parameter recovery score.',
   state='Independent batch trajectory, fixed public initial pose checked. No commit/rollback API.',
   required=['TASK_DETAILS.md','SDK.md','METRIC_SPEC.md'],selftest='c2-public-test DEMO_ID',
   output='prediction.npz'),
}


TAIL_UNITS = {'D4.1':1024,'D4.2':9,'D4.3':289,'D4.4':20,'D4.5':7}
TAIL_DESCRIPTIONS = {
 'D4.1':'1024 material-point scores after six-phase error averaging; 100/(1+e_mm/1). Equal mean over all 24 cases.',
 'D4.2':'Nine fixed observations: six mount-point distances in mm and three absolute reservoir pressure errors in kPa. Mean each observation within active/sealed response phases, then average the two phase errors equally, excluding reset. Scales: 5 mm and 5 kPa; score=100/(1+e/tau). Motion and pressure each own half the total weight: each mount 1/12, each pressure channel 1/6. Use exact lower-tail weight mass with a fractional boundary unit. RMS/P95 remain acceptance diagnostics only. Mount RMS/P95 thresholds are 5/10 mm and pressure RMS/P95 thresholds are 5/10 kPa, each required in both phases excluding reset. At least 7/8 cases and 50% per family must pass, separately from the continuous tail score.',
 'D4.3':'289 material-point scores after equal averaging of t<1, 1<=t<6, t>=6 second phase errors, including the initial frame; 100/(1+e_m/0.02).',
 'D4.4':'20 fixed x-axis bands of width 0.125 m within the initial [-1.25,1.25] m tank, exterior assigned to end bands. Per-band CIC/Gaussian (25 mm grid and 25 mm smoothing sigma) volume L1 normalized by V0/20 and averaged over all 193 frames, then 100/(1+E_band/0.10). No predicted-mass normalization.',
 'D4.5':'Seven body scores: per-time e=sqrt((position_error/0.005 m)^2+(angle_error/3 degrees)^2), averaged within each of six response phases then equally over phases, excluding reset; body score=100/(1+e). Every body must have position RMSE <=5 mm and angle RMSE <=3 degrees for case success; task success requires all 12 cases valid and at least 10 successful. Initial pose must agree within 1e-6 m and 1e-4 radians. Prior carrier/gimbals/rotors group weighting is diagnostic only.'}


CASE_AGGREGATION={'D4.1':'Equal mean of 24 cases','D4.2':'Equal mean of 8 cases','D4.3':'Ordinary/challenge groups equal; each of 12 cases per group equal','D4.4':'Ordinary/challenge groups equal; each of 2 cases per group equal','D4.5':'Equal mean of 12 cases'}


# Fixed sampling: validators reject missing/extra/irregular frames. These are
# immutable task policies, not candidate-provided sample counts or timestamps.
OBSERVABLE_POLICIES = {
 'D4.1': dict(time_operator='mean_within_phase_then_equal_phase_mean', phases='six metric.npz phase_ids, reset excluded', scales=[1.], raw_units=['mm'], reset='excluded'),
 'D4.2': dict(time_operator='mean_within_phase_then_equal_phase_mean', phases='sealed/active from prescribed controls; reset excluded', scales=[5.]*9, raw_units=['mm']*6+['kPa']*3, reset='excluded'),
 'D4.3': dict(time_operator='mean_within_phase_then_equal_phase_mean', phases='t<1; 1<=t<6; t>=6', scales=[.02], raw_units=['m'], reset='scored'),
 'D4.4': dict(time_operator='mean_within_phase_then_equal_phase_mean', phases='one phase with all 193 frames', scales=[.10], raw_units=['volume_L1/(V0/20)'], reset='scored'),
 'D4.5': dict(time_operator='mean_within_phase_then_equal_phase_mean', phases='six equal-duration bins excluding reset', scales=[1.], raw_units=['hypot(position_m/.005,orientation_deg/3)'], reset='validity_gate_only'),
}


def tail_contract(task, fraction=.25):
 from .tail_metrics import validate_fraction
 from .observable_metric import VERSION
 return dict(metric_version=VERSION,tail_fraction=validate_fraction(fraction),report_fractions=[.1,.25,.5,1.],
  unit_count=TAIL_UNITS[task],units=TAIL_DESCRIPTIONS[task],score_units='percent',
  unit_weights=([1/12]*6+[1/6]*3 if task=='D4.2' else [1/TAIL_UNITS[task]]*TAIL_UNITS[task]),
  observable_policy=OBSERVABLE_POLICIES[task],curve='100/(1+e/tau)',
  rounding=('exact weight mass with fractional boundary; stable ties' if task=='D4.2' else 'ceil(N*fraction); stable ties'),selection='Once per complete trajectory, after error averaging and score mapping',
  case_aggregation=CASE_AGGREGATION[task]+'; do not select worst cases again')


def metric_instruction(task, fraction=.25):
 rule = 'integrate the lowest fraction of fixed observation weight, splitting the boundary unit' if task=='D4.2' else 'average the lowest ceil(N*f) units'
 return TAIL_DESCRIPTIONS[task]+' '+CASE_AGGREGATION[task]+'.'+f' Metric version: c2-observable-v1. Sort unit scores ascending and {rule} for f=0.10,0.25,0.50,1.00; report score_tail_10/25/50/100 and whole_mean in [0,100]. The trusted configured tail_fraction={fraction} selects the primary score. Invalid cases have zero at all four fractions; existing case/group weights remain. Fixed output clocks are validated; missing or irregular samples are invalid. Mapping is after temporal error aggregation, once per trajectory. Scale e=tau means 50 points, not an automatic success threshold.'


def make_contract(task, stages, *, public, max_bytes, tail_fraction=.25):
 from pathlib import Path
 import json
 p=PROFILES[task]
 schema=None if task=='D4.4' else '1.0'
 from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES
 from caesrbench.tasks.c2_common.interface import normalize_contract
 policy=dict(max_bytes=MAX_SUBMISSION_BYTES,kind='python_batch' if task=='D4.3' else 'command',schema_version=schema)
 native=dict(schema='c2-public-contract-1',task_id=task,task_version='c2-observable-v1-20261031',interface_profile=p['kind'],
  output_schema=dict(format=p['output'],frames=p['frames'],fields_defined_in='TASK_DETAILS.md'),
  required_reading=[n for n in p['required'] if (Path(public)/n).exists()]+['TAIL_METRIC.md','tail_metric.json'],responsibilities=dict(provided=p['known'],agent=p['unknown']),
  units_and_coordinates=p['coordinates'],clock=dict(frames=p['frames'],duration_s=p['seconds'],output_hz=p['hz']),
  state_lifecycle=p['state'],observation_counts=dict(demos=p['demos'],evaluation_cases=p['cases']),
  submission=dict(directory='/work/submission',check_policy=policy,explicit_submit_required=True,
   check_is_submission=False,accepted_is_accuracy_success=False),stages=stages,
  tools=dict(package_check='python3 /public/c2_tools.py package-check /work/submission',
   output_check='python3 /public/c2_tools.py output-check PATH [--input PUBLIC_REQUEST]',
   preview='python3 /public/c2_tools.py preview PATH --output /work/preview.json [--input PUBLIC_REQUEST]',
   public_run=p['selftest'],feedback='Own output validity/summary only; no hidden accuracy scores'),
  lifecycle=dict(development_seconds=6000,finalization_inside_budget=True,network=False,
   work_persists=True,background_processes_survive_tools=False,tmp='command-local',
   simulation='Fresh process per case; no development files outside accepted submission',
   checkpoint='Saving files is not submit; no automatic deadline reset or command replay'),
  metric=metric_instruction(task,tail_fraction),tail_metric=tail_contract(task,tail_fraction))
 corpus_path=Path(public)/'corpus.json'
 if corpus_path.exists():
  corpus=json.loads(corpus_path.read_text())
  native.update(corpus_version=corpus['corpus_version'],demo_cases=corpus['demo_cases'])
  native['observation_counts']=dict(demos=len(corpus['demo_cases']),evaluation_cases=corpus['core_case_count'])
  count=corpus['core_case_count']
  if count==12:
   native['metric']=native['metric'].replace('all 24 cases','all 12 cases').replace('7/8 cases','10/12 cases').replace('Equal mean of 24 cases','Equal mean of 12 cases').replace('Equal mean of 8 cases','Equal mean of 12 cases')
  if task in ('D4.3','D4.4'):
   if count%2:raise ValueError('D4 grouped corpus requires two equal-sized groups')
   old=CASE_AGGREGATION[task];new=f'Ordinary/challenge groups equal; each of {count//2} cases per group equal'
   native['metric']=native['metric'].replace(old,new)
  native['tail_metric']['case_aggregation']=f'Equal mean of {count} cases; do not select worst cases again'
  native['tail_metric']['units']=native['tail_metric']['units'].replace('all 24 cases','all 12 cases').replace('7/8 cases','10/12 cases')
 return normalize_contract(native, task_id=task)


def instruction(contract):
 from caesrbench.tasks.c2_common.interface import instruction as common_instruction
 c=contract;p=PROFILES[c['task_id']]
 return common_instruction(contract)+'\n\n'+f'''# {c['task_id']} — {p['title']}

## 1. Objective
Build one reusable simulator for the supplied system and new prescribed controls.
Read TASK_DETAILS.md for the full physical and numerical contract. It defines physical equations and interface fields. TAIL_METRIC.md and tail_metric.json define the current scoring revision and supersede earlier score aggregation descriptions.

## 2. Inputs and required reading
Read {', '.join(c['required_reading'])}, contract.json, observations.json and budget.json.
Public evidence: {c['observation_counts']['demos']} demonstrations. {p['coordinates']}
All prescribed controls may be supplied; reference response trajectories remain private.

## 3. Responsibilities
| Provided | Agent implements or infers |
| --- | --- |
| {p['known']} | {p['unknown']} |
{p['state']}

## 4. Minimal example
Use the existing starter or SDK example described in TASK_DETAILS.md; it demonstrates the interface, not a correct physical solution.
The original request/output schema is unchanged. Public demonstration execution: `{p['selftest']}`.

## 5. Self-check and preview
Run `python3 /public/c2_tools.py package-check /work/submission` for packaging.
Use `python3 /public/c2_tools.py output-check PATH` for output validity; D4.2/D4.5 also require `--input PUBLIC_REQUEST`.
Use `preview PATH --output /work/preview.json` with the same input argument for your own numeric summary. It does not show reference accuracy.
These tools never read private responses. All self-tests count against development time. They do not submit or require a full demo at every checkpoint.

## 6. Submission
Submit explicitly using the controller submit tool/action after checks. Place all required code/assets in /work/submission, with summary.md and the task's existing entrypoint/manifest.
Package limit: {c['submission']['check_policy']['max_bytes']} bytes. A checkpoint, a saved file or a successful check is not acceptance. Acceptance freezes the checked files and ends development; it does not establish physical correctness.
Evaluation uses a fresh process/work directory and read-only public inputs. Keep dependencies inside submission. The harness preserves the existing /work/submission and task-specific /submission aliases.

## 7. Budget and process lifetime
Development: 100 minutes / 6000 active seconds, including model reasoning, tools, compilation, self-tests and finalization. Detailed stage resources: contract.json and budget.json. Queue/provisioning transfers and private judging are separate controller phases. Final submission transfer, validation and freezing consume the original development deadline; start submission early enough to finish before it.
Use the provided terminal/file/image tools; no network. /public is read-only; /work persists within development. Background processes are terminated after tool calls; /tmp is command-local. Save persistent checkpoints under /work and resume explicitly within the remaining budget.

## 8. Evaluation and feedback
{c['metric']}
Malformed/missing/timed-out output counts as a failed case in the fixed evaluation denominator. Broken trusted references or judging infrastructure abort the evaluation; they are not agent zero scores. Subset diagnostics explicitly declare their coverage and are not full-task results.
Only public validity checks and your own outputs are available during development; no hidden scores, private trajectories or maintainer evidence are exposed.
'''

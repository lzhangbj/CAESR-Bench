"""Common envelope, preserving each D6 task's physical interface and clocks."""
PROFILES = {
 'D6.1':dict(submission_kind='jsonl_executable',entrypoint='submission.json:command',state_owner='submission',
  required=['init','advance','export_state','capture_complete'],optional=['prepare','response','commit'],
  capabilities=dict(reset='init per episode',trial='optional mechanics callback',commit='optional mechanics callback',rollback=False,checkpoint=False,export=True),
  clocks=dict(physical='controls.duration_s',output='60 Hz including initial frame',video='60 fps; explicit controls/events',history='tool switches do not reset material'),
  boundary='Known contact/reversible mechanics; infer persistent material response. Equivalent complete simulator allowed.'),
 'D6.2':dict(submission_kind='material_module',entrypoint='material.py:Material',state_owner='environment commits candidate state',
  required=['initialize','trial'],optional=[],
  capabilities=dict(reset='initialize per episode',trial=True,commit='environment accepts equilibrium step',rollback='discard unaccepted candidate state',checkpoint=False,export='environment trajectory'),
  clocks=dict(physical='quasistatic control path; not video fps',output='225 frames / 224 accepted steps',video='frame_times.json; 96 frames in 8 s',history='shared parameters, separate state per integration point'),
  boundary='Known fixed discrete equilibrium solver; infer stress/tangent/material state. Engineering shear [E11,E22,2E12]; nine same-material thickness layers.'),
 'D6.3':dict(submission_kind='process_module',entrypoint='process.py:Process',state_owner='submission',
  required=['reset','response','advance'],optional=[],
  capabilities=dict(reset=True,trial='response is same-time query',commit='advance once per physical interval',rollback=False,checkpoint=False,export='environment vehicle trajectory'),
  clocks=dict(physical='72 seconds per episode',output='901 frames at 0.08 s',video='8x playback; explicit sample timestamps; 9.02 s clip',history='loads/speeds come from own predicted vehicle; no target state injection'),
  boundary='Known vehicle mechanics; infer history-dependent tire response. Four trajectory gates; hidden state is not scored.'),
 'D6.4':dict(submission_kind='batch_executable',entrypoint='submission.json:command --controls PATH --output PATH',state_owner='submission; optional material callbacks',
  required=['batch_command'],optional=['reset','trial','commit','revert'],
  capabilities=dict(reset='per episode',trial='optional material ABI',commit='optional material ABI',rollback='optional revert',checkpoint=False,export='time/disp NPZ'),
  clocks=dict(physical='24 seconds, ground-relative response',integration='optional support dt=0.005 s',output='481 frames at 0.05 s',history='no reset between mainshock and aftershock'),
  boundary='Known mechanics and initial equilibrium; infer nonlinear persistent connection response. Complete simulators need not implement optional callbacks.'),
 'D6.5':dict(submission_kind='material_module',entrypoint='material.py:Material',state_owner='environment retains committed plugin state',
  required=['initial_state','evaluate'],optional=[],
  capabilities=dict(reset='initial_state per episode',trial=True,commit='accepted substep',rollback='failed whole control frame is rolled back',checkpoint=True,export='environment trajectory'),
  clocks=dict(physical='quasistatic control increments; video fps is not material rate',output='public frame indices; 40/80/120-step paths as declared',video='rgb_frame_to_state_frame',history='D demos complete; N/C prehistory RGB only; all known controls'),
  boundary='Fixed equilibrium solver; infer U, P=dU/dF and proposed_state. Area integration/bending/loads are supplied; 8 MiB state limit. Public review instances, not sealed tests.'),
}


def contract(task):
    from caesrbench.tasks.c2_common.interface import normalize_contract
    callback={'D6.2':'material.py','D6.3':'process.py','D6.5':'material.py'}.get(task)
    return normalize_contract(dict(schema_version=1,task_id=task,**PROFILES[task],
                submission=dict(directory='/work/submission',check_policy=dict(kind='python_callback' if callback else 'command',required_files=[callback,'summary.md'] if callback else ['submission.json','summary.md'])),
                information_boundary='Only public inputs and own outputs during development; no private reference or accuracy oracle.',
                acceptance='Explicit submission before deadline; same accepted files frozen for all cases.',
                self_check='Interface-only, with performed/not-checked coverage; passing is not physical correctness.'))

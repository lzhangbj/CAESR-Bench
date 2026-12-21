"""Metric-independent optimization guidance for C2/C3 only; C1 is unchanged."""

OBJECTIVE = '''Use the available time and resources to produce the highest-quality result
you can achieve under the public task goals and evaluation criteria. Use only
public evidence, permitted tools and the feedback made available for this run.
Missing numerical accuracy or score feedback does not remove the objective to
improve; judge progress from the permitted observations and diagnostics.'''

ARTIFACT_WORKFLOW = '''A format-valid artifact or a passing interface check is only a starting point.
Build and validate a complete candidate early, then compare and improve candidates
while preserving your best valid version. Continue while further work reasonably
promises meaningful improvement and enough time remains to finalize safely.
You need not exhaust the budget: if further work is unlikely to help, you may
submit early. Use the task's available summary field or file to explain that
judgment and remaining limitations; this adds no required file or submission field.
Reserve time to validate, package and explicitly submit the selected candidate.
Checks, saved files and completed experiments do not submit it; only accepted
explicit submission freezes the artifact and ends development.'''

MODE_OBJECTIVES = {
    'simulation': '''Improve prediction accuracy, reliability and generalization to unseen inputs.
Use the declared task interfaces and evaluate your own outputs with the allowed
public checks. Choose improvements using the public evaluation criteria; this
guidance does not prescribe a particular metric name, tail fraction or weight.''',
    'offline': '''Improve the fixed action sequence's task completion and efficiency under the
public rules, using only the resets and rewinds permitted for development.
Export and preserve the selected sequence. A successful development trial is not
a final submission or a guarantee that a different exported sequence succeeds;
final evaluation replays the frozen action data from the declared initial state.''',
    'policy': '''Improve a reusable policy's task completion, reliability, generalization and
efficiency across the public development cases. Compare candidates using the
provided policy runner and permitted feedback. Preserve the best valid policy
package; a completed policy experiment is not final submission.''',
    'online': '''Pursue full task success efficiently in the current irreversible episode.
Use observations to adapt, recover when possible, and avoid unnecessary actions
while completing every required condition and hold. There is no candidate world
to restore or replay. Success automatically ends the episode; stop issuing actions
after termination. If further action is unlikely to help, the declared early-stop
operation remains available. No artifact preparation or submission is required
for success, and no new explanation file is required for early stopping.''',
}


def optimization_guidance(mode):
    """Select workflow by execution mode, without importing scoring or task state."""
    text = OBJECTIVE + '\n\n' + MODE_OBJECTIVES[mode]
    if mode != 'online':
        text += '\n\n' + ARTIFACT_WORKFLOW
    return text


def with_optimization_guidance(text, mode):
    guidance = optimization_guidance(mode)
    return text if guidance in text else text.rstrip() + '\n\n' + guidance

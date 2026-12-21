"""Current D8 shared public workflow instructions."""

def instructions(module):
    get=module.get if isinstance(module,dict) else lambda k,d=None:getattr(module,k,d)
    return (get('PUBLIC_GOAL','')+' Read TASK.md, INTERFACE.md and EVALUATION.md for all thresholds, units, windows and failure rules. '
        'Develop a fixed action sequence in one deterministic scene. Final evaluation replays only the frozen actions from a fresh initial state. '
        'Use observe, step, execute, reset, get_time and export_actions. Batches return only the last actually executed observation and counts. '
        'Success does not stop execution; later actions can change the result. end_episode stops the current branch without advancing or submitting. '
        'Rewind is available only when feedback.json enables allow_rewind; it restores simulator/controller/sensor/scoring history and truncates the branch, '
        'not program memory, files or elapsed wall time. Final replay forbids reset/rewind. '
        'Sensors/basic execution receipts/interface errors are always supplied. feedback.json declares the fixed run switches: '
        'task_success controls overall success, task_progress controls checkpoint states, task_failure_details controls categorical failure explanations. '
        'Optional missing fields mean unavailable, not false or zero. All numerical scores and their deltas are never returned. '
        'Failure explanations never append measured force, distance, pose, excess or private substep timestamps. Public rule constants remain available. '
        'Development has only the wall-clock budget in budget.json. Reminders every 20 minutes and at 10 minutes remaining; get_time reports actual remaining time. '
        'Use the last 10 minutes to package, briefly validate and explicitly submit. Save submission.json, the declared actions JSON and optional summary.md. '
        'public_check checks format only; host submit validates and freezes data, ends development on acceptance, and permits correction after rejection before deadline. '
        'There is no automatic submission or added hold. No run_policy, policy callbacks or final program execution. '
        f"Final maximum: {get('FINAL_MAX_TICKS',60000)} complete actions. Numerical/infrastructure faults are invalid runs, not task zeros.")

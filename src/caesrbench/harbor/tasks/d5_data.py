"""D5 guest data declarations; runtime installation remains backend-owned."""
from dataclasses import replace

from caesrbench.harbor.artifact_data import (
    ConfigFile, DataInput, ReceiptValue, StageDataPlan,
)


def project_stage(binding, invocation, *, predecessor='execution'):
    """Project exact declared files, never a whole frozen/controller directory.

    D5.5 group members deliberately retain the existing fixture-only plans:
    shared group execution currently rejects member data projection.
    """
    if binding.task_id not in ('D5.1', 'D5.3', 'D5.5'):
        return invocation
    if binding.task_id == 'D5.5' and invocation.stage_id != 'judge':
        return invocation
    runtime = {f.path for f in binding.runtime_files}
    inputs = [DataInput('static_'+str(n), 'static', f.path, '/package/'+f.path)
              for n, f in enumerate(invocation.inputs) if f.path not in runtime]
    configs = ()
    argv = invocation.argv
    if invocation.stage_id == 'judge':
        inputs.append(DataInput('capture', 'stage', '', '/upstream', predecessor,
                                allow_missing_on_candidate_failure=True))
        configs = (ConfigFile('/stage/outcome.json', {
            'status': ReceiptValue('stage', ('status',), predecessor),
        }),)
        argv = (*argv, '--outcome', '/stage/outcome.json')
    else:
        inputs.append(DataInput('submission', 'accepted', '', '/submission'))
        if binding.task_id == 'D5.3':
            # Original accepted command uses cwd=/work and submission/argv.
            inputs.append(DataInput('command_submission', 'accepted', '', '/work/submission'))
    return replace(invocation, argv=argv,
                   data_plan=StageDataPlan(tuple(inputs), configs, '/output'),
                   failure_outputs=() if invocation.stage_id == 'execution' else invocation.failure_outputs)

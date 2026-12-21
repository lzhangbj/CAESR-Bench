"""Public self-preview plans; no private reference or quality measurements."""
from caesrbench.tasks.d3_construction.contract import validate_queries


def preview_job(spec, *, time=0., controls=None, state='motion'):
    if state=='rest' and (spec['task_id']!='D3.5' or time!=0 or controls):
        raise ValueError('rest is only the neutral D3.5 state at time 0 without controls')
    values={k:v['default'] for k,v in spec['controls'].items()}
    values.update(controls or {})
    queries=[dict(id='rest' if state=='rest' else 'preview',time=time,controls=values)]
    validate_queries(queries,spec)
    return dict(contract=spec,queries=queries,cameras=spec['cameras'],render=True)


def schedule_job(spec):
    task=spec['task_id']
    if task=='D3.5':
        from caesrbench.tasks.d3_construction.horse_contract import queries
        return dict(contract=spec,queries=queries(spec),cameras=spec['cameras'],render=True)
    if task=='D3.1':
        from caesrbench.tasks.d3_construction.landscape_policy import schedule
    elif task=='D3.2':
        from caesrbench.tasks.d3_construction.workshop_interior import schedule
    elif task=='D3.3':
        from caesrbench.tasks.d3_construction.robot_schedule import build_schedule as schedule
    elif task=='D3.4':
        from caesrbench.tasks.d3_construction.dress_reconstruction_policy import evaluation_schedule as schedule
    else:raise ValueError('Unknown task')
    plan=schedule(spec)
    return dict(contract=spec,queries=plan['queries'],cameras=spec['cameras'],render=True,evaluation_schedule=plan)


def check_queries(spec, full=False):
    if full:return schedule_job(spec)['queries']
    if spec['task_id']=='D3.5':
        return [preview_job(spec,state='rest')['queries'][0],preview_job(spec)['queries'][0]]
    if spec['task_id']=='D3.4':
        return [dict(id=f'preflight_s{s}',time=0.,controls={'scenario':s}) for s in range(3)]
    return preview_job(spec)['queries']

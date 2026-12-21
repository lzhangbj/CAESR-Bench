"""Read-only C2 maintenance index; metadata never grants execution admission.

Missing fields mean not recorded, not unlimited. Explicit null means unset.
Native controllers and their receipts remain the enforcement authority.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TASKS = tuple(f'D{family}.{i}' for family in (4,5,6) for i in range(1,6))


def read(path):
    return json.loads(path.read_text())


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def limit(raw, key, enforcement='native declaration'):
    if key not in raw:
        return dict(value=None, status='not_recorded', enforcement=None)
    return dict(value=raw[key], status='unset' if raw[key] is None else 'declared',
                enforcement=None if raw[key] is None else enforcement)


def resources(stages):
    result = {}
    for name, raw in stages.items():
        if not isinstance(raw, dict):
            continue
        mode = raw.get('cpu_enforcement', 'not_recorded')
        result[name] = dict(
            wall_seconds=limit(raw, 'seconds', 'controller deadline'),
            cpu_count=limit(raw, 'cpu', mode),
            cpu_affinity=limit(raw, 'cpu') if mode == 'affinity' else limit({}, 'cpu'),
            cpu_quota=limit(raw, 'cpu_quota'),
            memory_declared_gib=limit(raw, 'ram_gib'),
            rss_bytes=limit(raw, 'aggregate_rss_bytes', 'periodic process monitor'),
            address_space_bytes=limit(raw, 'address_space_bytes', 'RLIMIT_AS'),
            workspace_declared_gib=limit(raw, 'storage_gib'),
            workspace_monitored_bytes=limit(raw, 'work_bytes', 'periodic/checkpoint monitor'),
            per_file_bytes=limit(raw, 'file_bytes', 'RLIMIT_FSIZE'),
            filesystem_hard_quota_bytes=limit(raw, 'filesystem_hard_quota_bytes'),
            gpu=limit(raw, 'gpu'),
            model_requests=limit(raw, 'max_model_calls'),
            output_tokens_per_response=limit(raw, 'max_output_tokens_per_response'),
            output_tokens_total=limit(raw, 'max_total_output_tokens'),
            service_calls=limit(raw, 'support_calls'),
            native_declaration=raw)
    return result


# These are maintainer descriptions of existing native adapters, not new limits.
LOCAL = {
    'D5.3': ('scripts/d5_3_release/runtime.py', 16),
    'D6.2': ('scripts/d6_2/sandbox.py', 16),
    'D6.3': ('scripts/d6_3_pilot/sandbox.py', 16),
    'D6.4': ('scripts/d6_4_task/sandbox.py', 8),
    'D6.5': ('scripts/d6_5_pilot/sandbox.py', 16),
}


def lifetime(task, contract):
    raw = contract.get('lifecycle', {})
    answer = dict(native_declaration=raw,
                  deadline='One development deadline; inference/tools/compile/check/finalization consume it. Never reset during recovery.',
                  recovery='Inspect persisted action/stage/ownership and completion receipts before resuming. Do not replay an already-started command; transport retry does not authorize command retry.',
                  checkpoint_example='Use a foreground bounded optimization chunk; save parameters and iteration to /work/checkpoint.json, then explicitly resume the next chunk within remaining time. Saving is not submit.',
                  persistent_work='/work persists within the development session; accepted submission must carry every non-runtime dependency.')
    if task in LOCAL:
        source, cpus = LOCAL[task]
        answer.update(source=source, backend='local', cpu_affinity_count=cpus,
                      cpu_quota='unset by this adapter; affinity is shared, not exclusive allocation',
                      temporary_directory='/tmp binds persistent /work/.tmp within the session',
                      background='Each tool creates a fresh PID namespace with die-with-parent; background processes are not a supported cross-call persistence mechanism. Keep work in foreground and files.')
    elif task == 'D5.4':
        answer.update(source='src/caesrbench/tasks/d5_4_towing/pilot.py', backend='local',
                      background='Unavailable: restricted single Python solution, no shell or subprocesses.',
                      temporary_directory='No persistent /tmp API is exposed; persist solution through write_solution.',
                      checkpoint_example='Use write_solution to persist the next solution revision; run a bounded development rollout. Support/material state is not a persistent optimizer checkpoint.')
    else:
        answer.update(backend='native cluster/local stage selected by controller',
                      background='No cross-tool background survival contract; owned stage/tool processes are cleaned by native controller.',
                      temporary_directory=raw.get('tmp', 'Native tool scratch; no cross-call /tmp persistence guarantee. Use /work.'),
                      source='native controller and public TASK_DETAILS/DEVELOPMENT; selected below')
    return answer


def inspect(task, root=ROOT):
    if task not in TASKS:
        raise ValueError('Unknown C2 task')
    root = Path(root)
    index_path = root/'doc/implementation/tasks/C2_CURRENT.json'
    from caesrbench.tasks.c2_common.release import load
    _, index = load(index_path)
    common = next(r for r in index['tasks'] if r['task'] == task)
    selected = dict(common)
    family_index = None
    if index.get('schema') != 'c2-release-1' and task.startswith('D5.'):
        family_index = root/'doc/implementation/tasks/D5_CURRENT.json'
        selected.update(next(r for r in read(family_index)['tasks'] if r['task'] == task))
    elif index.get('schema') != 'c2-release-1' and task.startswith('D6.'):
        family_index = root/'doc/release/task_spec/D6_CURRENT.json'
        family = read(family_index)
        selected.update(family.get('tasks', {}).get(task, family.get('metric_candidates', {}).get(task, {})))
    base = root/selected.get('package', selected.get('candidate', selected['root']))
    if task == 'D4.5' and 'package' not in selected and 'candidate' not in selected:
        base = base/'candidate'
    public = root/selected['public'] if selected.get('public') else next(
        (p for p in (base/'package/public', base/'public', base/'case/public') if p.exists()), base/'public')
    contract_path = public/'contract.json'
    contract = read(contract_path) if contract_path.exists() else {}
    budget_path = public/'budget.json'
    budget = read(budget_path) if budget_path.exists() else {}
    config_path = base/'task_config.json'
    config = read(config_path) if config_path.exists() else {}
    stages = contract.get('stages', config.get('stages', {}))
    if not stages and budget:
        stages = {role:({'seconds':budget[key]} if key in budget else {}) for role,key in
                  [('development','development_seconds'),('simulation','evaluation_seconds_per_case'),('scoring','scoring_seconds_per_case')]}
        for src,dest in [('model_request_limit','max_model_calls')]:
            if src in budget: stages['development'][dest] = budget[src]
    # Audited native local enforcement, scoped to the tool adapter only; never
    # promote local affinity/RSS monitoring to a cluster or scoring qualification.
    native_tool = {}
    if task in LOCAL:
        native_tool = dict(cpu=LOCAL[task][1], cpu_enforcement='affinity',
                           cpu_quota=None, filesystem_hard_quota_bytes=None,
                           address_space_bytes=None)
        if task in ('D6.2','D6.3','D6.5'):
            native_tool.update(aggregate_rss_bytes=16*1024**3, work_bytes=8*1024**3,
                               file_bytes=1024**3, process_count=128, workspace_files=20000)
        else:
            native_tool.update(aggregate_rss_bytes=None, work_bytes=None, file_bytes=None)
        stages = dict(stages, native_tool=native_tool)
    inputs = [index_path, contract_path, budget_path, config_path]
    controller = root/selected.get('execution_controller', selected.get('controller_root', selected.get('controller', '.')))
    if task in LOCAL:
        inputs.append(controller/LOCAL[task][0])
    if family_index: inputs.append(family_index)
    source = root/'src/caesrbench/tasks/c2_maintenance.py'
    inputs.append(source)
    return dict(schema='c2-maintenance-1', task_id=task, selected=selected,
                package=str(base), public=str(public), interface_profile=contract.get('interface_profile',contract.get('submission_kind')),
                execution_controller=selected.get('execution_controller',selected.get('controller')),
                maintenance_controller=selected.get('maintenance_controller'),
                resource_schema='c2-resource-declaration-1', resources=resources(stages),
                native_budget=budget, native_task_config_limits={k:v for k,v in config.items() if any(t in k for t in ('limit','seconds','budget','token','request'))},
                accounting=dict(development_seconds=6000,
                    tool_seconds=budget.get('per_tool_seconds',config.get('tool_seconds',config.get('tool_timeout_seconds'))),
                    tool_cap_status='native declared cap, also bounded by remaining development; absent means not recorded in this metadata',
                    compilation_and_self_check='Inside development when invoked by agent; private per-case startup/compile consumes simulation budget',
                    queue_and_preparation=('D5.5 tool queue and compile consume its deadline-only development clock' if task=='D5.5' else 'Initial backend/runtime preparation occurs before native development clock; subsequent tool work consumes the fixed clock. Stage provisioning/transport has its own native logs and timeouts.'),
                    scoring='Independent post-submit budget; not development feedback'),
                lifecycle=lifetime(task,contract),
                identity={str(p):digest(p) for p in inputs if p.is_file()},
                qualification_inherited=False,
                boundary='Read-only maintenance metadata. Native receipt gate remains required. not_recorded is unknown, never unlimited; unset requires an explicit null or audited native declaration. Live source changes do not requalify frozen controllers.',
                commands=dict(inspect=f'PYTHONPATH=src python -m caesrbench.tasks.c2_maintenance inspect {task}',
                              check=f'PYTHONPATH=src python -m caesrbench.tasks.c2_maintenance check {task}'))


def maintenance_command(task, metadata, root=ROOT):
    """Use an explicit integrity wrapper without relabeling executed sources."""
    maintained = metadata.get('maintenance_controller')
    controller = Path(root)/(maintained or metadata['execution_controller'])
    if not (controller/'src').is_dir():
        raise ValueError('Selected frozen maintenance/execution controller is unavailable')
    family = task[:2].lower()
    command = ([sys.executable, str(controller/'scripts/d4_4/current.py'), 'check']
               if task == 'D4.4' and not maintained else
               [sys.executable, '-m', f'caesrbench.tasks.{family}_common.current', 'check', task])
    return controller, command


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['list','inspect','check'])
    parser.add_argument('task',nargs='?',choices=TASKS)
    args=parser.parse_args()
    if args.action=='list': result=[inspect(t) for t in TASKS]
    elif not args.task: parser.error('task required')
    elif args.action=='inspect': result=inspect(args.task)
    else:
        # Existing task adapters own checks; this command does not authenticate
        # or start a model and does not replace their qualification policies.
        if args.task.startswith('D6.'):
            from caesrbench.tasks.d6_common.current import D6Task
            result=D6Task(args.task).check()
        else:
            metadata=inspect(args.task)
            controller,command=maintenance_command(args.task,metadata)
            proc=subprocess.run(command,
                                cwd=controller,env=dict(os.environ,PYTHONPATH='src:.',PYTHONDONTWRITEBYTECODE='1'),
                                check=True,capture_output=True,text=True)
            result=json.loads(proc.stdout)
    print(json.dumps(result,indent=2,allow_nan=False))

if __name__=='__main__': main()

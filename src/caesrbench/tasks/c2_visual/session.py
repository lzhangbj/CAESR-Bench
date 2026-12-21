"""Offline development, frozen per-case simulation and private scoring in Pods."""
from caesrbench.runtime.agent_time import AgentTimeBudget
import asyncio
import json
from pathlib import Path
import shutil
import tempfile
import time

from caesrbench.agents.common_tools import FILE_TOOL, compile_action
from caesrbench.runtime.kubernetes_backend import BackendError
from caesrbench.tasks.d4_3_cloth.cluster_tools import (ClusterDevelopmentTools as MediaTools,
                                                        DevelopmentResourceLimit)
from caesrbench.tasks.d4_1_rigid_collision.package import inventory, validate_receipt
from .cluster import C2ClusterSandbox
from caesrbench.tasks.c2_common.evaluation_support import case_coverage
from .contract import (GIB, write_json, load_config, validate_submission,
                       source_identity, validate_score_report, relative, case_weights)


SUBMISSION_ALIAS = "from pathlib import Path; p=Path('/workspace/session/work/submission'); assert not p.is_symlink(), 'Unexpected submission symlink'; p.rmdir() if p.exists() else None; p.symlink_to('/stage/submission', target_is_directory=True)"


CAPTURE = r'''
import json,pathlib,stat,sys,shutil
source=pathlib.Path('/workspace/session/work/capture');dest=pathlib.Path(sys.argv[1])
names=json.loads(sys.argv[2]);limit=int(sys.argv[3]);total=0;files=[]
try:
 if source.is_symlink() or not source.is_dir():raise ValueError('Capture directory missing or linked')
 for name in names:
  p=source/name
  if any(x.is_symlink() for x in p.parents):raise ValueError('Linked capture ancestor')
  s=p.lstat()
  if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1:raise ValueError('Nonregular capture')
  total+=s.st_size
  if total>limit:raise ValueError('Capture size exceeded')
  files.append((p,name))
except (OSError,ValueError) as exc:print(json.dumps({'valid':False,'error':str(exc)}))
else:
 dest.mkdir()
 for p,name in files:
  target=dest/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,target)
 print(json.dumps({'valid':True,'bytes':total}))
'''


def stage_sources(candidate, config, role, destination):
    """Only explicitly selected maintainer files enter a stage guest."""
    source = Path(candidate) / 'stage_code'
    destination = Path(destination)
    destination.mkdir(parents=True)
    for name in config['simulation_files' if role in ('development', 'simulation') else 'scoring_files']:
        relative(name)
        path = source / name
        if path.is_symlink() or not path.is_file():
            raise ValueError('Invalid stage code: ' + name)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    return destination


async def provision(backend, candidate, runtime, config, role, scratch):
    services = Path(candidate) / 'services'
    await backend.prepare_cluster(runtime, Path(candidate) / 'package/public',
        services=services if role != 'scoring' and services.is_dir() else None)
    staged = stage_sources(candidate, config, role, Path(scratch) / 'stage_code')
    await backend.put_directory(staged, '/runtime/stage/code', max_bytes=GIB)
    if role == 'development' and config.get('flexible_resources'):
        launcher = Path(scratch) / 'c2-public-test'
        launcher.write_text("#!/usr/bin/python3\n" + "import runpy,sys\nsys.path.insert(0,'/stage/code')\nrunpy.run_path('/stage/code/public_test.py',run_name='__main__')\n")
        await backend.put_file(launcher, '/runtime/usr/bin/c2-public-test')
        await backend.trusted_exec(['/bin/chmod', '755', '/runtime/usr/bin/c2-public-test'])



async def evaluate_case(candidate, runtime, submission, output, case, *, factory=C2ClusterSandbox):
    candidate, output = Path(candidate), Path(output)
    config = load_config(candidate / 'task_config.json')
    if case not in config['cases']:
        raise ValueError('Unknown case')
    output.mkdir(parents=True, exist_ok=False)
    failures, cleanup = {}, []
    captured = output / 'captures'
    captured.mkdir()
    backend = factory(output / 'simulation', role='simulation', resources=config['stages']['simulation'])
    try:
        await provision(backend, candidate, runtime, config, 'simulation', output / 'simulation_inputs')
        await backend.put_directory(submission, '/runtime/stage/submission', max_bytes=5*GIB, submission=True)
        if config.get('stable_submission_path'):
            await backend.trusted_exec(['/usr/bin/python3', '-c', SUBMISSION_ALIAS])
        episode = output / 'episode'
        episode.mkdir()
        for name in config['input_files']:
            source = candidate / 'package/private/cases' / case / name
            target = episode / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        await backend.put_directory(episode, '/runtime/stage/episode', max_bytes=GIB)
        seconds = config['stages']['simulation']['seconds']
        result = await backend.execute(['python3', '/stage/code/' + config['rollout_entry'],
            '--public', '/public', '--submission', '/stage/submission', '--episode', '/stage/episode',
            '--output', '/work/capture', '--seconds', str(max(1, seconds - 2))], seconds)
        write_json(output / 'execution.json', result)
        if result.get('cleanup_confirmed') is not True:
            raise BackendError('Unconfirmed simulation process cleanup')
        if result.get('exit_code') != 0 or result.get('error'):
            failures[case] = 'Submission execution failed or exceeded its resource allowance'
        else:
            remote = '/workspace/session/c2-capture'
            receipt = json.loads(await backend.trusted_exec(['/usr/bin/python3', '-c', CAPTURE, remote,
                json.dumps(config['capture_files']), str(config.get('capture_bytes', 128 * 1024**2))]))
            if not receipt['valid']:
                failures[case] = receipt['error']
            else:
                await backend.get_directory(remote, captured / case,
                    max_bytes=config.get('capture_bytes', 128 * 1024**2))
    finally:
        if config.get('retain_execution_summary'):
            try:
                raw = await asyncio.wait_for(backend.trusted_exec(['/usr/bin/python3', '-c',
                    "from pathlib import Path; print(Path('/workspace/session/work/capture/execution_summary.json').read_text())"]), timeout=15)
                if isinstance(raw, bytes): raw = raw.decode('utf-8', errors='replace')
                write_json(output / 'submission_execution.json', json.loads(raw))
            except Exception as exc:
                write_json(output / 'submission_execution.json', dict(missing=True, error=str(exc)))

        clean = await backend.close()
        cleanup.append(dict(stage='simulation', cleanup_confirmed=clean))
        write_json(output / 'cleanup.json', cleanup)
        if not clean:
            raise BackendError('Simulation Pod cleanup unconfirmed')
    scorer = factory(output / 'scoring', role='scoring', resources=config['stages']['scoring'])
    try:
        await provision(scorer, candidate, runtime, config, 'scoring', output / 'scoring_inputs')
        package = output / 'score_package'
        shutil.copytree(candidate / 'package/public', package / 'public')
        shutil.copytree(candidate / 'package/private/cases' / case, package / 'private/cases' / case)
        await scorer.put_directory(package, '/runtime/stage/package', max_bytes=config['stages']['scoring']['storage_gib']*GIB if config.get('flexible_resources') else 4*GIB)
        await scorer.put_directory(captured, '/runtime/stage/captures', max_bytes=config.get('capture_bytes', GIB))
        write_json(output / 'failures.json', failures)
        await scorer.put_file(output / 'failures.json', '/runtime/stage/failures.json')
        result = await scorer.execute(['python3', '/stage/code/' + config['score_entry'],
            '--package', '/stage/package', '--captures', '/stage/captures', '--output', '/work/results',
            '--execution-failures', '/stage/failures.json'], config['stages']['scoring']['seconds'])
        write_json(output / 'scorer_execution.json', result)
        if result.get('exit_code') != 0 or result.get('error') or result.get('cleanup_confirmed') is not True:
            raise BackendError('Private scorer failed: ' + str(result.get('stderr', ''))[-2000:])
        await scorer.get_directory('/workspace/session/work/results', output / 'results', max_bytes=config['stages']['scoring']['storage_gib']*GIB if config.get('flexible_resources') else 64*1024**2)
        report = json.loads((output / 'results/report.json').read_text())
        validate_score_report(report, [case])
    finally:
        clean = await scorer.close()
        cleanup.append(dict(stage='scoring', cleanup_confirmed=clean))
        write_json(output / 'cleanup.json', cleanup)
        if not clean:
            raise BackendError('Scoring Pod cleanup unconfirmed')
    report.update(all_stages_cluster=True, stage_cleanup=cleanup)
    write_json(output / 'report.json', report)
    return report


async def evaluate(candidate, runtime, submission, output, *, cases=None, concurrency=2, factory=C2ClusterSandbox):
    candidate, output = Path(candidate), Path(output)
    config = load_config(candidate / 'task_config.json')
    validate_receipt(candidate / 'package')
    validate_submission(submission, max_bytes=5*GIB, max_files=None)
    ids = config['cases'] if cases is None else list(cases)
    if not ids or any(c not in config['cases'] for c in ids) or len(ids) != len(set(ids)):
        raise ValueError('Invalid evaluation cases')
    if concurrency not in (1, 2, 3):
        raise ValueError('Bounded case concurrency required')
    output.mkdir(parents=True, exist_ok=False)
    sem = asyncio.Semaphore(concurrency)
    async def one(case):
        async with sem:
            attempts = []
            for attempt in range(3):
                path = output / (case if attempt == 0 else f'{case}-retry-{attempt + 1}')
                try:
                    result = await evaluate_case(candidate, runtime, submission, path, case, factory=factory)
                except Exception as exc:
                    write_json(path / 'infrastructure_error.json',
                               dict(type=type(exc).__name__, error=str(exc), attempt=attempt+1))
                    cleanup_path = path / 'cleanup.json'
                    clean = json.loads(cleanup_path.read_text()) if cleanup_path.exists() else []
                    attempts.append(dict(directory=str(path), infrastructure_error=str(exc), cleanup=clean))
                    # A candidate failure is a scored result, never an exception.
                    # Only clean infrastructure failures may receive fresh Pods.
                    if not clean or not all(row.get('cleanup_confirmed') is True for row in clean) or attempt == 2:
                        raise
                else:
                    attempts.append(dict(directory=str(path), success=True))
                    write_json(output / (case + '-attempts.json'), attempts)
                    return result
    results = await asyncio.gather(*(one(case) for case in ids), return_exceptions=True)
    errors = [str(r) for r in results if isinstance(r, BaseException)]
    if errors:
        write_json(output / 'infrastructure_errors.json', errors)
        raise BackendError('Evaluation infrastructure failed: ' + '; '.join(errors)[:3000])
    rows = [r['cases'][0] for r in results]
    weights = None
    if 'case_weights' in config:
        full_weights = case_weights(config['cases'], config['case_weights'])
        selected_total = sum(full_weights[case] for case in ids)
        weights = (full_weights if ids == config['cases'] else
                   {case: full_weights[case] / selected_total for case in ids})
    aggregation = case_weights(ids, weights)
    score = sum(row['score'] * aggregation[row['case']] for row in rows)
    report = dict(status='evaluated', task=config['task_id'], evaluated_cases=len(ids), cases=rows,
        score=score, score_percent=100 * score, all_stages_cluster=True,
        cleanup_confirmed=all(s['cleanup_confirmed'] for r in results for s in r['stage_cleanup']),
        complete_corpus=ids == config['cases'])
    report.update(case_coverage(config['cases'], ids))
    report['overall_score'] = score if report['complete_corpus'] else None
    if config.get('case_groups'):
        report['group_scores'] = {}
        for name, members in config['case_groups'].items():
            selected = [row for row in rows if row['case'] in members]
            if selected:
                mean = sum(row['score'] for row in selected) / len(selected)
                report['group_scores'][name] = dict(score=mean, score_percent=100 * mean,
                    evaluated_cases=len(selected), complete_group=len(selected) == len(members))
    if weights is not None:
        report['case_weights'] = weights
    if config.get('tail_metric'):
        from caesrbench.tasks.d4_common.tail_metrics import aggregate as aggregate_tails
        if config['tail_metric'].get('metric_version') == 'c2-observable-v1':
            from caesrbench.tasks.d4_common.observable_metric import aggregate as aggregate_tails
        report.update(aggregate_tails(rows,[aggregation[row['case']] for row in rows]),tail_fraction=config['tail_metric']['tail_fraction'])
        for name,group in report.get('group_scores',{}).items():
            group.update(aggregate_tails([row for row in rows if row['case'] in config['case_groups'][name]]))
    from caesrbench.tasks.c2_common.corpus import report_metadata
    report.update(report_metadata(config))
    if config.get('corpus_version'):
        from caesrbench.tasks.c2_common.reporting import attach_scores
        attach_scores(report, config, task_id=config['task_id'])
    validate_score_report(report, ids, weights)
    write_json(output / 'report.json', report)
    return report


class DevelopmentTools(MediaTools):
    """Reuse bounded image transport; all ordinary commands remain guest commands."""
    def __init__(self, backend, public, output, *, deadline, config):
        super().__init__(backend, public, output, deadline=deadline)
        self.config = config

    async def public_check(self, level="package"):
        with tempfile.TemporaryDirectory(prefix='c2-check-', dir=self.output) as temp:
            destination = Path(temp) / 'submission'
            await self.backend.get_directory('/workspace/session/work/submission', destination, max_bytes=5*GIB, submission=True)
            receipt = validate_submission(destination, max_bytes=5*GIB, max_files=None)
            return dict(valid=True, files=len(receipt['files']), correctness_evaluated=False, requested_level=level, checked=['package','entrypoint declaration'], not_checked=['interface execution','output validity','accuracy'], interface_checked=False)

    async def freeze(self, destination):
        if self.frozen or self.remaining() <= 0:
            raise ValueError('Development ended')
        destination = Path(destination)
        with tempfile.TemporaryDirectory(prefix='c2-freeze-', dir=destination.parent) as temp:
            staged = Path(temp) / 'submission'
            await self.backend.get_directory('/workspace/session/work/submission', staged, max_bytes=5*GIB, submission=True)
            receipt = validate_submission(staged, max_bytes=5*GIB, max_files=None)
            from caesrbench.tasks.c2_common.lifecycle import accept_staged
            accept_staged(staged,destination,receipt,deadline=self.deadline)
        self.frozen = True
        self.backend._artifact_frozen = True
        return receipt

    async def execute(self, action):
        async with self._lock:
            self.sequence += 1
            began = time.monotonic()
            try:
                if action.get('type') == 'checkpoint':
                    result = dict(exit_code=0, stdout=json.dumps(await self.public_check(action.get('check_level','package'))), stderr='')
                elif action.get('type') == 'exec':
                    argv = action['argv']
                    compile_action('terminal', {'argv': argv})
                    if len(argv) == 4 and argv[:3] == ['python3', '-c', FILE_TOOL]:
                        request = json.loads(argv[3])
                        if request.get('kind') == 'inspect_image':
                            result = await self.inspect_image(request)
                        else:
                            result = await self.guest(argv, action.get('timeout_seconds'))
                    elif argv[0] == 'c2-public-test' and len(argv) == 2 and not self.config.get('flexible_resources'):
                        name = self.demo(argv[1])
                        seconds = min(action.get('timeout_seconds', self.remaining()), self.remaining())
                        result = await self.guest(['python3', '/stage/code/' + self.config['rollout_entry'],
                            '--public', '/public', '--submission', '/work/submission',
                            '--episode', '/public/demos/' + name, '--output',
                            '/work/feedback/demo-' + str(self.sequence), '--seconds', str(max(.1, seconds - 2))], seconds)
                    else:
                        result = await self.guest(argv, action.get('timeout_seconds'))
                else:
                    raise ValueError('Unsupported development action')
            except DevelopmentResourceLimit as exc:
                self.record(action, dict(exc.result, terminal=True), began)
                raise
            except BackendError as exc:
                self.record(action, dict(exit_code=1, stdout='', stderr=str(exc),
                    infrastructure_failure=True, terminal=True), began)
                raise
            except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
                if self.backend.closed or not self.backend.clean:
                    raise BackendError('Development sandbox lost') from exc
                result = dict(exit_code=1, stdout='', stderr=f'{type(exc).__name__}: {exc}')
            return self.record(action, result, began)


async def run_session(candidate, runtime, output, *, agent=None, provider_settings=None,
                      mode='rehearsal', readiness=None, factory=C2ClusterSandbox, diagnostic_seconds=None):
    candidate, output = Path(candidate), Path(output)
    config = load_config(candidate / 'task_config.json')
    declared_seconds = config['stages']['development']['seconds']
    if diagnostic_seconds is not None and (mode != 'pilot' or type(diagnostic_seconds) is not int or not 1 <= diagnostic_seconds <= min(900, declared_seconds)):
        raise ValueError('Diagnostic override requires pilot mode and 1..900 seconds within the declared budget')
    development_seconds = declared_seconds if diagnostic_seconds is None else diagnostic_seconds
    if mode == 'pilot':
        from caesrbench.tasks.c2_common.provider import resolve_launch_settings
        explicit = provider_settings or {}
        selected = resolve_launch_settings(diagnostic_seconds, **{k:explicit.get(k) for k in ('provider','model','effort')})
        provider_settings = dict(explicit, **selected)
    identity = source_identity(candidate, runtime)
    if mode not in ('pilot', 'rehearsal'):
        raise ValueError('Unknown session mode')
    if mode == 'pilot':
        if agent is not None or readiness is None:
            raise ValueError('Pilot requires a fresh provider and passing readiness receipt')
        receipt = json.loads(Path(readiness).read_text())
        if receipt.get('schema') == 'c2-technical-admission-2':
            from caesrbench.tasks.c2_common.admission import validate
            validate(receipt, identity, diagnostic=diagnostic_seconds is not None)
        else:
            if receipt.get('passed') is not True or receipt.get('identity') != identity:
                raise ValueError('Readiness does not bind current candidate/runtime/source')
            from .readiness import validate_pilot_receipt
            validate_pilot_receipt(config, candidate, receipt)
    elif agent is None:
        raise ValueError('Rehearsal requires a model-free fixture agent')
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / 'identity.json', identity)
    backend = factory(output / 'development', role='development', resources={**config['stages']['development'], 'seconds': development_seconds})
    report = dict(status='infrastructure_failed', mode=mode, task=config['task_id'], model_calls=0,
        declared_development_seconds=declared_seconds, development_budget_seconds=development_seconds,
        diagnostic_run=diagnostic_seconds is not None, official_run=False, submission_accepted=False, development_status='running', evaluation_status='not_requested')
    accepted = False
    try:
        await provision(backend, candidate, runtime, config, 'development', output / 'development_inputs')
        if mode == 'pilot':
            from caesrbench.tasks.c2_common.provider import create_agent
            agent, route = create_agent(output, provider_settings or
                dict(provider='claude-local', model='claude-opus-5-5', effort='high'), allow_live=True)
            write_json(output / 'provider_route.json', route)
        began = time.monotonic()
        tools = DevelopmentTools(backend, candidate / 'package/public', output / 'tools',
                                 deadline=began + development_seconds, config=config)
        time_budget = AgentTimeBudget(development_seconds,
            deadline=tools.deadline,clock=lambda:time.monotonic())
        feedback = None
        try:
            while tools.remaining() > 0:
                context = dict(task=config['task_id'], task_path='/public/TASK.md',
                    tool_guide='/public/DEVELOPMENT.md', remaining_seconds=tools.remaining(),
                    deadline_monotonic=tools.deadline)
                context.update(time_budget.context())
                if diagnostic_seconds is not None:
                    context['diagnostic_budget_override'] = dict(seconds=development_seconds, declared_seconds=declared_seconds,
                        instruction='This explicitly authorized short diagnostic overrides the default development duration in public documents. The fixed deadline is authoritative; submit within it. This is not a full-budget benchmark run.')
                action = await asyncio.wait_for(agent.next_action(context, feedback), tools.remaining())
                if action.get('type') == 'finish':
                    if action.get('explicit') is not True:
                        feedback = dict(exit_code=1, stdout='', stderr='Explicit submission required')
                        continue
                    try:
                        receipt = await asyncio.wait_for(tools.freeze(output / 'accepted_submission'), tools.remaining())
                    except ValueError as exc:
                        feedback = dict(exit_code=1, stdout='', stderr=str(exc))
                        continue
                    write_json(output / 'submission_receipt.json', receipt)
                    if callable(getattr(agent, 'submission_accepted', None)):
                        agent.submission_accepted(receipt)
                    accepted = True
                    report['submission_accepted'] = True
                    break
                if action.get('type') == 'stop':
                    break
                feedback = await asyncio.wait_for(tools.execute(action), tools.remaining())
            report['status'] = 'submission_accepted' if accepted else 'no_accepted_submission'
        except DevelopmentResourceLimit as exc:
            report['status'] = 'development_resource_limit'
            report['resource_failure'] = exc.result
        except asyncio.TimeoutError:
            report['status'] = 'development_timeout'
        finally:
            report['development_elapsed_seconds'] = time.monotonic() - began
            if hasattr(agent, 'freeze'):
                agent.freeze()
            audit = agent.audit_record() if hasattr(agent, 'audit_record') else {}
            report['model_calls'] = audit.get('live_provider_requests', 0)
            write_json(output / 'agent_audit.json', audit)
    finally:
        report['development_status'] = 'submitted' if accepted else report['status']
        report['evaluation_status'] = 'pending' if accepted and diagnostic_seconds is None else 'not_requested'
        report['cleanup_confirmed'] = await backend.close()
        write_json(output / 'report.json', report)
    if not report['cleanup_confirmed']:
        raise BackendError('Development Pod cleanup unconfirmed')
    if accepted and diagnostic_seconds is None:
        try:
            report['evaluation'] = await evaluate(candidate, runtime, output / 'accepted_submission', output / 'evaluation', concurrency=3, factory=factory)
            complete = report['evaluation'].get('coverage', {}).get('complete_corpus', False)
            report['evaluation_status'] = 'complete' if complete else 'incomplete'
            report['status'] = 'evaluated' if complete else 'evaluation_incomplete'
        except BaseException:
            report['evaluation_status'] = 'failed'
            write_json(output / 'report.json', report)
            raise
    if source_identity(candidate, runtime) != identity:
        raise BackendError('Candidate changed during execution')
    write_json(output / 'report.json', report)
    return report

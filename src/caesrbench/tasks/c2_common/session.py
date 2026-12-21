"""Offline development, frozen per-case simulation and private scoring in Pods."""
from caesrbench.runtime.agent_time import AgentTimeBudget
import asyncio
import json
from pathlib import Path
import shutil
import tempfile
import time
from datetime import datetime, timezone

from caesrbench.agents.common_tools import FILE_TOOL, compile_action
from caesrbench.runtime.kubernetes_backend import BackendError
from caesrbench.tasks.d4_3_cloth.cluster_tools import (ClusterDevelopmentTools as MediaTools,
                                                        DevelopmentResourceLimit)
from caesrbench.tasks.d4_1_rigid_collision.package import inventory, validate_receipt
from .cluster import C2ClusterSandbox
from .contract import (GIB, write_json, load_config, validate_submission,
                       source_identity, validate_score_report, relative, split_scores)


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


class StageTrace:
    """Bounded phase/timing evidence; never serialize commands or credentials."""
    def __init__(self, output, stage, case):
        self.output, self.stage, self.case = Path(output), stage, case
        self.started = time.monotonic()
        self.enter('provision')

    def enter(self, phase):
        self.phase = phase
        self.phase_started = time.monotonic()
        write_json(self.output / (self.stage + '_progress.json'), dict(
            stage=self.stage, case=self.case, phase=phase,
            updated_utc=datetime.now(timezone.utc).isoformat()))

    def failure(self, exc):
        write_json(self.output / (self.stage + '_error.json'), dict(
            stage=self.stage, case=self.case, phase=self.phase,
            exception_type=type(exc).__name__,
            error=str(exc)[:3000] or type(exc).__name__,
            timeout=isinstance(exc, TimeoutError),
            stage_elapsed_seconds=time.monotonic()-self.started,
            phase_elapsed_seconds=time.monotonic()-self.phase_started,
            occurred_utc=datetime.now(timezone.utc).isoformat()))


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
    trace = StageTrace(output, 'simulation', case)
    try:
        await provision(backend, candidate, runtime, config, 'simulation', output / 'simulation_inputs')
        trace.enter('stage_inputs')
        # Match development's documented location. Do not rewrite argv: commands
        # may refer to other submitted files through the same absolute prefix.
        await backend.put_directory(submission, '/workspace/session/work/submission', max_bytes=5*GIB, submission=True)
        episode = output / 'episode'
        episode.mkdir()
        for name in config['input_files']:
            source = candidate / 'package/private/cases' / case / name
            target = episode / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        await backend.put_directory(episode, '/runtime/stage/episode', max_bytes=GIB)
        seconds = config['stages']['simulation']['seconds']
        trace.enter('execute')
        result = await backend.execute(['python3', '/stage/code/' + config['rollout_entry'],
            '--public', '/public', '--submission', '/work/submission', '--episode', '/stage/episode',
            '--output', '/work/capture', '--seconds', str(max(1, seconds - 2))], seconds)
        write_json(output / 'execution.json', result)
        if result.get('cleanup_confirmed') is not True:
            raise BackendError('Unconfirmed simulation process cleanup')
        if result.get('exit_code') != 0 or result.get('error'):
            failures[case] = 'Submission execution failed or exceeded its resource allowance'
        else:
            trace.enter('collect_captures')
            remote = '/workspace/session/c2-capture'
            receipt = json.loads(await backend.trusted_exec(['/usr/bin/python3', '-c', CAPTURE, remote,
                json.dumps(config['capture_files']), str(config.get('capture_bytes', 128 * 1024**2))]))
            if not receipt['valid']:
                failures[case] = receipt['error']
            else:
                await backend.get_directory(remote, captured / case,
                    max_bytes=config.get('capture_bytes', 128 * 1024**2))
    except BaseException as exc:
        trace.failure(exc)
        raise
    finally:
        trace.enter('cleanup')
        clean = await backend.close()
        cleanup.append(dict(stage='simulation', cleanup_confirmed=clean))
        write_json(output / 'cleanup.json', cleanup)
        if not clean:
            raise BackendError('Simulation Pod cleanup unconfirmed')
    scorer = factory(output / 'scoring', role='scoring', resources=config['stages']['scoring'])
    trace = StageTrace(output, 'scoring', case)
    try:
        await provision(scorer, candidate, runtime, config, 'scoring', output / 'scoring_inputs')
        trace.enter('stage_inputs')
        package = output / 'score_package'
        shutil.copytree(candidate / 'package/public', package / 'public')
        shutil.copytree(candidate / 'package/private/cases' / case, package / 'private/cases' / case)
        await scorer.put_directory(package, '/runtime/stage/package', max_bytes=4 * GIB)
        await scorer.put_directory(captured, '/runtime/stage/captures', max_bytes=GIB)
        write_json(output / 'failures.json', failures)
        await scorer.put_file(output / 'failures.json', '/runtime/stage/failures.json')
        trace.enter('execute')
        result = await scorer.execute(['python3', '/stage/code/' + config['score_entry'],
            '--package', '/stage/package', '--captures', '/stage/captures', '--output', '/work/results',
            '--execution-failures', '/stage/failures.json'], config['stages']['scoring']['seconds'])
        write_json(output / 'scorer_execution.json', result)
        if result.get('exit_code') != 0 or result.get('error') or result.get('cleanup_confirmed') is not True:
            raise BackendError('Private scorer failed: ' + str(result.get('stderr', ''))[-2000:])
        trace.enter('collect_results')
        await scorer.get_directory('/workspace/session/work/results', output / 'results', max_bytes=64 * 1024**2)
        report = json.loads((output / 'results/report.json').read_text())
        validate_score_report(report, [case])
    except BaseException as exc:
        trace.failure(exc)
        raise
    finally:
        trace.enter('cleanup')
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
    await asyncio.to_thread(validate_receipt, candidate / 'package')
    await asyncio.to_thread(validate_submission, submission)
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
                    message = str(exc) or type(exc).__name__
                    stage_errors = {stage: json.loads(p.read_text())
                                    for stage in ('simulation', 'scoring')
                                    if (p := path / (stage + '_error.json')).exists()}
                    write_json(path / 'infrastructure_error.json',
                               dict(type=type(exc).__name__, error=message, attempt=attempt+1,
                                    stage_errors=stage_errors))
                    cleanup_path = path / 'cleanup.json'
                    clean = json.loads(cleanup_path.read_text()) if cleanup_path.exists() else []
                    attempts.append(dict(directory=str(path), infrastructure_error=message,
                                         exception_type=type(exc).__name__, stage_errors=stage_errors,
                                         cleanup=clean, retry_allowed=bool(clean) and
                                         all(row.get('cleanup_confirmed') is True for row in clean)
                                         and attempt < 2))
                    write_json(output / (case + '-attempts.json'), attempts)
                    # A candidate failure is a scored result, never an exception.
                    # Only clean infrastructure failures may receive fresh Pods.
                    if not clean or not all(row.get('cleanup_confirmed') is True for row in clean) or attempt == 2:
                        raise
                else:
                    attempts.append(dict(directory=str(path), success=True))
                    write_json(output / (case + '-attempts.json'), attempts)
                    return result
    results = await asyncio.gather(*(one(case) for case in ids), return_exceptions=True)
    errors = [str(r) or type(r).__name__ for r in results if isinstance(r, BaseException)]
    if errors:
        write_json(output / 'infrastructure_errors.json', errors)
        raise BackendError('Evaluation infrastructure failed: ' + '; '.join(errors)[:3000])
    rows = [r['cases'][0] for r in results]
    score = sum(row['score'] for row in rows) / len(rows)
    report = dict(status='evaluated', task=config['task_id'], evaluated_cases=len(ids), cases=rows,
        score=score, score_percent=100 * score, all_stages_cluster=True,
        cleanup_confirmed=all(s['cleanup_confirmed'] for r in results for s in r['stage_cleanup']),
        complete_corpus=ids == config['cases'])
    from caesrbench.tasks.c2_common.corpus import report_metadata
    report.update(report_metadata(config))
    if config.get('corpus_version'):
        from caesrbench.tasks.c2_common.reporting import attach_scores
        attach_scores(report, config, task_id=config['task_id'])
    if config.get('corpus_version'):
        report['overall_score'] = score if report['complete_corpus'] else None
    validate_score_report(report, ids)
    if config.get('case_splits'):
        report['splits'] = split_scores(report, config)
    write_json(output / 'report.json', report)
    return report


class DevelopmentTools(MediaTools):
    """Reuse bounded image transport; all ordinary commands remain guest commands."""
    def __init__(self, backend, public, output, *, deadline, config):
        super().__init__(backend, public, output, deadline=deadline)
        self.config = config

    async def guest(self, argv, seconds=None):
        return await super().guest(argv, seconds)

    async def public_check(self, level="interface"):
        if level not in ('package', 'interface'):
            raise ValueError('Unknown submission check level')
        with tempfile.TemporaryDirectory(prefix='c2-check-', dir=self.output) as temp:
            destination = Path(temp) / 'submission'
            await self.backend.get_directory('/workspace/session/work/submission', destination, max_bytes=5*GIB, submission=True)
            receipt = validate_submission(destination)
            startup = await self.startup_check() if level == "interface" else dict(performed=False)
            return dict(valid=startup.get('valid', True), files=len(receipt['files']),
                        startup=startup, correctness_evaluated=False, requested_level=level, checked=['package']+(['startup interface'] if startup.get('performed') else []), not_checked=['full rollout','accuracy'], interface_checked=startup.get('performed',False))

    async def startup_check(self):
        """Public initial frame plus one step; charged to development, no truth."""
        demo = self.config.get('startup_check_demo')
        if demo is None:
            return dict(performed=False)
        name = self.demo(demo)
        seconds = self.remaining()
        if seconds <= 32:
            return dict(performed=False, valid=False, error='Insufficient time for startup check')
        import uuid
        result = await self.guest(['python3', '/stage/code/' + self.config['rollout_entry'],
            '--public', '/public', '--submission', '/work/submission',
            '--episode', '/public/demos/' + name, '--output',
            '/work/feedback/startup-' + uuid.uuid4().hex,
            '--seconds', str(seconds - 2), '--startup-only'], seconds)
        try:
            summary = json.loads(result.get('stdout', '').strip().splitlines()[-1])
        except (ValueError, IndexError):
            summary = dict(error='Startup did not return a summary')
        valid = (result.get('exit_code') == 0 and summary.get('completed') is True
                 and summary.get('valid_frames') == 2 and not summary.get('failures'))
        return dict(performed=True, valid=valid, demo=name, summary=summary,
                    exit_code=result.get('exit_code'), stderr=result.get('stderr', '')[-4096:])

    async def freeze(self, destination):
        if self.frozen or self.remaining() <= 0:
            raise ValueError('Development ended')
        destination = Path(destination)
        with tempfile.TemporaryDirectory(prefix='c2-freeze-', dir=destination.parent) as temp:
            staged = Path(temp) / 'submission'
            await self.backend.get_directory('/workspace/session/work/submission', staged, max_bytes=5*GIB, submission=True)
            receipt = validate_submission(staged)
            startup = await self.startup_check()
            if startup.get('valid') is False:
                raise ValueError('Submission startup failed: ' + json.dumps(startup))
            if self.remaining() <= 0:
                raise TimeoutError("Development deadline reached during finalization")
            from caesrbench.tasks.c2_common.lifecycle import accept_staged
            accept_staged(staged, destination, receipt, deadline=self.deadline)
        self.frozen = True
        self.backend._artifact_frozen = True
        return receipt

    async def execute(self, action):
        async with self._lock:
            self.sequence += 1
            began = time.monotonic()
            try:
                if action.get('type') == 'checkpoint':
                    checked = await self.public_check(action.get('check_level', 'interface'))
                    result = dict(exit_code=0 if checked['valid'] else 1,
                                  stdout=json.dumps(checked), stderr='')
                elif action.get('type') == 'exec':
                    argv = action['argv']
                    compile_action('terminal', {'argv': argv})
                    if len(argv) == 4 and argv[:3] == ['python3', '-c', FILE_TOOL]:
                        request = json.loads(argv[3])
                        if request.get('kind') == 'inspect_image':
                            result = await self.inspect_image(request)
                        else:
                            result = await self.guest(argv, action.get('timeout_seconds'))
                    elif argv[0] == 'c2-public-test' and len(argv) == 2:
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
    identity = await asyncio.to_thread(source_identity, candidate, runtime)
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
    elif agent is None:
        raise ValueError('Rehearsal requires a model-free fixture agent')
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / 'identity.json', identity)
    backend = factory(output / 'development', role='development', resources={**config['stages']['development'], 'seconds':development_seconds})
    report = dict(status='infrastructure_failed', mode=mode, task=config['task_id'], model_calls=0, declared_development_seconds=declared_seconds, development_budget_seconds=development_seconds, diagnostic_run=diagnostic_seconds is not None, official_run=False, submission_accepted=False, development_status='running', evaluation_status='not_requested')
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
                    context['diagnostic_budget_override'] = dict(seconds=development_seconds, declared_seconds=declared_seconds, instruction='This short diagnostic overrides the public formal development budget; submit within the original fixed deadline.')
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
    if await asyncio.to_thread(source_identity, candidate, runtime) != identity:
        raise BackendError('Candidate changed during execution')
    write_json(output / 'report.json', report)
    return report

"""Online coding-agent lifecycle; accepted live actions are the submission."""
from caesrbench.runtime.agent_time import AgentTimeBudget
from caesrbench.tasks.c3_common.report_schema import measured
import asyncio
from caesrbench.tasks.c3_common.finalization import guidance
import json
from pathlib import Path
import time

from caesrbench.agents.common_tools import FILE_TOOL, compile_action
from caesrbench.runtime.kubernetes_backend import BackendError
from caesrbench.tasks.d4_3_cloth.cluster_tools import ClusterDevelopmentTools, DevelopmentResourceLimit
from caesrbench.tasks.c3_common.session import PairedSession


class OnlineTools(ClusterDevelopmentTools):
    async def guest(self,argv,seconds=None):
        if getattr(self.backend,'process_session',None) is None:
            return await super().guest(argv,seconds)
        budget=self.remaining() if seconds is None else min(seconds,self.remaining())
        if budget<=0:raise TimeoutError('Development deadline reached')
        if self.backend.closed or not self.backend.clean:raise BackendError('Development sandbox unavailable')
        result=await self.backend.execute(argv,budget)
        if result.get('status')=='resource_limit' or result.get('resource_failure'):
            raise DevelopmentResourceLimit(result)
        return result

    def record(self,action,result,started):
        recorded=super().record(action,result,started)
        totals=getattr(self,'timing_totals',{'tools':0,'tool_wall_s':0.,'isolated_command_s':0.,
                                          'orchestration_outside_command_s':0.,'workspace_monitor_s':0.})
        totals['tools']+=1;totals['tool_wall_s']+=recorded['runtime_seconds']
        for key in ('isolated_command_s','orchestration_outside_command_s','workspace_monitor_s'):
            totals[key]+=result.get('timing',{}).get(key,0.) or 0.
        self.timing_totals=totals
        (self.output/'timing.json').write_text(json.dumps({'totals':totals,
            'note':'Nested/overlapping spans, not additive. Isolated time includes SDK waits. No budget compensation.'},indent=2)+'\n')
        return recorded

    async def execute(self, action):
        async with self._lock:
            self.sequence += 1
            began = time.monotonic()
            if action.get('type') != 'exec':
                return self.record(action,dict(exit_code=1,stdout='',stderr='Only terminal/file/image tools are supported.'),began)
            argv = action['argv']
            compile_action('terminal',{'argv':argv})
            if len(argv)==4 and argv[:3]==['python3','-c',FILE_TOOL]:
                request=json.loads(argv[3])
                if request.get('kind')=='inspect_image':
                    result=await self.inspect_image(request)
                else:result=await self.guest(argv)
            else:result=await self.guest(argv)
            return self.record(action,result,began)


class OnlineEpisodeEnded(Exception):
    def __init__(self,status):self.status=status


async def wait_live_operation(operation, session, *, interval=2.):
    """Notice background SDK termination while an operation/provider is pending."""
    pending=asyncio.ensure_future(operation)
    try:
        while True:
            done,_=await asyncio.wait({pending},timeout=interval)
            if done:return pending.result()
            status=await session.online_status()
            if status['ended']:raise OnlineEpisodeEnded(status)
    finally:
        if not pending.done():pending.cancel()
        await asyncio.gather(pending,return_exceptions=True)


async def run_session(public,private,runtime,output,*,agent,seconds=6000,
                      factory=PairedSession,agent_node='auto',simulator_node='auto',task_id):
    """The caller constructs the provider only after readiness admission.

    Tests inject a scripted agent. Arbitrary agent computation always uses the
    allocated gVisor guest; no local executable is accepted as a shortcut.
    """
    output=Path(output)
    session=factory(output,task_id=task_id,public=public,private=private,runtime=runtime,
                    seconds=seconds,agent_node=agent_node,simulator_node=simulator_node)
    report=dict(task_id=task_id,status='infrastructure_failed',model_calls=0)
    from caesrbench.tasks.c3_common.timing import TimedAgent
    agent=TimedAgent(agent,report)
    began = deadline = active_ended = None
    stage = 'provisioning'
    failure = None

    def error_record(exc):
        chain, seen = [], set()
        current = exc
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            chain.append({'error_type': type(current).__name__,
                          'message': str(current) or type(current).__name__})
            current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
        return {'error_type': type(exc).__name__,
                'error': type(exc).__name__ + ': ' + (str(exc) or type(exc).__name__),
                'exception_chain': chain}

    try:
        await measured(report, 'provisioning', session.prepare)
        deadline = getattr(session, 'deadline_monotonic', time.monotonic() + seconds)
        began = deadline - seconds
        stage = 'agent_execution'
        tools = OnlineTools(session.agent, public, output / 'tools', deadline=deadline)
        feedback = None
        reason = 'stage_timeout'
        outcome = 'evaluated'
        from caesrbench.tasks.c3_common import wave1_profiles
        checkpoint_profile=json.loads((Path(public)/'task.json').read_text()).get('profile') if (Path(public)/'task.json').exists() else None
        checkpoint_online=wave1_profiles.online_checkpoints(checkpoint_profile)
        automatic_end=wave1_profiles.automatic_online_end(checkpoint_profile)
        time_budget=AgentTimeBudget(seconds,deadline=deadline,clock=lambda:time.monotonic(),submission=False)
        try:
            while tools.remaining() > 0:
                stage = 'agent_execution'
                context = dict(task=task_id, finalization_guidance=guidance(task_id, seconds=seconds), task_path='/public/TASK.md', tool_guide='/public/INTERFACE.md',
                               remaining_seconds=tools.remaining(), deadline_monotonic=tools.deadline)
                context.update(time_budget.context())
                if checkpoint_online:
                    context['finalization_guidance']=wave1_profiles.task_module(checkpoint_profile).FINALIZATION_GUIDANCE
                operation=agent.next_action(context, feedback)
                if checkpoint_profile in ('d71-mixer-quick-service-dev-v1','d73-bdouble-checkpoints-online-dev-v4','d75-g1-table-tennis-online-dev-v12'):operation=wait_live_operation(operation,session)
                action = await asyncio.wait_for(operation, tools.remaining())
                if action.get('type') in ('finish', 'stop'):
                    reason = 'finish' if action.get('type') == 'finish' else 'agent_stop'
                    break
                stage = 'tool_execution'
                operation=tools.execute(action)
                if checkpoint_profile in ('d71-mixer-quick-service-dev-v1','d73-bdouble-checkpoints-online-dev-v4','d75-g1-table-tennis-online-dev-v12'):operation=wait_live_operation(operation,session)
                feedback = await asyncio.wait_for(operation, tools.remaining())
                if automatic_end:
                    status=await asyncio.wait_for(session.online_status(), tools.remaining())
                    if status['ended']:
                        reason=status['reason']
                        if not status['valid']:outcome='infrastructure_failed'
                        break
            else:
                outcome = 'resource_limit'
        except OnlineEpisodeEnded as exc:
            reason=exc.status['reason']
            if not exc.status['valid']:outcome='infrastructure_failed'
        except (asyncio.TimeoutError, DevelopmentResourceLimit) as exc:
            remaining = max(0., deadline - time.monotonic())
            # Only the active loop can expire the agent budget. A timeout
            # raised by a control operation before that deadline is not a score.
            if isinstance(exc, asyncio.TimeoutError) and remaining > 0.:
                raise
            report.update(error_record(exc))
            report.update(failure_stage=stage, remaining_seconds_at_failure=remaining)
            outcome = 'resource_limit'
            if isinstance(exc, DevelopmentResourceLimit):
                report['resource_failure'] = exc.result
                reason = 'resource_limit'
        active_ended = time.monotonic()
        # Finalization/collection are outside active execution. Even after the
        # deadline their failures are infrastructure failures, never scored.
        stage = 'finalize'
        await measured(report, 'finalize', session.finalize, reason)
        stage = 'collect'
        report['result'] = await measured(report, 'collect', session.collect)
        if automatic_end and report['result'].get('valid') is False:
            outcome='infrastructure_failed'
        report['status'] = outcome
    except BaseException as exc:
        failure = exc
        report.update(error_record(exc))
        report.update(status='infrastructure_failed', failure_stage=stage,
                      remaining_seconds_at_failure=None if deadline is None else max(0., deadline-time.monotonic()))
        report.pop('result', None)
    finally:
        if began is not None:
            report['elapsed_seconds'] = (active_ended if active_ended is not None else time.monotonic()) - began
        try:
            if hasattr(agent, 'freeze'): agent.freeze()
            audit = agent.audit_record() if hasattr(agent, 'audit_record') else {}
            report['model_calls'] = audit.get('live_provider_requests', 0)
            report['agent_audit'] = audit
        except BaseException as exc:
            report['agent_audit_error'] = error_record(exc)
            if failure is None:
                failure = exc
                report.update(error_record(exc), status='infrastructure_failed', failure_stage='agent_audit')
                report.pop('result', None)
        try:
            report['cleanup_confirmed'] = await measured(report, 'cleanup', session.close)
            if not report['cleanup_confirmed']:
                raise BackendError('C3 allocation cleanup unconfirmed')
        except BaseException as exc:
            report['cleanup_confirmed'] = False
            report['cleanup_error'] = error_record(exc)
            if failure is None:
                failure = exc
                report.update(error_record(exc), failure_stage='cleanup')
            report['status'] = 'infrastructure_failed'
            report.pop('result', None)
        from caesrbench.tasks.c3_common.reporting import write_timing_summary
        write_timing_summary(output, report, task_id=task_id)
        try:
            output.mkdir(parents=True, exist_ok=True)
            (output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
        except Exception as exc:
            if failure is None:
                failure = exc
            else:
                failure.add_note('Report persistence failed: ' + type(exc).__name__ + ': ' + str(exc))
    if failure is not None:
        raise failure
    return report

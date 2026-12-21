"""Operator-only accounting from existing receipts; never performs simulator I/O."""
import json
import re
from collections import Counter
from pathlib import Path

ACCOUNTING = ('Nested/overlapping spans: tool time includes command/RPC time; RPC includes service '
              'and transport; service includes physics/rendering. Do not sum columns or infer missing time. '
              'Isolated command includes startup, cleanup and SDK waits, not pure agent compute. '
              'Transport/serialization/wait residual is not pure network latency. Model time includes '
              'harness/provider waits, not isolated inference. Discards are not necessarily infrastructure '
              'faults. No latency refunds. Development excludes provisioning and independent evaluation.')


def timing_summary(directory, report, *, task_id='D7.0'):
    directory = Path(directory)
    errors = []

    def read(path):
        try:
            value = json.loads(path.read_text())
            if not isinstance(value, dict):
                raise ValueError('Expected JSON object')
            return value
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            errors.append({'path': str(path.relative_to(directory)), 'error': type(exc).__name__ + ': ' + str(exc)})
            return {}

    session = directory / 'development' if task_id in ('D8.0','D9.0') else directory
    rpc = read(session / 'rpc-timing.json').get('totals', {})
    world = read(session / 'world-timing.json')
    tools = read(directory / 'tools/timing.json').get('totals', {})
    audit = report.get('agent_audit') or {}
    events = audit.get('events')
    kinds = Counter(e.get('kind') for e in events or [])
    summary = {
        'schema_version': 'c3-timing-summary-v2', 'task_id': task_id,
        'active_elapsed_s': report.get('active_development_elapsed_s', report.get('development_elapsed_s', report.get('elapsed_seconds'))),
        'model_and_harness_s': report.get('timing', {}).get('model_and_harness_s'),
        **{k: tools.get(k) for k in ('tool_wall_s', 'isolated_command_s', 'workspace_monitor_s',
                                    'orchestration_outside_command_s')},
        'rpc_roundtrip_s': rpc.get('roundtrip_s'), 'rpc_service_s': rpc.get('service_s'),
        'transport_serialization_wait_s': rpc.get('transport_serialization_wait_s'),
        'physics_and_scoring_s': world.get('physics_and_scoring_s'),
        'render_and_sensor_s': world.get('render_and_sensor_s'),
        'provider_events': {
            'incomplete_responses_discarded': kinds['incomplete_response_discarded'] if events is not None else None,
            'discard_reasons': dict(Counter(e.get('reason', 'unspecified') for e in events
                if e.get('kind') == 'incomplete_response_discarded')) if events is not None else None,
            'context_compactions': kinds['context_compacted'] if events is not None else None},
        'phase_wall_s': {name:report.get('phase_wall_s', {}).get(name) for name in
            ('provisioning','submission_transfer','submission_validation','submission_freeze','finalize','collect','cleanup')},
        'accounting': ACCOUNTING, 'measurement_errors': errors}
    if task_id == 'D8.0':
        evaluation = report.get('evaluation') or read(directory / 'evaluation/allocation-report.json')
        replay = evaluation.get('replay') or read(directory / 'evaluation/replay.json')
        summary['evaluation'] = {
            'status': evaluation.get('status', 'infrastructure_failed'
                                     if report.get('failure_stage') == 'evaluation' else None),
            'total_wall_s': report.get('evaluation_total_wall_s'),
            'replay_and_collection_wall_s': evaluation.get('elapsed_replay_wall_s'),
            'trusted_replay_wall_s': replay.get('elapsed_wall_s'),
            'physics_and_scoring_s': replay.get('timing', {}).get('physics_and_scoring_s'),
            'render_and_sensor_s': replay.get('timing', {}).get('render_and_sensor_s'),
            'note': 'Separate from development budget; total includes evaluation provisioning and cleanup. '
                    'Replay/collection and trusted replay are nested spans. No model or tool execution.'}
    if task_id == 'D9.0':
        def execution(path):
            data=read(path/'report.json')
            policy=data.get('policy') or read(path/'policy-result.json')
            session_data=read(path/'session/session.json')
            return {'path':str(path.relative_to(directory)), 'status':data.get('status',policy.get('status')),
                    'termination_reason':data.get('result',{}).get('termination_reason'),
                    'policy_lifetime_s':policy.get('elapsed_policy_s'),
                    'initialization_s':policy.get('initialization_s'),
                    'callbacks':policy.get('callback_seconds'),
                    'rpc':policy.get('simulator_rpc_timing'),
                    'world':session_data.get('simulator_timing'),
                    'cleanup_confirmed':data.get('cleanup_confirmed'),
                    'complete':bool(data and policy)}
        summary['trials']=[execution(p) for p in sorted((directory/'tools').glob('policy-trial-*')) if p.is_dir()]
        final_directory=report.get('final_evaluation_directory','evaluation')
        if not isinstance(final_directory,str) or not re.fullmatch(r'evaluation(?:_retry_[0-9]{2})?',final_directory):
            raise ValueError('Invalid final evaluation directory')
        summary['evaluation']={'total_wall_s':report.get('evaluation_total_wall_s'),
            'cases':[execution(p) for p in sorted((directory/final_directory/'cases').glob('*')) if p.is_dir()],
            'budget_scope':'Independent per case; excluded from active development'}
    return summary


def write_timing_summary(directory, report, *, task_id='D7.0'):
    """Best effort diagnostics must not replace an active run exception."""
    try:
        from .report_schema import result_summary
        report['result_summary'] = result_summary(report, task_id)
        summary = timing_summary(directory, report, task_id=task_id)
        report['timing_summary'] = summary
        (Path(directory) / 'timing-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        return summary
    except Exception as exc:
        report['timing_summary_error'] = type(exc).__name__ + ': ' + str(exc)
        return None

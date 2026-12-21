"""Common contract for the five current D9 tasks."""
from pathlib import Path
from .d9_gateway import Gateway
from .d9_feedback import FeedbackConfig
from .interface_spec import InterfaceSpec

PROTOCOL = 'd9-agent-simulator-v1'


class SharedSpec(InterfaceSpec):
    def observation_schema(self):
        out=InterfaceSpec.observation_schema(self)
        out['feedback']=dict(terminated='Always: current episode ended',can_continue='Always: further forward actions allowed',
            success='Optional: task_success',
            subgoals='Optional: task_progress',termination_reason='Generic task_ended unless task_failure_details enabled')
        return out


def configure(namespace):
    """Attach the common contract to one self-contained current task adapter."""
    task_id, profile = namespace['TASK_ID'], namespace['PROFILE']
    base_world, base_public_spec = namespace['World'], namespace['public_spec']
    namespace.update(D9_SHARED_PROTOCOL=PROTOCOL, CONTENT_VERSION=namespace.get("CONTENT_VERSION", "2026-10-29-current"),
        ASYNC_POLICY_CONTROL=True, DEVELOPMENT_WALL_ONLY=True,
        POLICY_TERMINAL_NOTIFICATION=True, POLICY_ALLOW_BATCHED_ACTIONS=True,
        RETURN_FINAL_OBSERVATION=True, EVALUATION_CASES_PER_SESSION=1, Gateway=Gateway,
        POLICY_LIMITS=dict(init_s=60., callback_s=10., lifetime_s=6000.),
        PUBLIC_CLIENT_FILE=Path(__file__).with_name('d9_client.py'),
        INFORMATION_BOUNDARY='Declared sensors and configured task feedback only; no private pose/map; no runtime efficiency or total score.')

    class World(base_world):
        def feedback(self):
            out = super().feedback()
            code = getattr(self.task, 'failure', None) or getattr(self.task, 'invalid_reason', None) or self.termination_reason
            if 'failure' not in out:
                out['failure'] = code
            return out

        def public_case(self):
            out = dict(super().public_case())
            out['profile'] = profile
            return out

    World.spec = namespace['SPEC']
    if 'validate_observation_options' in namespace:
        World.validate_observation_options = staticmethod(namespace['validate_observation_options'])
    namespace['World'] = World

    def public_spec():
        out = base_public_spec()
        out.update(profile=profile, protocol=PROTOCOL, feedback_defaults=FeedbackConfig().to_dict())
        return out

    namespace['public_spec'] = public_spec


def aggregate(profile, rows, names, dev_names):
    from .policy_runner import aggregate as standard
    rows=list(rows)
    if any(r.get('infrastructure_error') or r.get('status') in ('infrastructure_error','simulator_failure','transport_error') for r in rows):
        raise ValueError('Infrastructure-invalid case cannot be aggregated as a policy score')
    out=standard(profile,rows,expected_cases=names)
    for label,group in [('dev',set(dev_names)),('hidden',set(names)-set(dev_names))]:
        part=[r for r in rows if r['case'] in group]
        out[label]=dict(cases=len(part),score=sum(r['score'] for r in part)/len(part),
            success_rate=sum(bool(r['success']) for r in part)/len(part))
    out['success_rate']=sum(bool(r['success']) for r in rows)/len(rows)
    return out


def instructions(module, config=None):
    config=FeedbackConfig.parse(config).to_dict()
    return (module.PUBLIC_GOAL+'\nRead TASK.md, INTERFACE.md and EVALUATION.md for all task rules and legal action ranges. '
        'Develop one reusable policy on dev_1/dev_2/dev_3. Final evaluation uses those three plus three hidden cases, equally weighted, '
        'with anonymous identities and fresh processes/files per case. All variation ranges are public; per-case truth is not supplied. '
        'Use step or execute; batches return only the final executed state. Success does not automatically stop. '
        'run_policy(path,max_steps) freezes your code and starts asynchronously FROM CURRENT STATE, without reset. '
        'Use run_status/stop_run; while running the policy owns the sole episode. After completion, manual operations can resume. '
        'Each policy run has new memory; rewind restores simulator history only. '
        'Development uses only its wall-clock budget. Reminders every 20 minutes and at 10 minutes remaining; use get_time. '
        'Use the final 10 minutes to package, briefly validate and explicitly submit. No automatic submission. '
        'Invalid submissions may be corrected before deadline. Final evaluation prohibits reset/rewind. '
        f'Final limit: {module.POLICY_CASE_TICKS} actions per case; initialization 60 s and callback 10 s timeouts. '
        'Read /public/feedback.json for the fixed run-specific feedback switches. Sensors/basic execution receipts/interface errors always available. '
        'task_success controls overall success; task_progress controls checkpoint states; task_failure_details controls task failure explanations. '
        'All numerical scores (including completion points and deltas) are NEVER returned to coding agent or policy. Failure explanations never add measured force, distance, pose or threshold excess values; public rule constants remain available. Optimize efficiency using the public rules. '
        'Rewind is available in development only when allow_rewind is true; its lower-level API enforces this too. '
        'Both coding agent and all policy executions have identical feedback visibility. Policies compute locally in the isolated runtime; external model APIs are unavailable.')

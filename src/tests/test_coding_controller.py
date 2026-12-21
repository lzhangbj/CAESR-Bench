import asyncio
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from caesrbench.runtime.coding_controller import MAIN, run_mock_session
from caesrbench.runtime.deadline_notifications import DeadlineNotifications


def submission_files():
    return {
        'main.py': MAIN.encode(),
        'summary.md': b'Implemented doubling; this is an infrastructure fixture.',
        'vendor/caesrbench_fixture_helper/__init__.py': b'def double(value):\n    return value * 2\n',
        'submission.json': json.dumps({
            'task': 'fixture.offline_double', 'entrypoint': ['python3', 'main.py'],
            'dependency': 'caesrbench-fixture-helper==0.1.0'}).encode(),
    }


class FakeSandbox:
    def __init__(self, directory, *, phase_seconds, wheel, owner, profile=None):
        self.directory = directory
        self.phase_seconds = phase_seconds
        self.owner = owner
        self.grading = directory.name == 'backend-grading'
        self.files = submission_files()
        self.prepared = False
        self.closed = 0
        self.commands = []
        self.staged = None
        self.collect_calls = 0

    async def prepare(self):
        self.prepared = True
        return {'fixture': True, 'phase': 'grading' if self.grading else 'development'}

    async def provision_public(self, files):
        self.public_files=dict(files)
        return {'status':'public_ready'}

    async def execute(self, argv, seconds):
        self.commands.append((argv, seconds))
        if self.grading:
            return {'exit_code': 0, 'stdout': json.dumps({'value': 2 * int(argv[-1])}), 'stderr': ''}
        return {'exit_code': 0, 'stdout': 'public self-test output', 'stderr': ''}

    async def collect(self):
        self.collect_calls += 1
        if self.owner.collect_hook:
            return await self.owner.collect_hook(self)
        return dict(self.files)

    async def stage(self, files):
        self.staged = dict(files)
        return {'staged': True}

    async def close(self):
        self.closed += 1
        return self.owner.cleanup_ok


class FakeFactory:
    def __init__(self, *, cleanup_ok=True, collect_hook=None):
        self.instances = []
        self.cleanup_ok = cleanup_ok
        self.collect_hook = collect_hook

    def __call__(self, directory, **kwargs):
        sandbox = FakeSandbox(directory, owner=self, **kwargs)
        self.instances.append(sandbox)
        return sandbox


class ScriptedAgent:
    def __init__(self, actions):
        self.actions = list(actions)
        self.requests = []

    async def next_action(self, context, feedback):
        self.requests.append(copy.deepcopy({'context': context, 'feedback': feedback}))
        action = self.actions.pop(0)
        if callable(action):
            return await action()
        return action


class CodingControllerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'artifacts'

    def tearDown(self):
        self.tmp.cleanup()

    def events(self, result):
        path = Path(result['archive']) / 'traces/events.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()]

    async def run_session(self, factory, agent, **kwargs):
        return await run_mock_session(self.root, factory, agent=agent,
                                      development_seconds=kwargs.pop('development_seconds', 10),
                                      grading_seconds=5, **kwargs)

    async def test_disclosed_action_limit_matches_freeze_and_preserves_snapshot(self):
        factory=FakeFactory()
        agent=ScriptedAgent([{'type':'checkpoint'}, {'type':'exec','argv':['true']}])
        agent.public_limits=lambda: {'provider_requests':7,'retries_per_generation':1}
        result=await self.run_session(factory,agent,max_actions=2)
        budget=json.loads(factory.instances[0].public_files['budget.json'])
        self.assertEqual(budget['controller_limits']['actions'],2)
        self.assertEqual(budget['agent_limits'],agent.public_limits())
        self.assertEqual(len(agent.requests),2)
        for index,request in enumerate(agent.requests):
            self.assertEqual(request['context']['controller_limits'],budget['controller_limits'])
            self.assertEqual(request['context']['controller_action_budget']['remaining'],2-index)
        self.assertEqual(result['status'],'completed')
        self.assertIn('controller_action_budget_exhausted',[e['kind'] for e in self.events(result)])
        archived=Path(result['archive'])/'public-bundle/budget.json'
        self.assertEqual(json.loads(archived.read_text()),budget)

    async def test_invalid_action_limits_rejected_before_provisioning(self):
        factory=FakeFactory()
        for value in (0,-1,True,1.5,100001):
            with self.assertRaises(ValueError):
                await self.run_session(factory,ScriptedAgent([]),max_actions=value)
        self.assertEqual(factory.instances,[])

    async def test_success_freezes_before_fresh_grading_without_agent_feedback(self):
        factory = FakeFactory()
        agent = ScriptedAgent([{'type': 'exec', 'argv': ['public-test']},
                               {'type': 'checkpoint'}, {'type': 'finish'}])
        result = await self.run_session(factory, agent)
        self.assertEqual(result['status'], 'completed', result)
        self.assertTrue(result['fixture_passed'])
        self.assertTrue(result['cleanup_confirmed'])
        self.assertEqual(len(factory.instances), 2)
        dev, grader = factory.instances
        self.assertIsNot(dev, grader)
        self.assertTrue(dev.prepared and grader.prepared)
        self.assertGreaterEqual(dev.closed, 1)
        self.assertGreaterEqual(grader.closed, 1)
        self.assertEqual(grader.staged, submission_files())
        self.assertEqual(len(agent.requests), 3)
        self.assertEqual(agent.requests[1]['feedback']['stdout'], 'public self-test output')
        self.assertEqual(agent.requests[2]['feedback']['status'], 'structurally_valid')
        self.assertNotIn('hidden_results', json.dumps(agent.requests))
        self.assertEqual([int(command[0][-1]) for command in grader.commands], [7, -3])
        events = self.events(result)
        kinds = [event['kind'] for event in events]
        self.assertEqual(kinds.count('checkpoint_accepted'), 1)
        self.assertLess(kinds.index('agent_request'), kinds.index('submission_frozen'))
        self.assertNotIn('agent_request', kinds[kinds.index('submission_frozen') + 1:])
        snapshot = Path(result['archive']) / 'submission' / result['artifact_digest'] / 'files'
        self.assertEqual((snapshot / 'main.py').read_bytes(), MAIN.encode())

    async def test_invalid_submission_feedback_and_no_grader(self):
        async def invalid(_):
            return {'main.py': b'not the required package'}
        factory = FakeFactory(collect_hook=invalid)
        agent = ScriptedAgent([{'type': 'checkpoint'}, {'type': 'finish'}])
        result = await self.run_session(factory, agent)
        self.assertEqual(result['status'], 'agent_failed')
        self.assertEqual(result['reason'], 'missing_valid_submission')
        self.assertEqual(agent.requests[1]['feedback']['status'], 'invalid_submission')
        self.assertIsNone(result['artifact_digest'])
        self.assertEqual(len(factory.instances), 1)

    async def test_cleanup_failure_is_infrastructure_failure(self):
        factory = FakeFactory(cleanup_ok=False)
        agent = ScriptedAgent([{'type': 'finish'}])
        result = await self.run_session(factory, agent)
        self.assertEqual(result['status'], 'infrastructure_failed')
        self.assertEqual(result['reason'], 'cleanup_unconfirmed')
        self.assertFalse(result['cleanup_confirmed'])
        self.assertFalse(result['fixture_passed'])
        self.assertEqual(len(factory.instances), 1, 'Never grade before development cleanup')

    async def test_expiry_during_agent_call_produces_no_submission(self):
        async def slow_action():
            await asyncio.sleep(1)
            return {'type': 'finish'}
        factory = FakeFactory()
        agent = ScriptedAgent([slow_action])
        result = await self.run_session(factory, agent, development_seconds=0.05)
        self.assertEqual(result['status'], 'agent_failed', result)
        self.assertEqual(result['reason'], 'missing_valid_submission')
        self.assertIsNone(result['artifact_digest'])
        self.assertEqual(factory.instances[0].collect_calls, 0)
        self.assertNotIn('checkpoint_accepted', [e['kind'] for e in self.events(result)])

    async def test_expiry_after_checkpoint_retains_frozen_artifact(self):
        # A clock jump at the second agent action models a long call without
        # depending on filesystem speed for the first snapshot's publication.
        import time
        now = [time.monotonic()]
        notices = DeadlineNotifications(600, monotonic=lambda: now[0])
        async def expired_action():
            now[0] += 601
            return {'type': 'exec', 'argv': ['must-not-run']}
        factory = FakeFactory()
        agent = ScriptedAgent([{'type': 'checkpoint'}, expired_action])
        with patch('caesrbench.runtime.coding_controller.DeadlineNotifications', return_value=notices):
            result = await self.run_session(factory, agent, development_seconds=600)
        self.assertEqual(result['status'], 'completed', result)
        self.assertIsNotNone(result['artifact_digest'])
        self.assertEqual(factory.instances[0].commands, [])
        self.assertEqual(factory.instances[0].collect_calls, 1)
        self.assertEqual(factory.instances[1].staged, submission_files())

    async def test_short_session_first_request_announces_actual_budget(self):
        agent = ScriptedAgent([{'type': 'finish'}])
        result = await self.run_session(FakeFactory(), agent)
        notices = agent.requests[0]['context']['notices']
        self.assertEqual([notice['kind'] for notice in notices],
                         ['initial_deadline'])
        self.assertIn('explicit submit', notices[0]['message'])
        self.assertIn('get_time', notices[0]['message'])
        self.assertLessEqual(notices[0]['remaining_seconds'], 10)
        self.assertTrue(result['cleanup_confirmed'])

    async def test_expiry_during_collection_never_publishes_late_files(self):
        async def slow_collect(sandbox):
            await asyncio.sleep(1)
            return dict(sandbox.files)
        factory = FakeFactory(collect_hook=slow_collect)
        agent = ScriptedAgent([{'type': 'finish'}])
        result = await self.run_session(factory, agent, development_seconds=0.05)
        self.assertIsNone(result['artifact_digest'])
        self.assertEqual(result['status'], 'agent_failed', result)
        self.assertEqual(len(factory.instances), 1)
        self.assertNotIn('checkpoint_accepted', [e['kind'] for e in self.events(result)])
        snapshots = [p for p in (Path(result['archive']) / 'submission').iterdir() if p.is_dir()]
        self.assertEqual(snapshots, [])


if __name__ == '__main__':
    unittest.main()

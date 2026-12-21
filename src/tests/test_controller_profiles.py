"""Controller profile/deadline/GPU identity tests without Kubernetes access."""
import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from caesrbench.runtime.coding_controller import (
    MAIN, MAIN_GPU, OfflinePackageMock, run_mock_session, validate_fixture,
)
from caesrbench.runtime.deadline_notifications import DeadlineNotifications
from caesrbench.runtime.execution_profiles import ExecutionProfile


DEV_UUID = 'GPU-11111111-1111-1111-1111-111111111111'
GRADE_UUID = 'GPU-22222222-2222-2222-2222-222222222222'


def files(gpu=False):
    result = {
        'main.py': (MAIN_GPU if gpu else MAIN).encode(),
        'summary.md': b'Infrastructure fixture only.',
        'vendor/caesrbench_fixture_helper/__init__.py': b'def double(x): return x * 2\n',
        'submission.json': json.dumps({
            'task': 'fixture.offline_cuda_double' if gpu else 'fixture.offline_double',
            'entrypoint': ['python3', 'main.py'],
            'dependency': 'caesrbench-fixture-helper==0.1.0',
        }).encode(),
    }
    if gpu:
        result['gpu_probe'] = b'\x7fELFfixture-not-executed-by-tests'
    return result


def cuda_report(uuid):
    return {
        'ok': True, 'unassigned_numeric_devices_absent': True,
        'cuda_initialized': True, 'single_device_visible': True,
        'uuid_matches': True, 'kernel_verified': True, 'cleanup_succeeded': True,
        'phase': 'complete', 'device_count': 1, 'observed_uuid': uuid,
        'explicit_device_bytes': 3072, 'cuda_error': 0, 'system_errno': 0,
    }


class Sandbox:
    def __init__(self, directory, *, phase_seconds, wheel, profile, stale_identity=False):
        self.profile = profile
        self.grading = directory.name == 'backend-grading'
        self.uuid = GRADE_UUID if self.grading else DEV_UUID
        self.device = '/dev/nvidia6' if self.grading else '/dev/nvidia2'
        self.stale_identity = stale_identity
        self.commands = []
        self.staged = None
        self.closed = False

    async def prepare(self):
        return {'selected_uuid': self.uuid, 'selected_device': self.device}

    async def provision_public(self, files):
        self.public_files=dict(files)
        return {'status':'public_ready'}

    async def execute(self, argv, seconds):
        self.commands.append((list(argv), seconds))
        output = {'value': 2 * int(argv[2])} if self.grading else {'public': True}
        if self.grading and self.profile.gpu_count:
            output['gpu'] = cuda_report(DEV_UUID if self.stale_identity else self.uuid)
        return {'exit_code': 0, 'stdout': json.dumps(output), 'stderr': ''}

    async def collect(self):
        return files(bool(self.profile.gpu_count))

    async def stage(self, value):
        self.staged = copy.deepcopy(value)
        return {'staged': True}

    async def close(self):
        self.closed = True
        return True


class Factory:
    def __init__(self, stale_identity=False):
        self.instances = []
        self.stale_identity = stale_identity

    def __call__(self, directory, **kwargs):
        backend = Sandbox(directory, stale_identity=self.stale_identity, **kwargs)
        self.instances.append(backend)
        return backend


class Agent:
    def __init__(self, before_action=None):
        self.requests = []
        self.before_action = before_action

    async def next_action(self, context, feedback):
        self.requests.append(copy.deepcopy((context, feedback)))
        if self.before_action:
            self.before_action(len(self.requests))
        return {'type': 'exec', 'argv': ['public-self-test']} if len(self.requests) == 1 else {'type': 'finish'}


class ControllerProfileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'artifacts'

    def tearDown(self):
        self.temp.cleanup()

    async def test_profile_disclosed_before_first_action_and_forwarded_to_both_pods(self):
        profile = ExecutionProfile(cpu_cores=4, memory_mib=8192, command_wall_seconds=45)
        agent = Agent()
        factory = Factory()
        result = await run_mock_session(self.root, factory, profile=profile, agent=agent,
                                        development_seconds=120, grading_seconds=90)
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(agent.requests[0][0]['execution_profile'], profile.to_dict())
        self.assertEqual(factory.instances[0].commands[0][1], 45)
        self.assertTrue(all(p.profile == profile for p in factory.instances))
        self.assertTrue(all(seconds == 45 for _, seconds in factory.instances[1].commands))

    async def test_command_budget_clamped_to_remaining_development_time(self):
        now = [time.monotonic()]
        notices = DeadlineNotifications(120, monotonic=lambda: now[0])
        def advance(index):
            if index == 1:
                now[0] += 115
        factory = Factory()
        with patch('caesrbench.runtime.coding_controller.DeadlineNotifications', return_value=notices):
            result = await run_mock_session(self.root, factory, agent=Agent(advance),
                                            profile=ExecutionProfile(command_wall_seconds=60))
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(factory.instances[0].commands[0][1], 5)

    async def test_grading_command_clamped_to_grading_budget(self):
        factory = Factory()
        result = await run_mock_session(self.root, factory, agent=Agent(), grading_seconds=5,
                                        profile=ExecutionProfile(command_wall_seconds=60))
        self.assertEqual(result['status'], 'completed', result)
        self.assertTrue(all(0 < seconds <= 5 for _, seconds in factory.instances[1].commands))

    async def test_gpu_grading_uses_fresh_identity_without_hidden_agent_feedback(self):
        factory = Factory()
        agent = Agent()
        result = await run_mock_session(self.root, factory, agent=agent,
                                        profile=ExecutionProfile(gpu_count=1))
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(agent.requests[0][0]['gpu']['selected_uuid'], DEV_UUID)
        grader = factory.instances[1]
        self.assertEqual(grader.staged, files(True))
        for argv, _ in grader.commands:
            self.assertEqual(argv[-2:], [GRADE_UUID, '/dev/nvidia6'])
        self.assertNotIn(GRADE_UUID, json.dumps(agent.requests))
        self.assertNotIn('hidden_results', json.dumps(agent.requests))
        self.assertTrue(all(p.closed for p in factory.instances))

    async def test_stale_development_gpu_identity_fails_grading(self):
        result = await run_mock_session(self.root, Factory(stale_identity=True), agent=Agent(),
                                        profile=ExecutionProfile(gpu_count=1))
        self.assertEqual(result['status'], 'agent_failed', result)
        self.assertFalse(result['fixture_passed'])
        self.assertTrue(result['cleanup_confirmed'])

    async def test_gpu_mock_self_test_receives_development_identity(self):
        agent = OfflinePackageMock(gpu=True)
        context = {'gpu': {'selected_uuid': DEV_UUID, 'selected_device': '/dev/nvidia2'}}
        for _ in range(4):
            action = await agent.next_action(context, None)
        self.assertEqual(action['argv'][-2:], [DEV_UUID, '/dev/nvidia2'])

    def test_gpu_submission_structure_validates_and_rejects_missing_probe(self):
        validate_fixture(files(True), gpu=True)
        for bad in (files(False), {**files(True), 'gpu_probe': b'not an ELF file'}):
            with self.assertRaises(ValueError):
                validate_fixture(bad, gpu=True)


if __name__ == '__main__':
    unittest.main()

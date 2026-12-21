import copy
from dataclasses import FrozenInstanceError
import json
import unittest

from caesrbench.runtime.execution_profiles import ExecutionProfile, apply_profile


class ExecutionProfileTests(unittest.TestCase):
    def pod(self):
        return {'metadata': {'name': 'test'}, 'spec': {
            'containers': [{'name': 'execution', 'resources': {
                'requests': {'nvidia.com/gpu': '1'}, 'limits': {'nvidia.com/gpu': '1'}}}],
            'volumes': [{'name': 'workspace', 'emptyDir': {'medium': 'Memory'}}]}}

    def test_defaults_round_trip(self):
        profile = ExecutionProfile()
        self.assertEqual(profile, ExecutionProfile.from_dict(json.loads(json.dumps(profile.to_dict()))))
        self.assertEqual(profile, ExecutionProfile.from_dict({}))
        self.assertEqual(profile.command_wall_seconds, 60)
        with self.assertRaises(FrozenInstanceError):
            profile.gpu_count = 1

    def test_unknown_and_non_mapping_rejected(self):
        for value in ({'gpu_memory': 1}, {'cpu': 2}, None, [], 'cpu'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ExecutionProfile.from_dict(value)

    def test_boolean_fields_rejected(self):
        for field in ExecutionProfile().to_dict():
            with self.subTest(field=field), self.assertRaises(ValueError):
                ExecutionProfile.from_dict({field: True})

    def test_integer_fields_reject_float_and_string(self):
        for field, value in ExecutionProfile().to_dict().items():
            if field in ('command_wall_seconds', 'workspace_medium'):
                continue
            for invalid in (float(value), str(value), None):
                with self.subTest(field=field, value=invalid), self.assertRaises(ValueError):
                    ExecutionProfile.from_dict({field: invalid})

    def test_resource_bounds(self):
        invalids = {'cpu_cores': [0, 33], 'memory_mib': [255, 131073],
                    'workspace_mib': [63, 131073], 'gpu_count': [-1, 3],
                    'guest_processes': [15, 257], 'guest_open_files': [63, 4097],
                    'guest_file_bytes': [1048575, 128 * 1024 ** 3 + 1]}
        for field, values in invalids.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    ExecutionProfile.from_dict({field: value})

    def test_command_wall_bounds(self):
        for value in (0, -1, 86400.01, float('inf'), float('nan'), '60', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ExecutionProfile(command_wall_seconds=value)
        for value in (0.01, 60, 86400):
            self.assertEqual(ExecutionProfile(command_wall_seconds=value).command_wall_seconds, value)

    def test_workspace_and_file_relationships(self):
        with self.assertRaises(ValueError):
            ExecutionProfile(workspace_mib=8192)
        with self.assertRaises(ValueError):
            ExecutionProfile(guest_file_bytes=3 * 1024 ** 3)
        ExecutionProfile(memory_mib=131072, workspace_mib=131072,
                         guest_file_bytes=128 * 1024 ** 3)

    def test_cpu_profile_removes_gpu_without_mutation(self):
        pod = self.pod()
        before = copy.deepcopy(pod)
        result = ExecutionProfile().apply_profile(pod)
        self.assertEqual(pod, before)
        for kind in ('requests', 'limits'):
            self.assertEqual(result['spec']['containers'][0]['resources'][kind],
                             {'cpu': '2', 'memory': '4096Mi', 'ephemeral-storage': '2048Mi'})
        self.assertEqual(result['spec']['volumes'][0]['emptyDir']['sizeLimit'], '2048Mi')

    def test_gpu_profile_applies_whole_gpu(self):
        profile = ExecutionProfile(cpu_cores=4, memory_mib=8192, workspace_mib=1024, gpu_count=1)
        result = apply_profile(self.pod(), profile)
        for kind in ('requests', 'limits'):
            self.assertEqual(result['spec']['containers'][0]['resources'][kind],
                             {'cpu': '4', 'memory': '8192Mi', 'ephemeral-storage': '1024Mi',
                              'nvidia.com/gpu': '1'})

    def test_ambiguous_or_nonmemory_layout_rejected(self):
        for mutation in ('container', 'workspace', 'medium', 'missing'):
            pod = self.pod()
            if mutation == 'container':
                pod['spec']['containers'].append({'name': 'sidecar'})
            elif mutation == 'workspace':
                pod['spec']['volumes'].append(copy.deepcopy(pod['spec']['volumes'][0]))
            elif mutation == 'medium':
                pod['spec']['volumes'][0]['emptyDir']['medium'] = ''
            else:
                pod['spec']['volumes'] = []
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                ExecutionProfile().apply_profile(pod)

    def test_function_rejects_unvalidated_profile(self):
        with self.assertRaises(ValueError):
            apply_profile(self.pod(), {})

    def test_separate_runtime_volume_and_total_ephemeral_allowance(self):
        profile=ExecutionProfile(workspace_medium='Disk',workspace_mib=16384,runtime_storage_mib=8192)
        pod=profile.apply_profile(self.pod())
        container=pod['spec']['containers'][0]
        runtime=next(v for v in pod['spec']['volumes'] if v['name']=='runtime')
        self.assertEqual(runtime['emptyDir'],{'medium':'','sizeLimit':'8192Mi'})
        self.assertIn({'name':'runtime','mountPath':'/runtime'},container['volumeMounts'])
        self.assertIn({'name':'CAESRBENCH_RUNTIME_VOLUME','value':'1'},container['env'])
        for kind in ('requests','limits'):
            self.assertEqual(container['resources'][kind]['ephemeral-storage'],'24576Mi')
        legacy=ExecutionProfile().apply_profile(self.pod())
        self.assertEqual(len(legacy['spec']['volumes']),1)

    def test_runtime_storage_bounds_and_collisions(self):
        for value in (-1,131073,True,1.5):
            with self.assertRaises(ValueError):ExecutionProfile(runtime_storage_mib=value)
        for field,value in (('volumeMounts',[{'name':'other','mountPath':'/runtime'}]),
                            ('env',[{'name':'CAESRBENCH_RUNTIME_VOLUME','value':'1'}])):
            pod=self.pod(); pod['spec']['containers'][0][field]=value
            with self.assertRaises(ValueError):ExecutionProfile(runtime_storage_mib=8192).apply_profile(pod)


if __name__ == '__main__':
    unittest.main()

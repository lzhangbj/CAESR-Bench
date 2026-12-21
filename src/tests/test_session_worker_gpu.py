import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from caesrbench.runtime.probes import session_worker as worker


class WorkerGpuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / 'rootfs'
        self.root.mkdir()
        (self.base / 'logs').mkdir()
        self.profile = SimpleNamespace(gpu_count=1, command_wall_seconds=45,
            cpu_cores=3, guest_processes=24, guest_open_files=96, guest_file_bytes=2048,
            cuda_cache_mib=0, guest_shm_mib=0, workspace_medium='Memory')
        self.gpu = {'selected_uuid': 'GPU-selected', 'selected_device': '/dev/nvidia5',
                    'devices': [{'path': '/dev/nvidia5'}]}
        (self.base / 'gpu.json').write_text(json.dumps(self.gpu))
        self.patches = [patch.object(worker, 'BASE', self.base),
            patch.object(worker, 'ROOT', self.root),
            patch.object(worker, 'WORK', self.base / 'work'),
            patch.object(worker, 'execution_profile', return_value=self.profile)]
        for p in self.patches:p.start()

    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.temp.cleanup()

    def run_execute(self, inventory, **request):
        def spec(root, args, devices, **options):
            self.oci_options = options
            self.devices = devices
            return {'process': {}, 'linux': {'namespaces': []}, 'mounts': [
                {'destination':'/tmp','type':'tmpfs','source':'tmpfs','options':['size=16777216']}]}
        def run_case(runsc, directory, root, args, **kwargs):
            self.options = kwargs
            directory.mkdir()
            self.command = kwargs['command_factory'](runsc, directory, root, args)
            self.spec = json.loads((directory / 'config.json').read_text())
            return {'status': 'completed', 'exit_code': 0, 'stdout': '{}', 'stderr': '',
                'cleanup_confirmed': True, 'cleanup_errors': [], 'elapsed_seconds': 1,
                'surviving_host_processes': []}
        with patch('caesrbench.runtime.gpu_compatibility.oci_spec', side_effect=spec), \
             patch('caesrbench.runtime.gpu_compatibility.inventory', **inventory), \
             patch('caesrbench.runtime.cpu_isolation.run_case', side_effect=run_case):
            return worker.execute({'argv': ['/public/gpu_probe'], 'seconds': 60, **request})

    def test_cuda_cache_and_shm_are_explicit_opt_ins(self):
        self.run_execute({'return_value': []})
        self.assertIn('CUDA_CACHE_DISABLE=1', self.spec['process']['env'])
        self.assertFalse(any(m['destination'] == '/dev/shm' for m in self.spec['mounts']))
        self.profile.cuda_cache_mib = 4096
        self.profile.guest_shm_mib = 1024
        self.run_execute({'return_value': []})
        env = self.spec['process']['env']
        self.assertNotIn('CUDA_CACHE_DISABLE=1', env)
        self.assertIn('CUDA_CACHE_DISABLE=0', env)
        self.assertIn('CUDA_CACHE_PATH=/work/cuda-cache', env)
        self.assertIn('CUDA_CACHE_MAXSIZE=4294967296', env)
        shm = next(m for m in self.spec['mounts'] if m['destination'] == '/dev/shm')
        self.assertEqual(shm['type'], 'tmpfs')
        self.assertIn('size=1073741824', shm['options'])
        self.assertIn('noexec', shm['options'])

    def test_exact_devices_and_profile_limits(self):
        result = self.run_execute({'return_value': []})
        self.assertTrue(result['cleanup_confirmed'])
        self.assertTrue(result['completed_logs_only'])
        self.assertTrue(result['log_view_removed'])
        log_mount=next(m for m in self.spec['mounts'] if m['destination']=='/work/logs')
        self.assertIn('ro',log_mount['options'])
        self.assertNotEqual(Path(log_mount['source']),self.base/'logs')
        self.assertFalse(Path(log_mount['source']).exists())
        self.assertEqual(self.devices, self.gpu['devices'])
        self.assertEqual(self.options['wall_seconds'], 45)
        self.assertIsNone(self.options['cpu_seconds'])
        self.assertEqual(self.options['cpu_cores'], 3)
        limits = {r['type']: r['hard'] for r in self.spec['process']['rlimits']}
        self.assertEqual(limits['RLIMIT_NPROC'], 24)
        self.assertEqual(limits['RLIMIT_NOFILE'], 96)
        self.assertEqual(limits['RLIMIT_FSIZE'], 2048)
        self.assertEqual(self.spec['process']['user'], {'uid': 1000, 'gid': 1000})
        self.assertIn('--network=none', self.command)
        self.assertIn('--nvproxy-allowed-driver-capabilities=compute,utility', self.command)

    def test_disk_tmp_is_per_command_and_removed_after_confirmed_cleanup(self):
        self.profile.workspace_medium='Disk'
        result=self.run_execute({'return_value':[]})
        mount=next(m for m in self.spec['mounts'] if m['destination']=='/tmp')
        self.assertEqual(mount['type'],'bind')
        self.assertIn('rw',mount['options'])
        self.assertNotIn('size=16777216',mount['options'])
        self.assertEqual(Path(mount['source']).parent,self.base)
        self.assertFalse(Path(mount['source']).exists())
        self.assertTrue(result['temporary_storage_removed'])
        first=mount['source']
        result=self.run_execute({'return_value':[{'uuid':'GPU-selected','pid':10}]})
        mount=next(m for m in self.spec['mounts'] if m['destination']=='/tmp')
        self.assertNotEqual(first,mount['source'])
        self.assertTrue(Path(mount['source']).exists())
        self.assertEqual(Path(mount['source']).stat().st_mode&0o7777,0o1777)
        self.assertFalse(result['temporary_storage_removed'])

    def test_no_device_control_keeps_context_inspection(self):
        result = self.run_execute({'return_value': []}, gpu_devices=False)
        self.assertEqual(self.devices, [])
        self.assertEqual(result['compute_contexts_after'], [])

    def test_only_selected_gpu_contexts_block_cleanup(self):
        result = self.run_execute({'return_value': [{'uuid': 'GPU-other', 'pid': 9}]})
        self.assertTrue(result['cleanup_confirmed'])
        result = self.run_execute({'return_value': [{'uuid': 'GPU-selected', 'pid': 10}]})
        self.assertFalse(result['cleanup_confirmed'])
        self.assertEqual(result['compute_contexts_after'][0]['pid'], 10)

    def test_failed_gpu_inspection_fails_closed(self):
        result = self.run_execute({'side_effect': RuntimeError('query failed')})
        self.assertFalse(result['cleanup_confirmed'])
        self.assertIn('GPU cleanup inspection failed', result['cleanup_errors'][0])

    def test_cpu_profile_exposes_no_devices_and_never_queries_gpu(self):
        self.profile.gpu_count = 0
        result = self.run_execute({'side_effect': AssertionError('must not query GPU')})
        self.assertEqual(self.devices, [])
        self.assertNotIn('compute_contexts_after', result)
        self.assertTrue(result['cleanup_confirmed'])

    def test_no_device_control_flag_rejects_truthy_strings(self):
        with self.assertRaisesRegex(ValueError, 'boolean'):
            worker.execute({'argv': ['true'], 'seconds': 1, 'gpu_devices': 'false'})

    def test_gpu_preparation_rejects_multiple_visible_devices(self):
        with patch.object(worker.subprocess, 'run',
                          return_value=SimpleNamespace(stdout='GPU-first\nGPU-second\n')), \
             patch('caesrbench.runtime.gpu_compatibility.prepare') as prepare:
            with self.assertRaisesRegex(RuntimeError, 'exactly one'):
                worker.prepare_gpu()
            prepare.assert_not_called()

    def test_gpu_preparation_rejects_preexisting_selected_contexts(self):
        with patch.object(worker.subprocess, 'run',
                          return_value=SimpleNamespace(stdout='GPU-selected\n')), \
             patch('caesrbench.runtime.gpu_compatibility.selected_gpu',
                   return_value=('GPU-selected', '/dev/nvidia5')), \
             patch('caesrbench.runtime.gpu_compatibility.inventory',
                   return_value=[{'uuid': 'GPU-selected', 'pid': 9}]), \
             patch('caesrbench.runtime.gpu_compatibility.prepare') as prepare:
            with self.assertRaisesRegex(RuntimeError, 'pre-existing'):
                worker.prepare_gpu()
            prepare.assert_not_called()

    def test_two_gpu_execution_mounts_both_and_checks_second_context(self):
        self.profile.gpu_count=2
        self.gpu.update(selected_uuids=['GPU-selected','GPU-second'],
                        selected_devices=['/dev/nvidia5','/dev/nvidia7'])
        self.gpu['devices'].append({'path':'/dev/nvidia7'})
        (self.base/'gpu.json').write_text(json.dumps(self.gpu))
        with patch.object(worker.time,'sleep'):
            result=self.run_execute({'return_value':[{'uuid':'GPU-second','pid':11}]})
        self.assertEqual(self.oci_options,{'gpu_count':2})
        self.assertEqual(self.devices,self.gpu['devices'])
        self.assertFalse(result['cleanup_confirmed'])
        self.assertEqual(result['compute_contexts_after'],[{'uuid':'GPU-second','pid':11}])
        result=self.run_execute({'return_value':[]},gpu_devices=False)
        self.assertEqual(self.devices,[])
        self.assertTrue(result['cleanup_confirmed'])
        self.gpu['selected_uuids']=['GPU-selected']
        (self.base/'gpu.json').write_text(json.dumps(self.gpu))
        with self.assertRaisesRegex(ValueError,'inventory'):
            self.run_execute({'return_value':[]})

    def test_cancel_is_remembered_by_id_without_mutating_other_command_state(self):
        identifier = 'a' * 32
        self.assertEqual(worker.command_state(), {'status': 'idle'})
        worker.cancel_command({'command_id': identifier})
        self.assertTrue((self.base / ('cancel-' + identifier)).exists())
        worker.write_command_state({'id': identifier, 'status': 'running', 'ready': False})
        worker.cancel_command({'command_id': 'b' * 32})
        self.assertTrue((self.base / ('cancel-' + 'b' * 32)).exists())
        self.assertEqual(worker.command_state(),{'id':identifier,'status':'running','ready':False})
        worker.cancel_command({'command_id': identifier})
        self.assertTrue((self.base / ('cancel-' + identifier)).exists())

    def test_command_identifiers_reject_traversal_and_noncanonical_values(self):
        for identifier in ('../escape', 'a' * 31, 'A' * 32, 7, None):
            with self.subTest(identifier=identifier):
                with self.assertRaises(ValueError):
                    worker.cancel_command({'command_id': identifier})
                with self.assertRaises(ValueError):
                    worker.execute({'command_id': identifier})

    def test_cancellation_observer_publishes_ready_and_final_gpu_cleanup(self):
        identifier = 'c' * 32
        def run_case(*args, **options):
            self.assertEqual(worker.command_state()['status'], 'running')
            options['ready_event'].set()
            options['observer']({})
            self.assertTrue(worker.command_state()['ready'])
            worker.cancel_command({'command_id': identifier})
            options['observer']({})
            self.assertTrue(options['cancel_event'].is_set())
            return {'status': 'cancelled', 'exit_code': -9, 'stdout': 'READY', 'stderr': '',
                'cleanup_confirmed': True, 'cleanup_errors': [], 'elapsed_seconds': 1,
                'surviving_host_processes': []}
        with patch('caesrbench.runtime.cpu_isolation.run_case', side_effect=run_case), \
             patch('caesrbench.runtime.gpu_compatibility.inventory', return_value=[]):
            result = worker.execute({'command_id': identifier, 'argv': ['probe'], 'seconds': 5})
        state = worker.command_state()
        self.assertEqual(state['id'], identifier)
        self.assertEqual(state['status'], 'finished')
        self.assertEqual(state['result'], result)
        self.assertEqual(state['result']['compute_contexts_after'], [])
        self.assertTrue(state['result']['cleanup_confirmed'])


if __name__ == '__main__':
    unittest.main()

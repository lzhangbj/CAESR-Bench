from d1_blend_fixtures import write_scene_package
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys
import os

from caesrbench.runtime.d1_smoke import private_bundle, public_bundle
from caesrbench.runtime.d1_profiles import stage_allocation
from caesrbench.runtime.d1_submission import inspect_snapshot, seal_package
from caesrbench.runtime.d1_stages import install_interface, runtime_files


class SmokeBoundaryTests(unittest.TestCase):
    def test_all_curated_modules_import_without_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_interface(root/'public', 'D1.2')
            script = "import caesrbench,importlib,pkgutil;[importlib.import_module(m.name) for m in pkgutil.walk_packages(caesrbench.__path__,prefix='caesrbench.')]"
            for folder in (root/'public/interface', root/'judge'):
                if folder.name == 'judge':
                    for name, data in runtime_files('D1.2', 'judge').items():
                        path = folder/name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(data)
                subprocess.run([sys.executable, '-c', script], cwd=root,
                               env={**os.environ, 'PYTHONPATH': str(folder)},
                               check=True, capture_output=True)

    def test_warmup_uses_each_stage_allocation(self):
        for role in ('development', 'build', 'judge'):
            expected = stage_allocation('D1.3', role).execution.guest_file_bytes
            self.assertIn(f'RLIMIT_FSIZE)==({expected},{expected})', runtime_files('D1.3', role)['warmup.py'].decode())

    def test_worker_validator_with_existing_caesrbench_namespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_interface(root/'public', 'D1.2')
            package = root/'submission'
            package.mkdir()
            write_scene_package(package)
            (package/'summary.md').write_text('Fixture')
            seal_package(package, 'D1.2')
            script = "import sys,types,runpy; m=types.ModuleType('caesrbench');m.__path__=[];sys.modules['caesrbench']=m; validator=runpy.run_path(sys.argv[1]);validator['inspect_package'](sys.argv[2])"
            subprocess.run([sys.executable, '-c', script, str(root/'public/interface/blender_submission.py'), str(package)], check=True, capture_output=True)

    def test_receipt_matches_worker_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_scene_package(root)
            (root/'summary.md').write_text('Fixture')
            result = seal_package(root, 'D1.3')
            manifest = {k: result[k] for k in ('profile', 'files', 'total_bytes')}
            expected = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            self.assertEqual(inspect_snapshot(root, 'D1.3')['digest'], expected)
            (root/'summary.md').write_text('Changed after acceptance')
            with self.assertRaises(ValueError):
                inspect_snapshot(root, 'D1.3')

    def test_private_bundle_excludes_oracle_and_rejects_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root/'case'
            (case/'private/hidden').mkdir(parents=True)
            reference = {'cameras': {'hidden': [{'image': 'private/hidden/a.png'}]}}
            (case/'private/reference.json').write_text(json.dumps(reference))
            (case/'private/reference.npz').write_bytes(b'npz')
            (case/'private/hidden/a.png').write_bytes(b'png')
            (case/'private/oracle.py').write_text('raise RuntimeError')
            private_bundle(case, root/'bundle')
            self.assertEqual({p.relative_to(root/'bundle').as_posix() for p in (root/'bundle').rglob('*') if p.is_file()}, {'reference.json', 'reference.npz', 'hidden/a.png'})
            reference['cameras']['hidden'][0]['image'] = 'private/../secret'
            (case/'private/reference.json').write_text(json.dumps(reference))
            with self.assertRaises(ValueError):
                private_bundle(case, root/'bad')

    def test_development_budget_and_public_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'case/public').mkdir(parents=True)
            (root/'case/public/TASK.md').write_text('Images only')
            (root/'case/private').mkdir()
            (root/'case/private/secret').write_text('hidden')
            public_bundle(root/'case', root/'public', 'D1.3', stage_allocation('D1.3', 'development', active_seconds=1200))
            budget = json.loads((root/'public/budget.json').read_text())
            self.assertEqual(budget['stages']['development']['active_seconds'], 1200)
            self.assertFalse((root/'public/private').exists())
            self.assertFalse(budget['official_run'])

    def test_d1_2_observed_depth_is_staged_only_for_private_judging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = root/'case'
            (case/'private/auxiliary').mkdir(parents=True)
            reference = dict(task_id='D1.2', precision_policy='input-ray-region-v1',
                             cameras=dict(inputs=[dict(auxiliary='private/auxiliary/i00.npz')], hidden=[]))
            (case/'private/reference.json').write_text(json.dumps(reference))
            (case/'private/reference.npz').write_bytes(b'reference')
            (case/'private/auxiliary/i00.npz').write_bytes(b'input depth')
            (case/'private/oracle_capture.json').write_text('{}')
            private_bundle(case, root/'bundle')
            self.assertEqual((root/'bundle/auxiliary/i00.npz').read_bytes(), b'input depth')
            self.assertFalse((root/'bundle/oracle_capture.json').exists())
            reference['cameras']['inputs'][0]['auxiliary'] = 'public/leaked.npz'
            (case/'private/reference.json').write_text(json.dumps(reference))
            with self.assertRaisesRegex(ValueError, 'outside private'):
                private_bundle(case, root/'bad')


def test_preview_uses_disclosed_fast_gpu_defaults(tmp_path):
    from unittest.mock import patch
    from caesrbench.domains import d1_tool
    public=tmp_path/'public';public.mkdir()
    (public/'task_profile.json').write_text(json.dumps(dict(task_id='D1.3',shared_intrinsics=False,image_sizes={'image_00':[1024,768]})))
    (public/'observations.json').write_text(json.dumps([{'id':'image_00'}]))
    scripts=[]
    def run_process(argv, directory, seconds):
        if '--python-expr' in argv:
            (directory/'capture.json').write_text('{}')
        else:
            scripts.append((directory/'preview.py').read_text())
        return .1
    argv=['d1_tool','preview','--public',str(public),'--submission',str(tmp_path/'submission'),'--scratch',str(tmp_path),'--camera','image_00','--output',str(tmp_path/'preview.png')]
    with patch.object(sys,'argv',argv), patch.object(d1_tool,'inspect_package'), patch.object(d1_tool,'run_process',side_effect=run_process), patch.object(d1_tool,'parse_capture',return_value={'textures':[], 'cameras':[{'id':'image_00'}]}):
        d1_tool.main()
    assert len(scripts)==1
    assert "samples=32,device='CUDA'" in scripts[0]
    compile(scripts[0],'<preview>','exec')


def test_public_export_upgrades_submission_prompt_without_rewriting_archived_case(tmp_path):
    case = tmp_path/'case'
    (case/'public').mkdir(parents=True)
    original = 'Reconstruct the supplied images. Submit build_scene.py and optional assets/.\n'
    (case/'public/TASK.md').write_text(original)
    destination = tmp_path/'delivered'
    public_bundle(case, destination, 'D1.2', stage_allocation('D1.2', 'development'))
    assert (case/'public/TASK.md').read_text() == original
    delivered = (destination/'TASK.md').read_text()
    assert 'scene.blend' in delivered and 'scene.json' in delivered
    assert 'Submit build_scene.py' not in delivered

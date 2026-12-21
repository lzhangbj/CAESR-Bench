"""Hash-verified static packages; inspection never executes agent code."""
import json
import hashlib
from pathlib import Path
from caesrbench.runtime.d1_profiles import profile_id
from caesrbench.tasks.d1_1_primitive_scene.blender_submission import inspect_package as _inspect

def inspect_package(root,task_id,*,require_manifest=True):
    return _inspect(root,require_manifest=require_manifest,profile=profile_id(task_id), **({'package_bytes':4*1024**3} if task_id in ('D1.3','D1.5') else {}))
def inspect_snapshot(root,task_id):
    result=inspect_package(root,task_id)
    manifest={key:result[key] for key in ('profile','files','total_bytes')}
    digest=hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return {'path':str(Path(root).absolute()),'digest':digest,**manifest}
def seal_package(root,task_id):
    result=inspect_package(root,task_id,require_manifest=False)
    p=Path(root)/'submission.json'
    if p.is_symlink():raise ValueError('Manifest is a symlink')
    p.write_text(json.dumps(dict(profile=profile_id(task_id),entrypoint='scene.blend',files={k:v for k,v in result['files'].items() if k!='submission.json'}),indent=2)+'\n')
    return inspect_package(root,task_id)
def worker_validator(task_id):
    profile_id(task_id)
    # The trusted worker already imports its own caesrbench package. Load the
    # public validator by path so that package cannot shadow the curated SDK.
    return ("import pathlib,runpy,sys\n"
            "_root=pathlib.Path(__file__).parent/'caesrbench'\n"
            "sys.path.insert(0,str(_root/'domains'))\n"
            "_inspect=runpy.run_path(str(_root/'tasks/d1_1_primitive_scene/blender_submission.py'))['inspect_package']\n"
            "def inspect_package(root):\n    return _inspect(root,profile="+repr(profile_id(task_id))+(",package_bytes=4294967296" if task_id in ("D1.3","D1.5") else "")+")\n").encode()

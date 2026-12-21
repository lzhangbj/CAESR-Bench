"""Curated judge imports must not depend on source-tree or data-only packages."""
import subprocess
import sys

from caesrbench.runtime.d2_reconstruction_stages import runtime_files


def test_curated_real_judge_imports_without_data_only_dependencies(tmp_path):
    files=runtime_files('D2.5','judge')
    for name,data in files.items():
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    script=tmp_path/'probe.py'
    script.write_text('''import sys,hashlib,importlib.abc
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
class DenyDataTools(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname.split('.')[0] in {'cv2','pyarrow','matplotlib'}:
   raise AssertionError('Judge imported data-only dependency: '+fullname)
sys.meta_path.insert(0,DenyDataTools())
if hasattr(hashlib,'file_digest'):del hashlib.file_digest
from caesrbench.tasks.d2_reconstruction import supported_evaluation,supported_arctic_hybrid,supported_nominal_boxes,supported_context_rgb,supported_images,supported_motion_diagnostics
for module in (supported_evaluation,supported_arctic_hybrid,supported_nominal_boxes,supported_context_rgb):
 assert Path(module.__file__).is_relative_to(Path(__file__).parent)
path=Path(__file__).parent/'input.bin';path.write_bytes(b'file hash fixture')
expected=hashlib.sha256(path.read_bytes()).hexdigest()
assert supported_images.sha(path)==expected
assert supported_arctic_hybrid.file_sha(path)==expected
assert supported_motion_diagnostics._file(path.parent,dict(path=path.name,sha256=expected))==path
''')
    result=subprocess.run([sys.executable,'-I',str(script)],cwd=tmp_path,text=True,capture_output=True,timeout=30)
    assert result.returncode==0,result.stderr
